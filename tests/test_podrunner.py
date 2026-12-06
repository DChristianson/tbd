"""Pod runner: queue order, sync after every job, the lifetime limit, sync targets.
The experiment runner, Ollama and nvidia-smi are stubbed; nothing runs a model."""

import json
import os
import shutil
import subprocess
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

import pytest
import yaml

from tbd.eval import case0, experiment, podrunner
from tbd.eval.jobrecords import compute

DEFN = {
    "experiment": "exp",
    "models": [{"model": "llama3.1"}],
    "facts": ["none"],
    "tasks": [{"id": "t1", "variants": ["canonical", "blue"]}],
    "modes": ["one-shot"],
    "samples": 1,
}


def write_defn(tmp_path, name, **changes):
    path = tmp_path / f"{name}.yaml"
    path.write_text(yaml.safe_dump({**DEFN, "experiment": name, **changes}))
    return path


class StubRun:
    """Stands in for run_definition: makes one file per 'job' and calls after_job."""

    def __init__(self, jobs=2, codes=None, block=None):
        self.jobs, self.codes, self.block = jobs, codes or {}, block
        self.order, self.synced_after = [], []

    def __call__(self, path, out, after_job):
        self.order.append(path.stem)
        exp_dir = out / path.stem
        for n in range(self.jobs):
            (exp_dir / "jobs" / f"job{n}").mkdir(parents=True, exist_ok=True)
            (exp_dir / "jobs" / f"job{n}" / "metrics.json").write_text('{"status": "completed"}')
            after_job()
            if self.block:
                if self.block.wait(5):
                    return podrunner.EXIT_SIGNAL
        return self.codes.get(path.stem, 0)


def run(tmp_path, argv, **kw):
    kw.setdefault("gpu", lambda: "NVIDIA RTX A6000")
    return podrunner.main([*argv, "--out", str(tmp_path / "out")], **kw)


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    for var in ("TBD_GPU", "TBD_HOST_ID", "RUNPOD_POD_ID", "TBD_SYNC", "TBD_SYNC_COMMAND",
                "TBD_DEFINITIONS", "TBD_ON_EXIT", "TBD_MAX_LIFETIME", "TBD_NUM_THREAD",
                "TBD_RUN_CODE"):
        monkeypatch.delenv(var, raising=False)


# ---------------------------------------------------------------- the queue

def test_runs_definitions_in_the_order_given_and_syncs_each(tmp_path):
    a, b, c = (write_defn(tmp_path, n) for n in ("zeta", "alpha", "mid"))
    stub = StubRun()
    dest = tmp_path / "durable"
    assert run(tmp_path, [str(a), str(b), str(c), "--sync", str(dest), "--run-code", "r1"],
               run_def=stub) == 0
    assert stub.order == ["zeta", "alpha", "mid"]
    for name in ("zeta", "alpha", "mid"):
        assert (dest / name / "r1" / "jobs" / "job1" / "metrics.json").exists()


def test_definitions_can_come_from_the_environment(tmp_path, monkeypatch):
    a, b = write_defn(tmp_path, "one"), write_defn(tmp_path, "two")
    monkeypatch.setenv("TBD_DEFINITIONS", f"{a} {b}")
    stub = StubRun()
    assert run(tmp_path, ["--no-sync"], run_def=stub) == 0
    assert stub.order == ["one", "two"]


def test_every_definition_is_checked_before_anything_runs(tmp_path, capsys):
    good, bad = write_defn(tmp_path, "good"), write_defn(tmp_path, "bad", modes=["nope"])
    stub = StubRun()
    with pytest.raises(SystemExit):
        run(tmp_path, [str(good), str(bad), "--no-sync"], run_def=stub)
    assert stub.order == []
    assert "unknown mode" in capsys.readouterr().err


def test_a_model_served_elsewhere_runs_and_starts_no_ollama(tmp_path):
    """Any provider is accepted. With no ollama model in the queue,
    --serve-ollama starts nothing and pulls nothing."""
    path = write_defn(tmp_path, "x", models=[{"provider": "runpod", "model": "qwen3"}])
    stub, started, calls = StubRun(), [], []
    assert run(tmp_path, [str(path), "--no-sync", "--serve-ollama"], run_def=stub,
               server_factory=lambda: started.append(1),
               ollama=lambda args: calls.append(args) or 0) == 0
    assert stub.order == ["x"] and started == [] and calls == []


def test_a_mixed_queue_serves_only_its_ollama_models(tmp_path):
    path = write_defn(tmp_path, "x", models=[{"provider": "anthropic", "model": "claude-opus-5-5"},
                                             {"model": "llama3.1"}])
    assert podrunner.plan([path])[0].models == ["llama3.1"]


