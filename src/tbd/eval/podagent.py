"""Pod agent: a small server on a pod (or any machine) that accepts a run, reports
its progress and serves its results while it runs.

    TBD_AGENT_TOKEN=... python -m tbd.eval.podagent --workdir /workspace/agent --port 8000

The pod runner (tbd.eval.podrunner) runs the definitions a pod was started
with, once, and its results are served only after it ends. The agent is for a
machine that stays up and is sent runs over HTTP, one at a time, each with
prompts and code that may have been written minutes earlier.

A run arrives in two requests.

1. A bundle: a tar.gz of a checkout's src/tbd, tasks/, facts/ and
   vendor/atari2600/ (make_bundle). The agent unpacks it under
   <workdir>/bundles/<sha256>/, once for each distinct bundle.
2. The run: its id, the bundle's sha256, the experiment definition's text, a
   time limit and the commit the bundle was made from.

The agent then starts the bundle's own pod runner as a subprocess, with the
bundle's src first on PYTHONPATH. So the code that runs, and the tasks and
facts it finds (tbd.paths looks beside its own source), are the bundle's and
not the image's. A change to a prompt, a task or the harness therefore needs
no new image. Only a change to this agent, or to DASM, racer-check or Ollama,
does. The pod runner gets:

    --max-lifetime  the run's time limit: at the limit the running jobs are
                    interrupted and no further job starts
    --grace 20s     how long it then waits for those jobs before it exits anyway
    --run-code      the run's id
    --out, --sync   folders under <workdir>/runs/<id>/; --sync is what makes
                    the pod runner write the experiment's archive at exit
    --serve-ollama  only when TBD_AGENT_SERVE_OLLAMA is set; the pod runner
                    then starts Ollama if the definition has an ollama model

and TBD_GIT_SHA set to the bundle's commit, because the unpacked bundle has
no .git and the image's own commit would be the wrong one to record.

One run at a time: a run is refused while another is running. Cancelling
sends the pod runner SIGTERM, and kills its process group if it is still
there CANCEL_KILL_S seconds later. A run still going KILL_MARGIN_S seconds
past its time limit is killed the same way.

Requests (all JSON unless noted; every one needs the token):

    GET  /status                         the agent, and the current or last run
    PUT  /bundles/<sha256>               body: the bundle (tar.gz)
    POST /runs                           {"id", "bundle", "definition", "time_limit_s", "git_sha"}
    GET  /runs/<id>                      the run's state, jobs and samples (run_status)
    POST /runs/<id>/cancel
    GET  /runs/<id>/samples/<job>/<n>    one finished sample's folder, as a tar.gz
    GET  /runs/<id>/archive              the experiment's archive, once the run has ended
    GET  /runs/<id>/manifest             that archive's manifest (file count, sha256)
    GET  /runs/<id>/log                  what the pod runner printed, as text

The token. A RunPod pod's proxy URL can be reached by anyone, and the agent
runs the code it is sent. So the agent only starts with TBD_AGENT_TOKEN set
(or --no-token, for a machine nobody else can reach), and refuses a request
whose `Authorization: Bearer <token>` header doesn't carry the same value.

AgentClient is the other end: what a program that sends runs calls.
"""

from __future__ import annotations

import argparse
import hashlib
import hmac
import io
import json
import os
import re
import signal
import subprocess
import sys
import tarfile
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path, PurePosixPath

import yaml

from tbd.paths import ROOT

BUNDLE_DIRS = ("src/tbd", "tasks", "facts", "vendor/atari2600")
BUNDLE_SKIP = {"__pycache__", ".pytest_cache", ".DS_Store"}
MAX_BODY = 512 << 20
GRACE = "20s"
CANCEL_KILL_S = 10
KILL_MARGIN_S = 90
ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,99}")
SHA = re.compile(r"[0-9a-f]{64}")


def log(msg: str) -> None:
    print(f"[podagent] {msg}", flush=True)


# ---------------------------------------------------------------- bundles

