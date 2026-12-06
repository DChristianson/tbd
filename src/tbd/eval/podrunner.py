"""Pod runner: run a queue of experiment definitions on one GPU machine, saving results as it goes.

    python -m tbd.eval.podrunner experiments.d/a.yaml experiments.d/b.yaml \\
        --sync /workspace/results --max-lifetime 6h --serve-ollama
    python -m tbd.eval.podrunner experiments.d/a.yaml --sync /tmp/r --dry-run

This is the entrypoint of the pod-runner image (docker/worker.Dockerfile, target pod-runner;
docs/design/execution.md, "Pod runner"). It runs where the model runs: Ollama
in the same container, so there is no laptop and no network hop involved.

1. Every definition is loaded and checked before anything starts. A model
   may use any provider. One served elsewhere (anthropic, openai-compat,
   runpod) needs its credentials in the environment, as it does anywhere,
   and nothing else from this machine, so a CPU machine can run it.
2. With --serve-ollama, and a definition that has an ollama model, it starts
   `ollama serve` and waits until it answers. With no ollama model in the
   queue it starts nothing. It pulls each model just before the first job that uses it. Once no job
   left needs a model, it removes it before pulling the next (PodModels).
   Jobs run grouped by model, so the disk holds about one model at a time:
   the T1 baseline's largest is 19 GB, and all six together are 74 GB.
3. It picks a run code for this launch, e.g. 20261120T1930Z-a3f9c1 (the UTC
   time to the minute, then six random hex digits), unless --run-code or
   TBD_RUN_CODE gives one. It sets TBD_RUN_CODE, and case0 records it in
   each job's config.json and in the experiment's manifest.json as
   `run_code`. It also records the machine for case0: TBD_GPU (nvidia-smi's
   GPU name; unset if there is no GPU) and TBD_HOST_ID (RUNPOD_POD_ID, else
   the hostname).
   case0 copies both into each job's config.json as `compute`. With
   --serve-ollama it also sets TBD_NUM_THREAD, unless it is set already, to
   the container's CPU quota (cpu_quota), which case0 sends as Ollama's
   num_thread and records in config.json.
4. It runs the definitions in the order given, each with tbd.eval.experiment
   as it is (parallel, gate and resume unchanged).
5. After every job, and after every definition, it copies experiments/<name>/
   to <name>/<run code>/ at the sync target, so results survive the machine
   stopping. Targets: --sync DIR (a local or mounted directory), or
   --sync-command TEMPLATE (any copy program, e.g.
   `aws s3 sync {src} s3://bucket/experiments/{name}/{run}`).
   --no-sync must be given to run without one. Nothing at the target is
   deleted.

   The run code keeps launches apart. A pod starts with an empty
   experiments/, so its resume can't see what an earlier launch synced, and
   it runs every job again under the same names. Without the run code, those
   copies would land on top of the earlier launch's files at the target.
6. It stops when the queue is empty, or when --max-lifetime runs out. At
   that point the running jobs get SIGTERM and mark themselves "interrupted",
   and no further job starts. If they haven't stopped after --grace, it
   syncs and exits anyway.
7. On the way out, always, it syncs once more. With --sync DIR it then
   packs each experiment into one archive beside its run folder,
   DIR/<name>/<run code>.tar.gz, with DIR/<name>/<run code>.manifest.json
   giving its file count and sha256 (write_archive). One download then
   fetches a whole experiment, which tbd.eval.podfetch does and checks. A
   failed archive is logged and skipped; the folder is still there. Then it
   runs --on-exit (e.g. a command that stops the pod). Exiting alone doesn't stop a pod's billing:
   RunPod restarts the container (docs/running.md).

Settings can also come from the environment, which suits a pod template:
TBD_DEFINITIONS (space-separated paths, when none are given as arguments),
TBD_SYNC, TBD_SYNC_COMMAND, TBD_RUN_CODE, TBD_MAX_LIFETIME, TBD_ON_EXIT.

Exit status: 0 every definition finished with every job done, 1 something not
done (failed, incomplete, or a sync that failed), 124 the lifetime ran out,
130 stopped by a signal.
"""

from __future__ import annotations