def test_case0_records_no_compute_for_a_model_served_elsewhere(tmp_path, monkeypatch):
    monkeypatch.setattr(case0, "RACER_CHECK", Path(__file__))
    monkeypatch.setattr(case0, "toolchain", lambda: {})
    monkeypatch.setattr(case0, "run_cell", lambda *a: 0)
    monkeypatch.setattr("tbd.eval.runpod_client.health", lambda endpoint: None)
    monkeypatch.setenv("TBD_GPU", "NVIDIA L40S")
    monkeypatch.setenv("TBD_HOST_ID", "pod-1")
    assert case0.main(["--provider", "runpod", "--endpoint", "ep", "--model", "qwen3",
                       "--samples", "1", "--experiment", "e", "--out", str(tmp_path)]) == 0
    cfg = json.loads(next(tmp_path.glob("e/jobs/*/config.json")).read_text())
    assert cfg["compute"] is None


def test_a_sync_target_or_no_sync_is_required(tmp_path, capsys):
    path = write_defn(tmp_path, "x")
    with pytest.raises(SystemExit):
        run(tmp_path, [str(path)], run_def=StubRun())
    assert "--no-sync" in capsys.readouterr().err


def test_a_failed_definition_is_reported_and_the_next_runs(tmp_path):
    a, b = write_defn(tmp_path, "a"), write_defn(tmp_path, "b")
    stub = StubRun(codes={"a": 1})
    assert run(tmp_path, [str(a), str(b), "--no-sync"], run_def=stub) == 1
    assert stub.order == ["a", "b"]


def test_interrupted_definition_stops_the_queue(tmp_path):
    a, b = write_defn(tmp_path, "a"), write_defn(tmp_path, "b")
    stub = StubRun(codes={"a": podrunner.EXIT_SIGNAL})
    assert run(tmp_path, [str(a), str(b), "--no-sync"], run_def=stub) == podrunner.EXIT_SIGNAL
    assert stub.order == ["a"]


def test_serve_ollama_pulls_each_model_before_its_jobs_and_removes_it_after(tmp_path, monkeypatch):
    """Through the real experiment runner: one model on disk at a time, and a
    model the next definition starts with isn't pulled again."""
    a = write_defn(tmp_path, "a", models=[{"model": "llama3.1"}, {"model": "qwen3"}])
    b = write_defn(tmp_path, "b", models=[{"model": "qwen3"}, {"model": "llama3.1"}])
    events = []

    class Server:
        def start(self):
            events.append("start")

        def stop(self):
            events.append("stop")

    def fake_job(argv, stop, label=None):
        ns = case0.build_parser().parse_args(argv)
        job_id = experiment.job_id(ns.model, ns.task, ns.variant, ns.facts, ns.mode)
        events.append(("job", ns.experiment, ns.model))
        d = ns.out / ns.experiment / "jobs" / job_id
        d.mkdir(parents=True)
        (d / "metrics.json").write_text(json.dumps({"status": "completed"}))
        return 0

    def ollama(args):
        events.append(tuple(args))
        return 0

    monkeypatch.setattr(experiment, "subprocess_job", fake_job)
    monkeypatch.setattr(experiment, "ollama_check", lambda models: None)
    assert run(tmp_path, [str(a), str(b), "--no-sync", "--serve-ollama"],
               server_factory=Server, ollama=ollama) == 0
    assert events == [
        "start",
        ("pull", "llama3.1"), ("job", "a", "llama3.1"), ("job", "a", "llama3.1"),
        ("stop", "llama3.1"), ("rm", "llama3.1"),
        ("pull", "qwen3"), ("job", "a", "qwen3"), ("job", "a", "qwen3"),
        ("job", "b", "qwen3"), ("job", "b", "qwen3"),
        ("stop", "qwen3"), ("rm", "qwen3"),
        ("pull", "llama3.1"), ("job", "b", "llama3.1"), ("job", "b", "llama3.1"),
        "stop"]


def test_pod_models_reports_a_failed_pull_and_keeps_going_after_a_failed_rm():
    calls = []

    def ollama(args):
        calls.append(tuple(args))
        return {("pull", "bad"): 1, ("rm", "a"): 1}.get(tuple(args), 0)

    models = podrunner.PodModels(ollama)
    assert models.acquire("a") is None
    assert models.acquire("a") is None       # already pulled
    models.release("a")
    assert models.acquire("bad") == "ollama pull bad failed (exit 1)"
    assert calls == [("pull", "a"), ("stop", "a"), ("rm", "a"), ("pull", "bad")]
    models.release_all()                    # nothing pulled is left
    assert models.acquire("a") is None and calls[-1] == ("pull", "a")