def make_bundle(root: Path = ROOT, extra_tasks: Path | None = None,
                facts: Path | None = None) -> bytes:
    """A tar.gz of what a run needs from a checkout: BUNDLE_DIRS under `root`.
    `extra_tasks`, a folder of <task>/<variant>/ folders, is added under
    tasks/ on top (a run's own variants, which aren't in the repository).
    `facts`, a folder of fact files, is sent as facts/ in place of the
    checkout's store (a relaunch's own facts, which a person has not yet
    accepted into the store). Entries are sorted and carry no times or owners, so the same files always
    make the same bundle, and the agent unpacks each distinct one once."""
    files: dict[str, Path] = {}
    def add(folder: Path, prefix: str) -> None:
        for path in sorted(folder.rglob("*")):
            if path.is_file() and not BUNDLE_SKIP & set(path.parts):
                files[f"{prefix}/{path.relative_to(folder).as_posix()}"] = path
    for d in BUNDLE_DIRS:
        add(facts if facts and d == "facts" else root / d, d)
    if extra_tasks:
        add(extra_tasks, "tasks")
    buf = io.BytesIO()
    # mtime=0 in the gzip header too, or two builds of the same files differ.
    with tarfile.open(fileobj=buf, mode="w:gz", compresslevel=6,
                      format=tarfile.PAX_FORMAT) as tar:
        for name in sorted(files):
            data = files[name].read_bytes()
            info = tarfile.TarInfo(name)
            info.size, info.mode = len(data), 0o644
            tar.addfile(info, io.BytesIO(data))
    raw = bytearray(buf.getvalue())
    raw[4:8] = b"\0\0\0\0"   # the gzip header's mtime
    return bytes(raw)


def unpack_bundle(data: bytes, dest: Path) -> int:
    """Unpack a bundle into `dest`; the number of files. Only plain files
    under BUNDLE_DIRS are accepted: no links, absolute paths or '..'."""
    count = 0
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as tar:
        for m in tar.getmembers():
            p = PurePosixPath(m.name)
            if m.isdir():
                continue
            if not m.isfile() or p.is_absolute() or ".." in p.parts \
                    or not any(m.name.startswith(d + "/") for d in BUNDLE_DIRS):
                raise ValueError(f"bundle: unexpected entry {m.name!r}")
            out = dest.joinpath(*p.parts)
            out.parent.mkdir(parents=True, exist_ok=True)
            with tar.extractfile(m) as src:
                out.write_bytes(src.read())
            count += 1
    return count


# ---------------------------------------------------------------- a run's progress

def _json(path: Path):
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return None


def job_status(job_dir: Path, planned: dict | None = None) -> dict:
    """One job's progress, from its folder (which may not exist yet).

    status   metrics.json's status (running, completed, interrupted, failed),
             or "waiting" before case0 made the folder.
    samples  one entry for each planned sample: its state, the number of
             attempts logged so far and the last attempt's grade category.
             A sample is "finished" once case0 has counted it done,
             "running" when it is the next one of a running job, "stopped"
             when the job ended before it, else "waiting"."""
    planned = planned or {}
    metrics = _json(job_dir / "metrics.json") or {}
    config = _json(job_dir / "config.json") or {}
    attempts: dict[int, list[dict]] = {}
    try:
        for line in (job_dir / "attempts.jsonl").read_text().splitlines():
            if line.strip():
                a = json.loads(line)
                attempts.setdefault(a["sample"], []).append(a)
    except (OSError, ValueError, KeyError):
        pass
    status = metrics.get("status") or "waiting"
    total = metrics.get("samples_planned") or planned.get("samples") or 0
    done = metrics.get("samples_done", 0)
    samples = []
    for i in range(total):
        logged = attempts.get(i, [])
        last = (logged[-1].get("grade") or {}) if logged else {}
        state = ("finished" if i < done else
                 "running" if status == "running" and i == done else
                 "waiting" if status in ("running", "waiting") else "stopped")
        samples.append({"sample": i, "state": state, "attempts": len(logged),
                        "passed": bool(last.get("ok")), "category": last.get("category")})
    return {"job": job_dir.name, "status": status, "error": metrics.get("error"),
            "model": config.get("model") or planned.get("model"),
            "task": config.get("task") or planned.get("task"),
            "variant": config.get("variant") or planned.get("variant"),
            "samples": samples}