import argparse
import functools
import hashlib
import io
import json
import os
import re
import secrets
import shlex
import shutil
import signal
import socket
import subprocess
import sys
import tarfile
import threading
import time
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from tbd.eval import experiment
from tbd.paths import ROOT

DEFAULT_LIFETIME = "12h"
DEFAULT_GRACE = "10m"
EXIT_LIFETIME = 124
EXIT_SIGNAL = 130


def log(msg: str) -> None:
    print(f"[podrunner] {msg}", flush=True)


def parse_duration(text: str) -> float:
    """Seconds, from "3600", "90s", "45m" or "6h"."""
    m = re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s*([smh]?)\s*", str(text))
    if not m:
        raise ValueError(f"not a duration: {text!r} (e.g. 3600, 45m, 6h)")
    return float(m.group(1)) * {"": 1, "s": 1, "m": 60, "h": 3600}[m.group(2)]


# ---------------------------------------------------------------- the launch

RUN_CODE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")


def new_run_code(now: datetime | None = None) -> str:
    """e.g. 20261120T1930Z-a3f9c1: the UTC time to the minute, so codes sort by
    launch, then six random hex digits, so two launches in one minute differ."""
    now = now or datetime.now(timezone.utc)
    return f"{now.astimezone(timezone.utc):%Y%m%dT%H%MZ}-{secrets.token_hex(3)}"


def check_run_code(code: str) -> str:
    """A given run code becomes a folder name at the target: one path segment."""
    if not RUN_CODE.fullmatch(code):
        raise ValueError(f"run code {code!r}: use letters, digits, '.', '_' and '-' only, "
                         "starting with a letter or digit")
    return code


# ---------------------------------------------------------------- the machine