def test_a_failed_pull_stops_that_definition_and_the_next_runs(tmp_path, monkeypatch):
    a = write_defn(tmp_path, "a", models=[{"model": "llama3.1"}, {"model": "qwen3"}])
    b = write_defn(tmp_path, "b", models=[{"model": "llama3.1"}])
    ran = []

    def fake_job(argv, stop, label=None):
        ns = case0.build_parser().parse_args(argv)
        ran.append((ns.experiment, ns.model))
        d = ns.out / ns.experiment / "jobs" / experiment.job_id(
            ns.model, ns.task, ns.variant, ns.facts, ns.mode)
        d.mkdir(parents=True)
        (d / "metrics.json").write_text(json.dumps({"status": "completed"}))
        return 0

    monkeypatch.setattr(experiment, "subprocess_job", fake_job)
    monkeypatch.setattr(experiment, "ollama_check", lambda models: None)
    code = run(tmp_path, [str(a), str(b), "--no-sync", "--serve-ollama"], server_factory=StubServer,
               ollama=lambda args: 1 if args == ["pull", "qwen3"] else 0)
    assert code == 1
    assert ran == [("a", "llama3.1")] * 2 + [("b", "llama3.1")] * 2


def test_a_setup_failure_still_runs_on_exit(tmp_path):
    path = write_defn(tmp_path, "a")
    calls = []

    class Server:
        def start(self):
            raise RuntimeError("ollama serve exited (1)")

        def stop(self):
            pass

    code = run(tmp_path, [str(path), "--no-sync", "--serve-ollama", "--on-exit", "stop-the-pod"],
               run_def=StubRun(), server_factory=Server,
               run_shell=lambda argv, **kw: calls.append(argv))
    assert code == 1
    assert calls == [["sh", "-c", "stop-the-pod"]]


def test_dry_run_runs_and_pulls_nothing(tmp_path, capsys):
    path = write_defn(tmp_path, "a")
    stub = StubRun()
    assert run(tmp_path, [str(path), "--sync", str(tmp_path / "d"), "--dry-run",
                          "--on-exit", "stop-the-pod"], run_def=stub,
               run_shell=lambda *a, **k: pytest.fail("on-exit ran")) == 0
    assert stub.order == []
    assert not (tmp_path / "d").exists()
    out = capsys.readouterr().out
    assert "llama3.1-t1-blue-none-one-shot" in out and "models: llama3.1" in out


# ---------------------------------------------------------------- sync after every job

def test_syncs_after_every_job_through_the_real_experiment_runner(tmp_path, monkeypatch):
    """run_definition wraps experiment's run_job: each job is synced as soon as it ends."""
    path = write_defn(tmp_path, "exp")
    out, dest = tmp_path / "out", tmp_path / "durable"
    seen_at_dest = []

    def fake_job(argv, stop, label=None):
        ns = case0.build_parser().parse_args(argv)
        job_id = experiment.job_id(ns.model, ns.task, ns.variant, ns.facts, ns.mode)
        # What is at the destination when this job starts: every earlier job.
        seen_at_dest.append(sorted(p.name for p in (dest / "exp" / "r1" / "jobs").glob("*")))
        d = out / "exp" / "jobs" / job_id
        d.mkdir(parents=True)
        (d / "metrics.json").write_text(json.dumps({"status": "completed"}))
        return 0

    monkeypatch.setattr(experiment, "subprocess_job", fake_job)
    monkeypatch.setattr(experiment, "ollama_check", lambda models: None)
    assert run(tmp_path, [str(path), "--sync", str(dest), "--run-code", "r1"]) in (0, 1)
    assert seen_at_dest == [[], ["llama3.1-t1-canonical-none-one-shot"]]
    assert (dest / "exp" / "r1" / "jobs" / "llama3.1-t1-blue-none-one-shot" / "metrics.json").exists()
    assert (dest / "exp" / "r1" / "experiment.yaml").exists()


def test_a_failed_sync_is_retried_and_reported(tmp_path):
    path = write_defn(tmp_path, "a")
    attempts = []

    class Flaky:
        def sync(self, exp_dir):
            attempts.append(exp_dir.name)
            raise OSError("bucket unreachable")

    sync = podrunner.Syncer(Flaky())
    (tmp_path / "out" / "a").mkdir(parents=True)
    assert sync(tmp_path / "out" / "a") is False
    assert sync.failed == {"a": "OSError: bucket unreachable"}
    # main: a final sync that fails makes the exit status 1
    code = run(tmp_path, [str(path), "--sync-command", "false {src} {run}"], run_def=StubRun())
    assert code == 1


# ---------------------------------------------------------------- lifetime