def jobs_status(exp_dir: Path) -> list[dict]:
    """Every job of the experiment: the ones the runner listed in jobs.json
    (which it writes before the first job starts), in that order, then any
    other job folder found."""
    planned = {j["job_id"]: {"model": j.get("model"), "task": j.get("task"),
                             "variant": j.get("variant"),
                             "samples": (j.get("settings") or {}).get("samples", 10)}
               for j in _json(exp_dir / "jobs.json") or []}
    names = list(planned)
    if (exp_dir / "jobs").is_dir():
        names += sorted(d.name for d in (exp_dir / "jobs").iterdir()
                        if d.is_dir() and d.name not in planned)
    return [job_status(exp_dir / "jobs" / n, planned.get(n)) for n in names]


def sample_archive(job_dir: Path, sample: int) -> bytes:
    """The sample's folder as a tar.gz, with paths starting sample-NN/, plus
    the job's config.json beside it."""
    folder = job_dir / f"sample-{sample:02d}"
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        paths = [(p, f"{folder.name}/{p.relative_to(folder).as_posix()}")
                 for p in sorted(folder.rglob("*")) if p.is_file()]
        if (job_dir / "config.json").exists():
            paths.append((job_dir / "config.json", "config.json"))
        for path, name in paths:
            try:
                data = path.read_bytes()
            except FileNotFoundError:
                continue
            info = tarfile.TarInfo(name)
            info.size, info.mode, info.mtime = len(data), 0o644, path.stat().st_mtime
            tar.addfile(info, io.BytesIO(data))
    return buf.getvalue()


# ---------------------------------------------------------------- the agent

class Refused(Exception):
    """A request the agent won't serve: (HTTP status, message)."""

    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status, self.message = status, message


def runner_argv(run: dict, run_dir: Path) -> list[str]:
    """The pod runner's command line for a run."""
    argv = [sys.executable, "-m", "tbd.eval.podrunner", str(run_dir / "definition.yaml"),
            "--out", str(run_dir / "out"), "--sync", str(run_dir / "sync"),
            "--run-code", run["id"], "--max-lifetime", f"{run['time_limit_s']:g}s",
            "--grace", GRACE]
    if os.environ.get("TBD_AGENT_SERVE_OLLAMA"):
        argv.append("--serve-ollama")
    return argv