def gpu_name(run=subprocess.run) -> str | None:
    """nvidia-smi's name for each GPU, joined with ", "; None if there is none."""
    try:
        r = run(["nvidia-smi", "--query-gpu=name", "--format=csv,noheader"],
                capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        return None
    names = [line.strip() for line in r.stdout.splitlines() if line.strip()]
    return ", ".join(names) if r.returncode == 0 and names else None


def cpu_quota(path: Path = Path("/sys/fs/cgroup/cpu.max"), cpus: int | None = None) -> int | None:
    """The container's CPU quota in whole CPUs (at least 1, at most the CPUs it
    sees), from cgroup v2's cpu.max ("<quota> <period>" in microseconds); None
    when there is no quota ("max") or no such file.

    A RunPod pod sees all of the host's CPUs (256 on one) but gets a quota of a
    few (6.8 there). llama.cpp sizes its threads from what it sees (it chose
    128), and the threads then crowd the quota. llama3.1 8B, fully on the GPU,
    generated 12.6 to 14.5 tokens per second with llama.cpp's choice, 9 with
    num_thread 256, and about 76 with 1, 4 or 8 (docs/running.md, "Run on
    RunPod")."""
    try:
        quota, period = path.read_text().split()[:2]
        n = int(int(quota) / int(period))
    except (OSError, ValueError, ZeroDivisionError):   # "max", no file, cgroup v1
        return None
    return max(1, min(n, cpus or os.cpu_count() or n))


def host_id(env=os.environ) -> str:
    """RunPod sets RUNPOD_POD_ID in a pod; elsewhere, the hostname."""
    return env.get("RUNPOD_POD_ID") or socket.gethostname()


# ---------------------------------------------------------------- sync targets

class LocalDirSink:
    """Copies experiments/<name>/ to DEST/<name>/<run>/: new and changed files only,
    each written beside its final name and then renamed, so a reader never
    sees half a file. Deletes nothing.

    It copies contents only, not permissions or times. RunPod's network
    volumes are object storage mounted with geesefs, which refuses chmod and
    utime (EPERM) but allows writes and renames. A copy's times then can't be
    compared with the source's, so the sink remembers each source file's size
    and mtime as it copied it, and copies the file again when either changes.
    A new sink copies every file once.

    It skips temporary files (*.tmp, *.podrunner-tmp). A job writes
    metrics.json.tmp and renames it to metrics.json, and a sync can run in
    between; the temporary file is half-written and would stay at the
    destination for good. It also skips a file that is gone by the time it
    gets to it, for the same reason."""

    def __init__(self, dest: Path, run: str):
        self.dest, self.run = Path(dest), run
        self.copied: dict[Path, tuple[int, int]] = {}

    def __str__(self):
        return f"directory {self.dest}/<experiment>/{self.run}"

    def sync(self, exp_dir: Path) -> None:
        target = self.dest / exp_dir.name / self.run
        for src in sorted(exp_dir.rglob("*")):
            dst = target / src.relative_to(exp_dir)
            if src.is_dir():
                dst.mkdir(parents=True, exist_ok=True)
                continue
            if src.suffix in (".tmp", ".podrunner-tmp"):
                continue
            try:
                st = src.stat()
            except FileNotFoundError:
                continue
            seen = (st.st_size, st.st_mtime_ns)
            if self.copied.get(src) == seen and dst.exists():
                continue
            dst.parent.mkdir(parents=True, exist_ok=True)
            tmp = dst.with_name(f".{dst.name}.podrunner-tmp")
            try:
                shutil.copyfile(src, tmp)
            except FileNotFoundError:
                if not src.exists():   # removed since the stat; nothing to copy
                    continue
                raise
            os.replace(tmp, dst)
            self.copied[src] = seen


class CommandSink:
    """Runs a copy program for the experiment folder. The template is split
    like a shell command line (no shell runs it); {src} becomes the folder,
    {name} the experiment name and {run} the run code. For S3-compatible
    storage, e.g. `aws s3 sync {src} s3://BUCKET/experiments/{name}/{run}` or
    `rclone copy {src} r2:BUCKET/experiments/{name}/{run}` (neither tool is in
    the image; add the one chosen, and its credentials as pod secrets).
    {run} is required, so that one launch can't copy over another's files."""

    def __init__(self, template: str, run: str):
        self.argv, self.run = shlex.split(template), run
        for field in ("{src}", "{run}"):
            if not any(field in a for a in self.argv):
                raise ValueError(f"--sync-command needs {field} in it: {template!r}")

    def __str__(self):
        return f"command {shlex.join(self.argv)}"

    def sync(self, exp_dir: Path) -> None:
        argv = [a.format(src=str(exp_dir), name=exp_dir.name, run=self.run) for a in self.argv]
        subprocess.run(argv, check=True, stdin=subprocess.DEVNULL)


class NoSink:
    def __str__(self):
        return "none (--no-sync): results stay on this machine only"

    def sync(self, exp_dir: Path) -> None:
        pass


def make_sink(sync: str | None, sync_command: str | None, no_sync: bool, run: str):
    chosen = [x for x in (sync, sync_command, no_sync or None) if x]
    if len(chosen) != 1:
        raise ValueError("pick one: --sync DIR, --sync-command TEMPLATE or --no-sync")
    if no_sync:
        return NoSink()
    if sync_command:
        return CommandSink(sync_command, run)
    if re.match(r"^[a-z0-9]+://", sync) and not sync.startswith("file://"):
        raise ValueError(f"--sync {sync}: only a directory is built in; for object storage use "
                         "--sync-command, e.g. 'aws s3 sync {src} s3://BUCKET/experiments/{name}/{run}'")
    return LocalDirSink(Path(sync.removeprefix("file://")), run)


class Syncer:
    """A sink used from several threads (parallel jobs). A failed copy is logged
    and remembered, not raised: the run goes on, and the next sync retries it."""

    def __init__(self, sink):
        self.sink, self.lock = sink, threading.Lock()
        self.failed: dict[str, str] = {}   # experiment name -> last error

    def __call__(self, exp_dir: Path) -> bool:
        if not exp_dir.exists():
            return True
        with self.lock:
            try:
                self.sink.sync(exp_dir)
            except Exception as e:   # noqa: BLE001 -- any failure: keep running, retry later
                self.failed[exp_dir.name] = f"{type(e).__name__}: {e}"
                log(f"sync of {exp_dir.name} failed: {self.failed[exp_dir.name]}")
                return False
            self.failed.pop(exp_dir.name, None)
            return True


# ---------------------------------------------------------------- the archive

def archive_paths(dest: Path, name: str, run: str) -> tuple[Path, Path]:
    """Where write_archive puts the archive and its manifest: beside the run
    folder DEST/<name>/<run>/, not inside it, so the archive doesn't hold itself."""
    return dest / name / f"{run}.tar.gz", dest / name / f"{run}.manifest.json"


def write_archive(exp_dir: Path, dest: Path, run: str) -> dict:
    """Packs experiments/<name>/ into DEST/<name>/<run>.tar.gz, with every path
    under <name>/<run>/ (the layout of the sync target), and then writes
    DEST/<name>/<run>.manifest.json: the archive's file count, size and sha256.
    Returns the manifest.

    It reads the local folder rather than the synced copy, so a final sync
    that failed doesn't leave the archive short. It skips the temporary files
    the sink skips, and files that vanish as it reads them. Each file is read
    whole before it is added, so one still being written (a job that ignored
    the interrupt) goes in as it was at that moment, not as a broken entry.
    Both files are written beside their final names and then renamed, so a
    manifest is there only when its archive is complete."""
    name = exp_dir.name
    archive, manifest_path = archive_paths(dest, name, run)
    archive.parent.mkdir(parents=True, exist_ok=True)
    tmp = archive.with_name(f".{archive.name}.podrunner-tmp")
    root = f"{name}/{run}"
    files = 0
    try:
        with tarfile.open(tmp, "w:gz") as tar:
            for src in sorted(exp_dir.rglob("*")):
                if src.is_dir() or src.suffix in (".tmp", ".podrunner-tmp"):
                    continue
                try:
                    data = src.read_bytes()
                    mtime = src.stat().st_mtime
                except FileNotFoundError:
                    continue
                info = tarfile.TarInfo(f"{root}/{src.relative_to(exp_dir).as_posix()}")
                info.size, info.mtime, info.mode = len(data), mtime, 0o644
                tar.addfile(info, io.BytesIO(data))
                files += 1
        digest = hashlib.sha256()
        with open(tmp, "rb") as f:
            for block in iter(lambda: f.read(1 << 20), b""):
                digest.update(block)
        os.replace(tmp, archive)
    finally:
        tmp.unlink(missing_ok=True)
    manifest = {"experiment": name, "run_code": run, "archive": archive.name, "root": root,
                "files": files, "bytes": archive.stat().st_size, "sha256": digest.hexdigest()}
    tmp = manifest_path.with_name(f".{manifest_path.name}.podrunner-tmp")
    try:
        tmp.write_text(json.dumps(manifest, indent=2) + "\n")
        os.replace(tmp, manifest_path)
    finally:
        tmp.unlink(missing_ok=True)
    return manifest


# ---------------------------------------------------------------- Ollama

class OllamaServer:
    """`ollama serve` in the background, for the life of the runner."""

    def __init__(self):
        self.proc = None

    def start(self, timeout_s: float = 120) -> None:
        from tbd.eval.models import OLLAMA
        self.proc = subprocess.Popen(["ollama", "serve"], stdin=subprocess.DEVNULL)
        deadline = time.monotonic() + timeout_s
        while True:
            try:
                with urllib.request.urlopen(f"{OLLAMA}/api/tags", timeout=5):
                    return
            except OSError as e:
                if self.proc.poll() is not None:
                    raise RuntimeError(f"ollama serve exited ({self.proc.returncode})") from e
                if time.monotonic() > deadline:
                    raise RuntimeError(f"Ollama at {OLLAMA} not answering after {timeout_s:.0f}s") from e
                time.sleep(1)

    def stop(self) -> None:
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(30)
            except subprocess.TimeoutExpired:
                self.proc.kill()


def run_ollama(args: list[str]) -> int:
    """`ollama ARGS`; its exit status."""
    return subprocess.run(["ollama", *args], stdin=subprocess.DEVNULL).returncode


class PodModels:
    """Pulls each model just before its first job and removes it when another
    model is needed, so the disk holds the models in use and not the rest.

    Models can't live on a RunPod network volume: Ollama can't write a model's
    manifest there, because the volume refuses chmod and utime. So they go on
    the container disk, whose size is fixed when the pod is created.

    tbd.eval.experiment.run calls acquire() before each job and release() once
    no job of that model is left in the definition; the runner releases every
    model after each definition. A released model stays on disk until the
    next acquire() of another model removes it, so a model that the next
    definition starts with isn't pulled twice. Everything runs on the
    experiment runner's own thread, one call at a time."""

    def __init__(self, ollama=run_ollama):
        self.ollama = ollama
        self.pulled: set[str] = set()   # pulled by this runner and not removed
        self.idle: list[str] = []       # pulled, and no job is left that needs them

    def acquire(self, model: str) -> str | None:
        """Make the model ready: None, or why it can't be."""
        if model in self.idle:
            self.idle.remove(model)
        for old in list(self.idle):
            self._remove(old)
        if model in self.pulled:
            return None
        log(f"pulling {model}")
        code = self.ollama(["pull", model])
        if code:
            return f"ollama pull {model} failed (exit {code})"
        self.pulled.add(model)
        return None

    def release(self, model: str) -> None:
        if model in self.pulled and model not in self.idle:
            self.idle.append(model)

    def release_all(self) -> None:
        for model in sorted(self.pulled):
            self.release(model)

    def _remove(self, model: str) -> None:
        self.idle.remove(model)
        self.pulled.discard(model)
        log(f"removing {model}")
        # Unload it first: a model still loaded may hold its files open, and
        # their space would then not be freed (unchecked). Not loaded is fine.
        self.ollama(["stop", model])
        code = self.ollama(["rm", model])
        if code:
            log(f"ollama rm {model} failed (exit {code}); it stays on disk")


# ---------------------------------------------------------------- the queue

@dataclass
class Item:
    path: Path
    name: str          # the experiment, i.e. the folder under --out
    models: list[str]  # the Ollama models it uses, in order (other providers' are not here)


def plan(paths: list[Path]) -> list[Item]:
    """Load and check every definition before anything runs."""
    items = []
    for path in paths:
        defn, jobs = experiment.load(path)
        items.append(Item(Path(path), defn["experiment"],
                          list(dict.fromkeys(j.model for j in jobs if j.provider == "ollama"))))
    return items


def run_definition(path: Path, out: Path, after_job, models: PodModels | None = None) -> int:
    """tbd.eval.experiment on one definition, with after_job() after every job.
    With models, each model is pulled before its first job (PodModels)."""
    def job(argv, stop, label=None):
        try:
            return experiment.subprocess_job(argv, stop, label=label)
        finally:
            after_job()
    try:
        return experiment.main([str(path), "--out", str(out)], run_job=job,
                               preflight=experiment.ollama_check, models=models)
    finally:
        if models:
            models.release_all()


class Lifetime:
    """Interrupts the run when the time is up, and gives up waiting for it
    `grace` seconds later."""

    def __init__(self, seconds: float, grace: float, interrupt, give_up):
        self.seconds, self.grace = seconds, grace
        self.interrupt, self.give_up = interrupt, give_up
        self.expired = threading.Event()
        self.timers: list[threading.Timer] = []

    def start(self) -> None:
        self._after(self.seconds, self._expire)

    def _after(self, seconds, fn):
        t = threading.Timer(seconds, fn)
        t.daemon = True
        t.start()
        self.timers.append(t)

    def _expire(self):
        log(f"maximum lifetime ({self.seconds:.0f}s) reached: stopping the running jobs")
        self.expired.set()
        self._after(self.grace, self.give_up)
        self.interrupt()

    def cancel(self) -> None:
        for t in self.timers:
            t.cancel()


def run_queue(items: list[Item], out: Path, sync: Syncer, run_def, stopped) -> list[tuple]:
    """Each definition in order, syncing after each of its jobs and after it.
    Returns [(item, exit code or None if not run)]."""
    results = []
    for item in items:
        if stopped():
            results.append((item, None))
            continue
        log(f"definition {item.path} -> {out / item.name}")
        exp_dir = out / item.name
        try:
            code = run_def(item.path, out, lambda d=exp_dir: sync(d))
        except SystemExit as e:   # argparse errors inside experiment.main
            code = e.code if isinstance(e.code, int) else 2
        sync(exp_dir)
        log(f"definition {item.path}: exit {code}")
        results.append((item, code))
        if code == EXIT_SIGNAL:
            break
    for item in items[len(results):]:
        results.append((item, None))
    return results


class Finish:
    """The last steps, exactly once, whichever way the runner ends: sync every
    experiment, archive each one (archive(exp_dir), when given), stop Ollama,
    run --on-exit.

    A failed archive is logged and remembered in archive_failed, and the rest
    go on. Archiving only reads the results, so they stay in the synced folder
    as they were, and --on-exit still runs (and serves that folder, on a pod
    set up that way)."""

    def __init__(self, items, out, sync, server, on_exit, run_shell=subprocess.run,
                 archive=None):
        self.items, self.out, self.sync, self.server = items, out, sync, server
        self.on_exit, self.run_shell, self.archive = on_exit, run_shell, archive
        self.lock, self.done = threading.Lock(), False
        self.archive_failed: dict[str, str] = {}   # experiment name -> error

    def __call__(self) -> bool:
        """True if the final sync of every experiment succeeded."""
        with self.lock:
            if self.done:
                return True
            self.done = True
            ok = all([self.sync(self.out / item.name) for item in self.items])
            if self.archive:
                self._archive_all()
            if self.server:
                self.server.stop()
            if self.on_exit:
                log(f"on exit: {self.on_exit}")
                try:
                    self.run_shell(["sh", "-c", self.on_exit], stdin=subprocess.DEVNULL)
                except OSError as e:
                    log(f"on-exit command failed: {e}")
            return ok

    def _archive_all(self) -> None:
        for item in self.items:
            exp_dir = self.out / item.name
            if not exp_dir.is_dir():
                continue
            try:
                m = self.archive(exp_dir)
            except Exception as e:   # noqa: BLE001 -- any failure: the folder is still there
                self.archive_failed[item.name] = f"{type(e).__name__}: {e}"
                log(f"archive of {item.name} failed: {self.archive_failed[item.name]}; "
                    "its folder is still synced")
                continue
            log(f"archive: {m['experiment']}/{m['archive']} ({m['files']} files, "
                f"{m['bytes']} bytes, sha256 {m['sha256'][:12]})")


def build_parser() -> argparse.ArgumentParser:
    env = os.environ.get
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("definitions", nargs="*", type=Path,
                   help="experiment YAML files, run in this order (default: TBD_DEFINITIONS)")
    p.add_argument("--out", type=Path, default=ROOT / "experiments")
    p.add_argument("--sync", default=env("TBD_SYNC"), metavar="DIR",
                   help="copy each experiment folder to DIR/<name>/<run code>/ as jobs finish")
    p.add_argument("--sync-command", default=env("TBD_SYNC_COMMAND"), metavar="TEMPLATE",
                   help="or run this copy command, with {src}, {name} and {run} filled in")
    p.add_argument("--run-code", default=env("TBD_RUN_CODE"), metavar="CODE",
                   help="this launch's run code (default: a new one, e.g. 20261120T1930Z-a3f9c1)")
    p.add_argument("--no-sync", action="store_true", help="run with no sync target")
    p.add_argument("--max-lifetime", default=env("TBD_MAX_LIFETIME", DEFAULT_LIFETIME),
                   help=f"stop after this long, e.g. 90m or 6h (default {DEFAULT_LIFETIME})")
    p.add_argument("--grace", default=DEFAULT_GRACE,
                   help="after the lifetime, how long to wait for interrupted jobs")
    p.add_argument("--on-exit", default=env("TBD_ON_EXIT"), metavar="COMMAND",
                   help="shell command run last, always (e.g. one that stops the pod)")
    p.add_argument("--serve-ollama", action="store_true",
                   help="start `ollama serve` here, and pull each model before its jobs")
    p.add_argument("--dry-run", action="store_true",
                   help="check the definitions and show the plan; start, pull and run nothing")
    return p


def main(argv: list[str] | None = None, *, run_def=run_definition, ollama=run_ollama,
         server_factory=OllamaServer, gpu=gpu_name, cpu_threads=cpu_quota, interrupt=None,
         run_shell=subprocess.run,
         hard_exit=os._exit) -> int:
    p = build_parser()
    args = p.parse_args(argv)
    paths = args.definitions or [Path(x) for x in os.environ.get("TBD_DEFINITIONS", "").split()]
    if not paths:
        p.error("no experiment definitions (arguments or TBD_DEFINITIONS)")
    try:
        lifetime_s, grace_s = parse_duration(args.max_lifetime), parse_duration(args.grace)
        run_code = check_run_code(args.run_code) if args.run_code else new_run_code()
        sink = make_sink(args.sync, args.sync_command, args.no_sync, run_code)
        items = plan(paths)
    except (ValueError, OSError) as e:   # DefinitionError is a ValueError
        p.error(str(e))

    models = list(dict.fromkeys(m for item in items for m in item.models))
    log(f"{len(items)} definition(s): {', '.join(str(i.path) for i in items)}")
    log(f"ollama models: {', '.join(models) or '(none: every model is served elsewhere)'}")
    log(f"run code: {run_code}")
    log(f"sync: {sink}")
    log(f"maximum lifetime: {lifetime_s:.0f}s; on exit: {args.on_exit or '(nothing)'}")
    if args.dry_run:
        for item in items:
            experiment.main([str(item.path), "--out", str(args.out), "--dry-run"])
        return 0

    started = time.monotonic()
    stop = {"signum": None}

    def on_signal(signum, frame):
        if stop["signum"] is None:
            log(f"{signal.Signals(signum).name}: no further definition will start")
        stop["signum"] = stop["signum"] or signum

    previous = {s: signal.signal(s, on_signal) for s in (signal.SIGINT, signal.SIGTERM)}
    sync = Syncer(sink)
    # Ollama is started only for a queue that has an ollama model.
    server = server_factory() if args.serve_ollama and models else None
    archive = (functools.partial(write_archive, dest=sink.dest, run=run_code)
               if isinstance(sink, LocalDirSink) else None)
    finish = Finish(items, args.out, sync, server, args.on_exit, run_shell, archive)

    def give_up():
        log(f"jobs still running {grace_s:.0f}s after the lifetime ran out: exiting anyway")
        finish()
        hard_exit(EXIT_LIFETIME)

    lifetime = Lifetime(lifetime_s, grace_s,
                        interrupt or (lambda: os.kill(os.getpid(), signal.SIGTERM)), give_up)
    lifetime.start()
    results: list[tuple] = []
    if server:
        run_def = functools.partial(run_def, models=PodModels(ollama))
    try:
        if server:
            server.start()
        os.environ["TBD_RUN_CODE"] = run_code
        os.environ["TBD_HOST_ID"] = os.environ.get("TBD_HOST_ID") or host_id()
        if not os.environ.get("TBD_GPU"):
            name = gpu()
            if name:
                os.environ["TBD_GPU"] = name
            else:
                os.environ.pop("TBD_GPU", None)
        if server and not os.environ.get("TBD_NUM_THREAD"):
            n = cpu_threads()
            if n:
                os.environ["TBD_NUM_THREAD"] = str(n)
        log(f"gpu: {os.environ.get('TBD_GPU')}; host: {os.environ['TBD_HOST_ID']}; "
            f"num_thread: {os.environ.get('TBD_NUM_THREAD') or '(Ollama chooses)'}")
        results = run_queue(items, args.out, sync, run_def,
                            stopped=lambda: stop["signum"] is not None or lifetime.expired.is_set())
    except Exception as e:   # noqa: BLE001 -- a setup failure still runs Finish (stops the pod)
        log(f"error: {type(e).__name__}: {e}")
    finally:
        lifetime.cancel()
        synced = finish()
        for s, handler in previous.items():
            signal.signal(s, handler)

    hours = (time.monotonic() - started) / 3600
    log(f"done after {hours:.2f} h")
    for item, code in results:
        log(f"  {item.path}: " + ("not run" if code is None else f"exit {code}"))
    for name, error in sync.failed.items():
        log(f"  sync of {name} failed: {error}")
    for name, error in finish.archive_failed.items():
        log(f"  archive of {name} failed: {error}")
    if lifetime.expired.is_set():
        return EXIT_LIFETIME
    if stop["signum"] is not None or any(code == EXIT_SIGNAL for _, code in results):
        return EXIT_SIGNAL
    ok = results and len(results) == len(items) and all(code == 0 for _, code in results)
    return 0 if ok and synced else 1


if __name__ == "__main__":
    raise SystemExit(main())