def test_lifetime_interrupts_the_running_definition_and_skips_the_rest(tmp_path):
    a, b = write_defn(tmp_path, "a"), write_defn(tmp_path, "b")
    interrupted = threading.Event()
    stub = StubRun(jobs=1, block=interrupted)
    exits = []
    t0 = time.monotonic()
    code = run(tmp_path, [str(a), str(b), "--sync", str(tmp_path / "d"), "--run-code", "r1",
                          "--max-lifetime", "0.3",
                          "--on-exit", "stop-the-pod"],
               run_def=stub, interrupt=interrupted.set, hard_exit=exits.append,
               run_shell=lambda argv, **kw: exits.append(argv))
    assert code == podrunner.EXIT_LIFETIME
    assert time.monotonic() - t0 < 4
    assert stub.order == ["a"]
    assert (tmp_path / "d" / "a" / "r1" / "jobs" / "job0" / "metrics.json").exists()
    assert exits == [["sh", "-c", "stop-the-pod"]]   # on-exit ran once; no hard exit


def test_lifetime_gives_up_on_jobs_that_ignore_the_interrupt(tmp_path):
    path = write_defn(tmp_path, "a")
    gave_up = threading.Event()
    exits = []

    def stuck(path, out, after_job):
        (out / "a").mkdir(parents=True, exist_ok=True)
        (out / "a" / "partial.txt").write_text("x")
        gave_up.wait(5)
        return podrunner.EXIT_SIGNAL

    def hard_exit(code):
        exits.append(code)
        gave_up.set()

    code = run(tmp_path, [str(path), "--sync", str(tmp_path / "d"), "--run-code", "r1",
                          "--max-lifetime", "0.2", "--grace", "0.2"],
               run_def=stuck, interrupt=lambda: None, hard_exit=hard_exit)
    assert exits == [podrunner.EXIT_LIFETIME]
    assert (tmp_path / "d" / "a" / "r1" / "partial.txt").exists()   # synced before giving up
    assert code == podrunner.EXIT_LIFETIME


def test_example_pod_definition_is_runnable_by_the_pod():
    from tbd.paths import ROOT
    items = podrunner.plan([ROOT / "experiments.d" / "t1-facts-qwen3.6-pod.yaml"])
    assert items[0].models == ["qwen3.6:27b"]


def test_worker_image_pins_the_dev_containers_tool_versions():
    """The two Dockerfiles are separate; jobs graded in either must use the same tools."""
    import re
    from tbd.paths import ROOT

    def pins(path):
        return dict(re.findall(r"^ARG (DASM_\w+|RUSTUP_\w+|RUST_VERSION)=(\S+)$",
                               path.read_text(), re.M))

    worker = pins(ROOT / "docker" / "worker.Dockerfile")
    dev = pins(ROOT / ".devcontainer" / "Dockerfile")
    assert {"DASM_VERSION", "DASM_SHA256", "RUST_VERSION"} <= set(worker)
    assert worker == {k: dev[k] for k in worker}


def test_parse_duration():
    assert podrunner.parse_duration("90") == 90
    assert podrunner.parse_duration("45m") == 2700
    assert podrunner.parse_duration("6h") == 21600
    with pytest.raises(ValueError):
        podrunner.parse_duration("6 hours")


# ---------------------------------------------------------------- sync targets

def test_local_dir_sink_copies_new_and_changed_files_and_deletes_nothing(tmp_path):
    src = tmp_path / "out" / "exp"
    (src / "jobs" / "j").mkdir(parents=True)
    (src / "jobs" / "j" / "a.txt").write_text("one")
    sink = podrunner.LocalDirSink(tmp_path / "dest", "r1")
    sink.sync(src)
    dst = tmp_path / "dest" / "exp" / "r1" / "jobs" / "j" / "a.txt"
    assert dst.read_text() == "one"

    (src / "jobs" / "j" / "a.txt").write_text("one, two")
    os.utime(src / "jobs" / "j" / "a.txt", (time.time() + 5, time.time() + 5))
    (tmp_path / "dest" / "exp" / "r1" / "kept.txt").write_text("only at the destination")
    sink.sync(src)
    assert dst.read_text() == "one, two"
    assert (tmp_path / "dest" / "exp" / "r1" / "kept.txt").exists()
    assert not list((tmp_path / "dest").rglob("*podrunner-tmp"))