class Agent:
    """The agent's state: its work folder, and the run in progress, if any.
    `runner(run, run_dir)` gives the command that runs a run (runner_argv)."""

    def __init__(self, workdir: Path, runner=runner_argv):
        # Absolute: the pod runner is started in the bundle's folder, not here.
        self.workdir, self.runner = Path(workdir).resolve(), runner
        self.lock = threading.Lock()
        self.proc: subprocess.Popen | None = None
        self.current: str | None = None   # the id of the run in progress, or the last one
        (self.workdir / "bundles").mkdir(parents=True, exist_ok=True)
        (self.workdir / "runs").mkdir(parents=True, exist_ok=True)

    # -- bundles

    def bundle_dir(self, sha: str) -> Path:
        return self.workdir / "bundles" / sha

    def put_bundle(self, sha: str, data: bytes) -> dict:
        if not SHA.fullmatch(sha):
            raise Refused(400, "a bundle is named by its sha256")
        if hashlib.sha256(data).hexdigest() != sha:
            raise Refused(400, "the body's sha256 is not the one in the URL")
        dest = self.bundle_dir(sha)
        if dest.exists():
            return {"bundle": sha, "new": False}
        tmp = dest.with_name(f".{sha}.{os.getpid()}.{threading.get_ident()}")
        try:
            files = unpack_bundle(data, tmp)
        except (ValueError, tarfile.TarError, OSError) as e:
            raise Refused(400, f"not a bundle: {e}") from None
        try:
            tmp.rename(dest)
        except OSError:   # another request unpacked the same bundle meanwhile
            pass
        log(f"bundle {sha[:12]}: {files} files")
        return {"bundle": sha, "new": True, "files": files}

    # -- runs

    def run_dir(self, run_id: str) -> Path:
        if not ID.fullmatch(run_id):
            raise Refused(400, f"not a run id: {run_id!r}")
        return self.workdir / "runs" / run_id

    def busy(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def start(self, body: dict) -> dict:
        run_id, sha = str(body.get("id", "")), str(body.get("bundle", ""))
        run_dir = self.run_dir(run_id)
        try:
            limit = float(body["time_limit_s"])
            defn = yaml.safe_load(body["definition"])
            name = defn["experiment"]
        except (KeyError, TypeError, ValueError, yaml.YAMLError) as e:
            raise Refused(400, f"a run needs id, bundle, definition and time_limit_s: {e}") from None
        if limit <= 0 or not isinstance(name, str) or not ID.fullmatch(name):
            raise Refused(400, "time_limit_s must be positive, and the definition's "
                               "experiment a folder name")
        if not SHA.fullmatch(sha) or not self.bundle_dir(sha).is_dir():
            raise Refused(409, f"bundle {sha[:12]} is not here: PUT /bundles/<sha256> first")
        with self.lock:
            if self.busy():
                raise Refused(409, f"run {self.current} is still running; one run at a time")
            if run_dir.exists():
                raise Refused(409, f"run {run_id} exists; runs are never overwritten")
            run_dir.mkdir(parents=True)
            (run_dir / "definition.yaml").write_text(body["definition"])
            run = {"id": run_id, "bundle": sha, "experiment": name, "time_limit_s": limit,
                   "git_sha": str(body.get("git_sha") or ""), "started_at": time.time()}
            bundle = self.bundle_dir(sha)
            env = {**os.environ, "PYTHONPATH": str(bundle / "src"), "TBD_GIT_SHA": run["git_sha"]}
            env.pop("TBD_RUN_CODE", None)
            out = open(run_dir / "runner.log", "wb")
            self.proc = subprocess.Popen(self.runner(run, run_dir), cwd=bundle, env=env,
                                         stdin=subprocess.DEVNULL, stdout=out,
                                         stderr=subprocess.STDOUT, start_new_session=True)
            out.close()
            run["pid"] = self.proc.pid
            (run_dir / "run.json").write_text(json.dumps(run, indent=2))
            self.current = run_id
            threading.Thread(target=self._watch, args=(self.proc, run_dir, limit),
                             daemon=True).start()
        log(f"run {run_id}: started ({name}, limit {limit:g}s, bundle {sha[:12]})")
        return self.run_status(run_id)

    def _watch(self, proc: subprocess.Popen, run_dir: Path, limit: float) -> None:
        """Wait for the run; kill it if it outlives its limit by KILL_MARGIN_S."""
        try:
            code = proc.wait(limit + KILL_MARGIN_S)
        except subprocess.TimeoutExpired:
            log(f"run {run_dir.name}: still running {KILL_MARGIN_S}s past its limit; killing it")
            self._kill(proc)
            code = proc.wait()
        tmp = run_dir / "exit.json.tmp"
        tmp.write_text(json.dumps({"exit_code": code, "ended_at": time.time()}))
        os.replace(tmp, run_dir / "exit.json")
        log(f"run {run_dir.name}: ended, exit {code}")

    @staticmethod
    def _kill(proc: subprocess.Popen, sig=signal.SIGKILL) -> None:
        try:
            os.killpg(proc.pid, sig)
        except (ProcessLookupError, PermissionError):
            pass

    def cancel(self, run_id: str) -> dict:
        self.run_dir(run_id)
        with self.lock:
            proc = self.proc if self.current == run_id and self.busy() else None
        if proc:
            log(f"run {run_id}: cancelled")
            (self.run_dir(run_id) / "cancelled").write_text("")
            proc.send_signal(signal.SIGTERM)
            timer = threading.Timer(CANCEL_KILL_S,
                                    lambda: proc.poll() is None and self._kill(proc))
            timer.daemon = True
            timer.start()
        return self.run_status(run_id)

    def exp_dir(self, run_id: str) -> Path:
        run = _json(self.run_dir(run_id) / "run.json")
        if run is None:
            raise Refused(404, f"no run {run_id}")
        return self.run_dir(run_id) / "out" / run["experiment"]

    def run_status(self, run_id: str) -> dict:
        """The run: state "running", "ended" (the queue finished or the time
        limit ran out; see exit_code, 124 for the limit) or "cancelled";
        whether its archive is ready; and its jobs (jobs_status)."""
        run_dir = self.run_dir(run_id)
        run = _json(run_dir / "run.json")
        if run is None:
            raise Refused(404, f"no run {run_id}")
        ended = _json(run_dir / "exit.json")
        running = self.current == run_id and self.busy()
        state = ("running" if running or not ended else
                 "cancelled" if (run_dir / "cancelled").exists() else "ended")
        return {"id": run_id, "experiment": run["experiment"], "state": state,
                "exit_code": (ended or {}).get("exit_code"),
                "elapsed_s": round(((ended or {}).get("ended_at") or time.time())
                                   - run["started_at"], 1),
                "time_limit_s": run["time_limit_s"],
                "archive": state != "running" and self._archive(run_id, ".tar.gz").exists(),
                "jobs": jobs_status(self.exp_dir(run_id))}

    def _archive(self, run_id: str, suffix: str) -> Path:
        run = _json(self.run_dir(run_id) / "run.json") or {}
        return self.run_dir(run_id) / "sync" / str(run.get("experiment")) / f"{run_id}{suffix}"

    def status(self) -> dict:
        return {"agent": "tbd-podagent", "host": os.environ.get("RUNPOD_POD_ID") or os.uname().nodename,
                "busy": self.busy(),
                "run": self.run_status(self.current) if self.current else None}

    def sample(self, run_id: str, job: str, sample: str) -> bytes:
        if not ID.fullmatch(job) or not sample.isdigit():
            raise Refused(400, "samples are /runs/<id>/samples/<job>/<number>")
        job_dir = self.exp_dir(run_id) / "jobs" / job
        states = {s["sample"]: s["state"] for s in job_status(job_dir)["samples"]}
        if states.get(int(sample)) not in ("finished", "stopped") \
                or not (job_dir / f"sample-{int(sample):02d}").is_dir():
            raise Refused(404, f"sample {sample} of {job} has no finished folder yet")
        return sample_archive(job_dir, int(sample))

    def file(self, run_id: str, what: str) -> bytes:
        path = {"archive": self._archive(run_id, ".tar.gz"),
                "manifest": self._archive(run_id, ".manifest.json"),
                "log": self.run_dir(run_id) / "runner.log"}[what]
        if what != "log" and self.current == run_id and self.busy():
            raise Refused(409, f"run {run_id} is still running; its archive isn't written yet")
        try:
            return path.read_bytes()
        except OSError:
            raise Refused(404, f"run {run_id} has no {what}") from None


# ---------------------------------------------------------------- HTTP

def make_handler(agent: Agent, token: str | None):
    class Handler(BaseHTTPRequestHandler):
        server_version = "tbd-podagent"

        def log_message(self, fmt, *args):   # one line per request is noise at 1 Hz
            pass

        def _send(self, status: int, body: bytes, ctype: str) -> None:
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _json(self, status: int, obj) -> None:
            self._send(status, json.dumps(obj).encode(), "application/json")

        def _body(self) -> bytes:
            n = int(self.headers.get("Content-Length") or 0)
            if n > MAX_BODY:
                raise Refused(413, "body too large")
            return self.rfile.read(n)

        def _handle(self, method: str) -> None:
            try:
                if token is not None:
                    given = (self.headers.get("Authorization") or "").removeprefix("Bearer ").strip()
                    if not hmac.compare_digest(given.encode(), token.encode()):
                        raise Refused(401, "missing or wrong token")
                parts = [p for p in self.path.split("?")[0].split("/") if p]
                self._route(method, parts)
            except Refused as e:
                self._json(e.status, {"error": e.message})
            except Exception as e:   # noqa: BLE001 -- a bug must not take the agent down
                log(f"error on {method} {self.path}: {type(e).__name__}: {e}")
                self._json(500, {"error": f"{type(e).__name__}: {e}"})

        def _route(self, method: str, parts: list[str]) -> None:
            match (method, parts):
                case ("GET", ["status"]):
                    self._json(200, agent.status())
                case ("PUT", ["bundles", sha]):
                    self._json(200, agent.put_bundle(sha, self._body()))
                case ("POST", ["runs"]):
                    try:
                        body = json.loads(self._body())
                    except ValueError:
                        raise Refused(400, "the body must be JSON") from None
                    self._json(201, agent.start(body))
                case ("GET", ["runs", run_id]):
                    self._json(200, agent.run_status(run_id))
                case ("POST", ["runs", run_id, "cancel"]):
                    self._json(200, agent.cancel(run_id))
                case ("GET", ["runs", run_id, "samples", job, sample]):
                    self._send(200, agent.sample(run_id, job, sample), "application/gzip")
                case ("GET", ["runs", run_id, ("archive" | "manifest" | "log") as what]):
                    ctype = {"archive": "application/gzip", "manifest": "application/json",
                             "log": "text/plain; charset=utf-8"}[what]
                    self._send(200, agent.file(run_id, what), ctype)
                case _:
                    raise Refused(404, f"no such request: {method} /{'/'.join(parts)}")

        def do_GET(self):
            self._handle("GET")

        def do_POST(self):
            self._handle("POST")

        def do_PUT(self):
            self._handle("PUT")

    return Handler


def serve(agent: Agent, token: str | None, host: str, port: int) -> ThreadingHTTPServer:
    server = ThreadingHTTPServer((host, port), make_handler(agent, token))
    server.daemon_threads = True
    return server


# ---------------------------------------------------------------- the client

class AgentError(Exception):
    """The agent refused a request or couldn't be reached."""


class AgentClient:
    """Calls one agent. `url` is its root, e.g. https://<pod-id>-8000.proxy.runpod.net
    or http://127.0.0.1:8000."""

    def __init__(self, url: str, token: str | None = None, timeout: float = 60):
        self.url, self.token, self.timeout = url.rstrip("/"), token, timeout

    def _call(self, method: str, path: str, body: bytes | None = None,
              ctype: str = "application/json", timeout: float | None = None) -> bytes:
        headers = {"User-Agent": "tbd-podagent-client"}
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        if body is not None:
            headers["Content-Type"] = ctype
        req = urllib.request.Request(self.url + path, data=body, method=method, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=timeout or self.timeout) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            try:
                message = json.loads(e.read()).get("error", "")
            except ValueError:
                message = ""
            raise AgentError(f"{method} {path}: HTTP {e.code} {message}".strip()) from None
        except OSError as e:
            raise AgentError(f"{method} {path}: {type(e).__name__}: {e}") from None

    def status(self) -> dict:
        return json.loads(self._call("GET", "/status"))

    def put_bundle(self, data: bytes) -> str:
        """Send the bundle; its sha256, which a run names it by."""
        sha = hashlib.sha256(data).hexdigest()
        self._call("PUT", f"/bundles/{sha}", data, "application/gzip", timeout=600)
        return sha

    def start(self, run_id: str, bundle: str, definition: str, time_limit_s: float,
              git_sha: str = "") -> dict:
        body = {"id": run_id, "bundle": bundle, "definition": definition,
                "time_limit_s": time_limit_s, "git_sha": git_sha}
        return json.loads(self._call("POST", "/runs", json.dumps(body).encode()))

    def run(self, run_id: str) -> dict:
        return json.loads(self._call("GET", f"/runs/{run_id}"))

    def cancel(self, run_id: str) -> dict:
        return json.loads(self._call("POST", f"/runs/{run_id}/cancel", b""))

    def sample(self, run_id: str, job: str, sample: int) -> bytes:
        return self._call("GET", f"/runs/{run_id}/samples/{job}/{sample}", timeout=300)

    def archive(self, run_id: str) -> tuple[bytes, dict]:
        """The run's archive and its manifest, with the sha256 checked."""
        manifest = json.loads(self._call("GET", f"/runs/{run_id}/manifest"))
        data = self._call("GET", f"/runs/{run_id}/archive", timeout=600)
        if hashlib.sha256(data).hexdigest() != manifest.get("sha256"):
            raise AgentError(f"run {run_id}: the archive's sha256 is not the manifest's")
        return data, manifest

    def log(self, run_id: str) -> str:
        return self._call("GET", f"/runs/{run_id}/log").decode("utf-8", "replace")


# ---------------------------------------------------------------- CLI

def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--workdir", type=Path, default=Path(os.environ.get("TBD_AGENT_WORKDIR")
                                                        or "/workspace/agent"))
    p.add_argument("--host", default="0.0.0.0")
    p.add_argument("--port", type=int, default=int(os.environ.get("TBD_AGENT_PORT") or 8000))
    p.add_argument("--no-token", action="store_true",
                   help="accept requests without a token (only on a machine nobody else can reach)")
    args = p.parse_args(argv)
    token = os.environ.get("TBD_AGENT_TOKEN") or None
    if not token and not args.no_token:
        p.error("set TBD_AGENT_TOKEN (the agent runs the code it is sent), or pass --no-token")
    server = serve(Agent(args.workdir), None if args.no_token else token, args.host, args.port)
    log(f"listening on {args.host}:{args.port}; work folder {args.workdir}; "
        f"token {'required' if not args.no_token else 'NOT required'}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