def test_local_dir_sink_works_where_chmod_and_utime_are_refused(tmp_path, monkeypatch):
    # RunPod's network volumes (geesefs) refuse chmod and utime with EPERM.
    def refuse(*a, **k):
        raise PermissionError(1, "Operation not permitted")
    real_utime = os.utime
    monkeypatch.setattr(os, "chmod", refuse)
    monkeypatch.setattr(os, "utime", refuse)
    src = tmp_path / "out" / "exp"
    src.mkdir(parents=True)
    (src / "a.txt").write_text("one")
    sink = podrunner.LocalDirSink(tmp_path / "dest", "r1")
    sink.sync(src)
    dst = tmp_path / "dest" / "exp" / "r1" / "a.txt"
    assert dst.read_text() == "one"

    copies = []
    real_copyfile = shutil.copyfile
    monkeypatch.setattr(shutil, "copyfile", lambda s, d: copies.append(s) or real_copyfile(s, d))
    sink.sync(src)
    assert copies == []   # unchanged since the copy: not copied again

    (src / "a.txt").write_text("two")   # the same size, so only its mtime shows the change
    real_utime(src / "a.txt", (time.time() + 5, time.time() + 5))
    sink.sync(src)
    assert dst.read_text() == "two"


def test_local_dir_sink_skips_temporary_files(tmp_path):
    # case0 writes metrics.json.tmp and renames it; a sync in between must not copy it.
    src = tmp_path / "out" / "exp"
    (src / "jobs" / "j").mkdir(parents=True)
    (src / "jobs" / "j" / "metrics.json").write_text("{}")
    (src / "jobs" / "j" / "metrics.json.tmp").write_text("{half")
    (src / "jobs" / "j" / ".x.podrunner-tmp").write_text("half")
    podrunner.LocalDirSink(tmp_path / "dest", "r1").sync(src)
    dst = tmp_path / "dest" / "exp" / "r1" / "jobs" / "j"
    assert sorted(p.name for p in dst.iterdir()) == ["metrics.json"]


@pytest.mark.parametrize("vanishes_in", ["stat", "copyfile"])
def test_local_dir_sink_skips_a_file_removed_during_the_sync(tmp_path, monkeypatch, vanishes_in):
    src = tmp_path / "out" / "exp"
    src.mkdir(parents=True)
    (src / "a.txt").write_text("one")
    (src / "gone.txt").write_text("going")
    gone = src / "gone.txt"
    if vanishes_in == "stat":
        real_stat = Path.stat
        def stat(self, *a, **k):
            if self == gone:
                self.unlink(missing_ok=True)
            return real_stat(self, *a, **k)
        monkeypatch.setattr(Path, "stat", stat)
    else:
        real_copyfile = shutil.copyfile
        def copyfile(s, d):
            if Path(s) == gone:
                gone.unlink()
            return real_copyfile(s, d)
        monkeypatch.setattr(shutil, "copyfile", copyfile)
    sink = podrunner.LocalDirSink(tmp_path / "dest", "r1")
    sink.sync(src)
    dest = tmp_path / "dest" / "exp" / "r1"
    assert sorted(p.name for p in dest.iterdir()) == ["a.txt"]

    monkeypatch.undo()
    gone.write_text("back")   # it comes back: the next sync copies it
    sink.sync(src)
    assert (dest / "gone.txt").read_text() == "back"


def test_local_dir_sink_still_raises_when_the_destination_is_missing(tmp_path, monkeypatch):
    # Only a source that vanished is skipped; other missing-file errors still fail the sync.
    src = tmp_path / "out" / "exp"
    src.mkdir(parents=True)
    (src / "a.txt").write_text("one")
    def copyfile(s, d):
        raise FileNotFoundError(2, "No such file or directory", str(d))
    monkeypatch.setattr(shutil, "copyfile", copyfile)
    with pytest.raises(FileNotFoundError):
        podrunner.LocalDirSink(tmp_path / "dest", "r1").sync(src)


def test_command_sink_fills_in_src_name_and_run_without_a_shell(tmp_path):
    src = tmp_path / "out" / "my exp"
    src.mkdir(parents=True)
    (src / "f.txt").write_text("x")
    dest = tmp_path / "dest"
    (dest / "my exp").mkdir(parents=True)
    sink = podrunner.CommandSink(f"cp -R {{src}} '{dest}/{{name}}/{{run}}'", "r1")
    sink.sync(src)
    assert (dest / "my exp" / "r1" / "f.txt").read_text() == "x"


@pytest.mark.parametrize("args, message", [
    (("s3://bucket/x", None, False), "--sync-command"),
    (("/d", "cp {src} x", False), "pick one"),
    ((None, None, False), "pick one"),
])
def test_make_sink_rejects(args, message):
    with pytest.raises(ValueError, match=message):
        podrunner.make_sink(*args, "r1")


@pytest.mark.parametrize("template, missing", [
    ("aws s3 sync . s3://b/{run}", "src"),
    ("aws s3 sync {src} s3://b/{name}", "run"),
])
def test_command_sink_needs_src_and_run(template, missing):
    with pytest.raises(ValueError, match=missing):
        podrunner.CommandSink(template, "r1")


# ---------------------------------------------------------------- run codes

def test_run_code_is_utc_minute_then_six_hex_digits():
    from datetime import timedelta
    at = datetime(2026, 11, 20, 14, 30, 59, tzinfo=timezone(timedelta(hours=-5)))
    code = podrunner.new_run_code(at)
    assert code.startswith("20261120T1930Z-")
    assert len(code) == len("20261120T1930Z-a3f9c1")
    int(code.rsplit("-", 1)[1], 16)
    assert podrunner.new_run_code(at) != code   # random part: two launches in a minute differ
    assert podrunner.RUN_CODE.fullmatch(podrunner.new_run_code())


@pytest.mark.parametrize("bad", ["a/b", "..", ".hidden", "-x", "a b"])
def test_a_given_run_code_must_be_one_folder_name(tmp_path, bad, capsys):
    path = write_defn(tmp_path, "a")
    with pytest.raises(SystemExit):
        run(tmp_path, [str(path), "--no-sync", f"--run-code={bad}"], run_def=StubRun())
    assert "run code" in capsys.readouterr().err


def test_two_launches_sync_to_separate_run_folders(tmp_path, monkeypatch):
    """The same definition launched twice, each time on a fresh machine (an empty
    out folder), to the same target: each launch keeps its own folder, and the
    first launch's files are left as they were."""
    path = write_defn(tmp_path, "exp")
    dest = tmp_path / "durable"
    for n in (1, 2):
        monkeypatch.delenv("TBD_RUN_CODE", raising=False)   # each launch is a new process
        out = tmp_path / f"machine{n}"
        assert podrunner.main([str(path), "--sync", str(dest), "--out", str(out)],
                              run_def=StubRun(), gpu=lambda: None) == 0
    first, second = sorted(p for p in (dest / "exp").iterdir() if p.is_dir())
    assert first.name != second.name
    assert {p.name for p in (dest / "exp").iterdir() if not p.is_dir()} == {
        f"{d.name}{ext}" for d in (first, second) for ext in (".tar.gz", ".manifest.json")}
    for d in (first, second):
        assert podrunner.RUN_CODE.fullmatch(d.name)
        assert (d / "jobs" / "job1" / "metrics.json").exists()


def test_run_code_from_the_environment_reaches_case0(tmp_path, monkeypatch):
    monkeypatch.setenv("TBD_RUN_CODE", "trial-1")
    path = write_defn(tmp_path, "a")
    seen = []
    run(tmp_path, [str(path), "--sync", str(tmp_path / "d")],
        run_def=lambda *a: seen.append(os.environ.get("TBD_RUN_CODE")) or 0)
    assert seen == ["trial-1"]


# ---------------------------------------------------------------- the machine

def test_gpu_name_from_nvidia_smi_or_none():
    def smi(out, code=0):
        return lambda *a, **k: subprocess.CompletedProcess(a, code, stdout=out, stderr="")

    assert podrunner.gpu_name(smi("NVIDIA RTX A6000\n")) == "NVIDIA RTX A6000"
    assert podrunner.gpu_name(smi("NVIDIA L4\nNVIDIA L4\n")) == "NVIDIA L4, NVIDIA L4"
    assert podrunner.gpu_name(smi("", 9)) is None

    def missing(*a, **k):
        raise FileNotFoundError("nvidia-smi")

    assert podrunner.gpu_name(missing) is None


def test_runner_records_gpu_and_pod_id_for_case0(tmp_path, monkeypatch):
    path = write_defn(tmp_path, "a")
    monkeypatch.setenv("RUNPOD_POD_ID", "abc123")
    seen = []
    run(tmp_path, [str(path), "--no-sync"],
        run_def=lambda *a: seen.append(compute()) or 0, gpu=lambda: "NVIDIA RTX A6000")
    assert seen == [{"gpu": "NVIDIA RTX A6000", "host_id": "abc123"}]


def test_no_gpu_is_recorded_as_null(tmp_path):
    path = write_defn(tmp_path, "a")
    seen = []
    run(tmp_path, [str(path), "--no-sync"], run_def=lambda *a: seen.append(compute()) or 0,
        gpu=lambda: None)
    assert seen[0]["gpu"] is None and seen[0]["host_id"]


def test_case0_writes_compute_into_config(tmp_path, monkeypatch):
    monkeypatch.setattr(case0, "RACER_CHECK", Path(__file__))
    monkeypatch.setattr(case0, "model_digest", lambda m: "sha256:x")
    monkeypatch.setattr(case0, "model_template", lambda m: "")
    monkeypatch.setattr(case0, "toolchain", lambda: {})
    monkeypatch.setattr(case0, "run_cell", lambda *a: 0)
    monkeypatch.setenv("TBD_GPU", "NVIDIA L40S")
    monkeypatch.setenv("TBD_HOST_ID", "pod-1")
    monkeypatch.setenv("TBD_RUN_CODE", "20261120T1930Z-a3f9c1")
    assert case0.main(["--model", "llama3.1", "--samples", "1", "--experiment", "e",
                       "--out", str(tmp_path)]) == 0
    cfg = json.loads(next(tmp_path.glob("e/jobs/*/config.json")).read_text())
    assert cfg["compute"] == {"gpu": "NVIDIA L40S", "host_id": "pod-1"}
    assert cfg["run_code"] == "20261120T1930Z-a3f9c1"
    assert json.loads((tmp_path / "e" / "manifest.json").read_text())["run_code"] == cfg["run_code"]
    assert cfg["num_thread"] is None


def test_case0_takes_num_thread_from_the_flag_else_the_environment(monkeypatch):
    monkeypatch.setenv("TBD_NUM_THREAD", "6")
    args = case0.build_parser().parse_args(["--model", "llama3.1"])
    assert case0.num_thread(args) == 6
    args = case0.build_parser().parse_args(["--model", "llama3.1", "--num-thread", "2"])
    assert case0.num_thread(args) == 2
    args = case0.build_parser().parse_args(["--provider", "anthropic", "--model", "claude-opus-5-5"])
    assert case0.num_thread(args) is None
    args = case0.build_parser().parse_args(["--model", "llama3.1"])
    for bad in ("abc", "-3", "0"):
        monkeypatch.setenv("TBD_NUM_THREAD", bad)
        assert case0.num_thread(args) is None


def test_git_sha_falls_back_to_the_image_build_arg(monkeypatch, tmp_path):
    monkeypatch.setattr(case0, "ROOT", tmp_path)   # not a git checkout
    monkeypatch.setenv("TBD_GIT_SHA", "deadbeef")
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path.parent))
    assert case0.git_sha() == "deadbeef"


def test_lifetime_with_the_real_signal_skips_the_rest(tmp_path):
    """The default interrupt is SIGTERM to the runner itself; between jobs the
    runner's own handler takes it, so the process survives and stops the queue."""
    a, b = write_defn(tmp_path, "a"), write_defn(tmp_path, "b")
    order = []

    def slow(path, out, after_job):
        order.append(path.stem)
        time.sleep(0.6)
        return 0

    code = run(tmp_path, [str(a), str(b), "--no-sync", "--max-lifetime", "0.2"], run_def=slow)
    assert code == podrunner.EXIT_LIFETIME
    assert order == ["a"]


# ---------------------------------------------------------------- CPU threads

@pytest.mark.parametrize("text, cpus, want", [
    ("680000 100000\n", 256, 6),      # the RunPod pod: 6.8 CPUs of 256
    ("50000 100000\n", 256, 1),       # half a CPU still gets one thread
    ("1600000 100000\n", 8, 8),       # a quota above the CPUs seen
    ("max 100000\n", 256, None),      # no quota
    ("garbage\n", 256, None),
    ("100000 0\n", 256, None),
])
def test_cpu_quota_from_cgroup(tmp_path, text, cpus, want):
    f = tmp_path / "cpu.max"
    f.write_text(text)
    assert podrunner.cpu_quota(f, cpus) == want


def test_cpu_quota_without_the_file_is_none(tmp_path):
    assert podrunner.cpu_quota(tmp_path / "missing") is None


class StubServer:
    def start(self):
        pass

    def stop(self):
        pass


def test_serving_ollama_sets_num_thread_from_the_quota(tmp_path, monkeypatch):
    monkeypatch.delenv("TBD_NUM_THREAD", raising=False)
    path = write_defn(tmp_path, "a")
    seen = []
    run(tmp_path, [str(path), "--no-sync", "--serve-ollama"],
        run_def=lambda *a, **k: seen.append(os.environ.get("TBD_NUM_THREAD")) or 0,
        server_factory=StubServer, cpu_threads=lambda: 6)
    assert seen == ["6"]


def test_a_given_num_thread_wins_and_no_quota_leaves_it_unset(tmp_path, monkeypatch):
    path = write_defn(tmp_path, "a")
    seen = []

    def go():
        run(tmp_path, [str(path), "--no-sync", "--serve-ollama"],
            run_def=lambda *a, **k: seen.append(os.environ.get("TBD_NUM_THREAD")) or 0,
            server_factory=StubServer, cpu_threads=lambda: None)

    monkeypatch.setenv("TBD_NUM_THREAD", "2")
    go()
    monkeypatch.delenv("TBD_NUM_THREAD")
    go()
    assert seen == ["2", None]


# ---------------------------------------------------------------- the archive at exit

def read_archive(path):
    import tarfile
    with tarfile.open(path, "r:gz") as tar:
        return {m.name: tar.extractfile(m).read() for m in tar.getmembers() if m.isfile()}


def test_exit_writes_one_archive_and_manifest_per_experiment_beside_its_run(tmp_path):
    import hashlib
    a, b = write_defn(tmp_path, "a"), write_defn(tmp_path, "b")
    dest = tmp_path / "results"
    assert run(tmp_path, [str(a), str(b), "--sync", str(dest), "--run-code", "r1"],
               run_def=StubRun(jobs=3)) == 0
    for name in ("a", "b"):
        archive, manifest_path = podrunner.archive_paths(dest, name, "r1")
        assert archive == dest / name / "r1.tar.gz"
        manifest = json.loads(manifest_path.read_text())
        assert manifest == {"experiment": name, "run_code": "r1", "archive": "r1.tar.gz",
                            "root": f"{name}/r1", "files": 3, "bytes": archive.stat().st_size,
                            "sha256": hashlib.sha256(archive.read_bytes()).hexdigest()}
        # Paths match the sync target's layout; the archive isn't inside its own run folder.
        assert sorted(read_archive(archive)) == [f"{name}/r1/jobs/job{n}/metrics.json"
                                                 for n in range(3)]
        assert not list((dest / name / "r1").rglob("*.tar.gz"))
        assert not list(dest.rglob("*.podrunner-tmp"))


def test_archive_skips_temporary_files(tmp_path):
    exp = tmp_path / "out" / "a"
    (exp / "jobs").mkdir(parents=True)
    (exp / "jobs" / "metrics.json").write_text("{}")
    (exp / "jobs" / "metrics.json.tmp").write_text("{half")
    m = podrunner.write_archive(exp, tmp_path / "results", "r1")
    assert m["files"] == 1
    assert read_archive(tmp_path / "results" / "a" / "r1.tar.gz") == {"a/r1/jobs/metrics.json": b"{}"}


def test_archive_holds_files_the_final_sync_missed(tmp_path, monkeypatch):
    """It packs the local folder, not the synced copy, so a failed sync doesn't shorten it."""
    path = write_defn(tmp_path, "a")
    dest = tmp_path / "results"

    def refuse(self, exp_dir):
        raise OSError("geesefs refused the write")

    monkeypatch.setattr(podrunner.LocalDirSink, "sync", refuse)
    code = run(tmp_path, [str(path), "--sync", str(dest), "--run-code", "r1"],
               run_def=StubRun(jobs=2))
    assert code == 1   # the sync failed
    assert len(read_archive(dest / "a" / "r1.tar.gz")) == 2


def test_a_failed_archive_keeps_the_synced_folder_and_still_runs_on_exit(tmp_path, monkeypatch,
                                                                         capsys):
    a, b = write_defn(tmp_path, "a"), write_defn(tmp_path, "b")
    dest = tmp_path / "results"
    real = podrunner.write_archive

    def flaky(exp_dir, dest, run):
        if exp_dir.name == "a":
            raise OSError("No space left on device")
        return real(exp_dir, dest, run)

    monkeypatch.setattr(podrunner, "write_archive", flaky)
    calls = []
    code = run(tmp_path, [str(a), str(b), "--sync", str(dest), "--run-code", "r1",
                          "--on-exit", "serve-results"],
               run_def=StubRun(), run_shell=lambda argv, **kw: calls.append(argv))
    assert code == 0   # the run itself finished, and the folder holds every file
    assert calls == [["sh", "-c", "serve-results"]]
    assert (dest / "a" / "r1" / "jobs" / "job1" / "metrics.json").exists()
    assert not (dest / "a" / "r1.manifest.json").exists()
    assert (dest / "b" / "r1.manifest.json").exists()   # the next experiment is still archived
    out = capsys.readouterr().out
    assert "archive of a failed: OSError: No space left on device" in out


def test_a_failure_while_packing_leaves_no_partial_archive(tmp_path, monkeypatch):
    exp = tmp_path / "out" / "a"
    exp.mkdir(parents=True)
    (exp / "x.json").write_text("{}")

    def broken(self, *a, **k):
        raise OSError("disk went away")

    monkeypatch.setattr(podrunner.tarfile.TarFile, "addfile", broken)
    with pytest.raises(OSError):
        podrunner.write_archive(exp, tmp_path / "results", "r1")
    assert list((tmp_path / "results" / "a").iterdir()) == []


def test_no_archive_without_a_sync_directory(tmp_path):
    path = write_defn(tmp_path, "a")
    assert run(tmp_path, [str(path), "--no-sync"], run_def=StubRun()) == 0
    assert not list(tmp_path.rglob("*.tar.gz"))
