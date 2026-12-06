"""The pod agent (tbd.eval.podagent): bundles, starting and refusing runs,
progress, cancelling, the time limit, sample archives and the token. The pod
runner is replaced by a small script, except in the one test that runs the
real one from a bundle with --dry-run."""

import hashlib
import io
import json
import sys
import tarfile
import threading
import time

import pytest

from tbd.eval import podagent
from tbd.eval.podagent import Agent, AgentClient, AgentError

DEFN = "experiment: demo\nmodels: [{model: llama3.1}]\nfacts: [none]\n" \
       "tasks: [{id: tier1, variants: [canonical]}]\nmodes: [one-shot]\nsamples: 2\n"

# Stands in for the pod runner. argv: out dir, sync dir, run id, seconds to
# take. It writes a two-sample job the way case0 does, a sample at a time,
# then an "archive" and manifest where the pod runner puts them.
FAKE = r"""
import hashlib, json, signal, sys, time
from pathlib import Path
out, sync, run, secs = Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3], float(sys.argv[4])
exp = out / "demo"; job = exp / "jobs" / "m-tier1-canonical-none-one-shot"; job.mkdir(parents=True)
(exp / "jobs.json").write_text(json.dumps([{"job_id": job.name, "model": "m", "task": "tier1",
    "variant": "canonical", "settings": {"samples": 2}}]))
(job / "config.json").write_text(json.dumps({"model": "m", "task": "tier1", "variant": "canonical"}))
def metrics(status, done):
    (job / "metrics.json").write_text(json.dumps(
        {"status": status, "samples_planned": 2, "samples_done": done}))
def stop(*a):
    metrics("interrupted", done); archive(); sys.exit(130)
def archive():
    d = sync / "demo"; d.mkdir(parents=True, exist_ok=True)
    (d / f"{run}.tar.gz").write_bytes(b"archive")
    (d / f"{run}.manifest.json").write_text(json.dumps(
        {"sha256": hashlib.sha256(b"archive").hexdigest(), "files": 1}))
done = 0
signal.signal(signal.SIGTERM, stop)
metrics("running", 0)
for i in range(2):
    time.sleep(secs / 2)
    a = job / f"sample-{i:02d}" / "attempt-1"; a.mkdir(parents=True)
    (a / "prog.asm").write_text(f"; sample {i}\n")
    with open(job / "attempts.jsonl", "a") as f:
        f.write(json.dumps({"sample": i, "attempt_no": 1,
                            "grade": {"ok": i == 0, "category": "pass" if i == 0 else "timing"}}) + "\n")
    done = i + 1
    metrics("running", done)
metrics("completed", 2); archive()
"""


def fake_runner(secs):
    def runner(run, run_dir):
        return [sys.executable, "-c", FAKE, str(run_dir / "out"), str(run_dir / "sync"),
                run["id"], str(secs)]
    return runner


@pytest.fixture
def served(tmp_path):
    """Starts an agent on a free port; yields a function that makes (agent, client)."""
    servers = []

    def start(runner, token="secret", client_token="secret"):
        agent = Agent(tmp_path / "work", runner)
        server = podagent.serve(agent, token, "127.0.0.1", 0)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        servers.append((server, agent))
        return agent, AgentClient(f"http://127.0.0.1:{server.server_address[1]}", client_token)

    yield start
    for server, agent in servers:
        if agent.busy():
            agent._kill(agent.proc)
        server.shutdown()


def small_bundle(tmp_path):
    root = tmp_path / "checkout"
    for d in podagent.BUNDLE_DIRS:
        (root / d).mkdir(parents=True)
        (root / d / "file.txt").write_text(d)
    (root / "src/tbd/__pycache__").mkdir()
    (root / "src/tbd/__pycache__/x.pyc").write_text("skip me")
    return root


def wait_for(fn, timeout=20):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        value = fn()
        if value:
            return value
        time.sleep(0.05)
    raise AssertionError("timed out")


def test_bundle_is_the_same_bytes_each_time_and_takes_extra_tasks(tmp_path):
    root = small_bundle(tmp_path)
    extra = tmp_path / "extra"
    (extra / "design3" / "newt").mkdir(parents=True)
    (extra / "design3" / "newt" / "prompt.txt").write_text("a newt\n")
    a = podagent.make_bundle(root, extra)
    time.sleep(1.1)   # a gzip header holds a time in seconds
    assert podagent.make_bundle(root, extra) == a
    with tarfile.open(fileobj=io.BytesIO(a)) as tar:
        names = tar.getnames()
    assert "tasks/design3/newt/prompt.txt" in names and "src/tbd/file.txt" in names
    assert not any("__pycache__" in n for n in names)
    assert podagent.unpack_bundle(a, tmp_path / "unpacked") == 5


def test_unpack_refuses_paths_outside_the_bundle(tmp_path):
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        info = tarfile.TarInfo("../evil.txt")
        info.size = 1
        tar.addfile(info, io.BytesIO(b"x"))
    with pytest.raises(ValueError):
        podagent.unpack_bundle(buf.getvalue(), tmp_path / "u")


def test_a_run_reports_progress_and_serves_samples_and_the_archive(tmp_path, served):
    agent, client = served(fake_runner(1.0))
    assert client.status() == {"agent": "tbd-podagent", "host": client.status()["host"],
                               "busy": False, "run": None}
    sha = client.put_bundle(podagent.make_bundle(small_bundle(tmp_path)))
    started = client.start("r1", sha, DEFN, 60, git_sha="abc")
    assert started["state"] == "running"
    # A second run is refused while this one runs.
    with pytest.raises(AgentError, match="one run at a time"):
        client.start("r2", sha, DEFN, 60)
    # The first sample finishes while the second runs.
    status = wait_for(lambda: (s := client.run("r1"))["jobs"]
                      and s["jobs"][0]["samples"][0]["state"] == "finished" and s)
    job = status["jobs"][0]
    assert (job["model"], job["variant"], job["status"]) == ("m", "canonical", "running")
    assert job["samples"][0] == {"sample": 0, "state": "finished", "attempts": 1,
                                 "passed": True, "category": "pass"}
    assert job["samples"][1]["state"] == "running" and not status["archive"]
    with tarfile.open(fileobj=io.BytesIO(client.sample("r1", job["job"], 0))) as tar:
        assert sorted(tar.getnames()) == ["config.json", "sample-00/attempt-1/prog.asm"]
    with pytest.raises(AgentError, match="404"):
        client.sample("r1", job["job"], 1)
    with pytest.raises(AgentError, match="still running"):
        client.archive("r1")
    # Then the run ends, and its archive is served and checked.
    status = wait_for(lambda: (s := client.run("r1"))["state"] == "ended" and s)
    assert status["exit_code"] == 0 and status["archive"]
    assert [s["state"] for s in status["jobs"][0]["samples"]] == ["finished", "finished"]
    data, manifest = client.archive("r1")
    assert data == b"archive" and manifest["files"] == 1
    # The agent takes the next run, but never the same id again.
    with pytest.raises(AgentError, match="never overwritten"):
        client.start("r1", sha, DEFN, 60)
    assert client.start("r2", sha, DEFN, 60)["state"] == "running"


def test_cancel_stops_the_run(tmp_path, served):
    agent, client = served(fake_runner(60))
    sha = client.put_bundle(podagent.make_bundle(small_bundle(tmp_path)))
    client.start("r1", sha, DEFN, 600)
    wait_for(lambda: client.run("r1")["jobs"])
    client.cancel("r1")
    status = wait_for(lambda: (s := client.run("r1"))["state"] == "cancelled" and s)
    assert status["exit_code"] == 130
    assert status["jobs"][0]["status"] == "interrupted"
    assert [s["state"] for s in status["jobs"][0]["samples"]] == ["stopped", "stopped"]
    assert not client.status()["busy"]


def test_a_run_that_outlives_its_limit_is_killed(tmp_path, served, monkeypatch):
    monkeypatch.setattr(podagent, "KILL_MARGIN_S", 0.5)
    # A runner that ignores everything: the real one stops itself at the limit.
    agent, client = served(lambda run, d: [sys.executable, "-c", "import time; time.sleep(600)"])
    sha = client.put_bundle(podagent.make_bundle(small_bundle(tmp_path)))
    client.start("r1", sha, DEFN, 0.5)
    status = wait_for(lambda: (s := client.run("r1"))["state"] == "ended" and s)
    assert status["exit_code"] < 0


def test_requests_need_the_token_and_a_known_bundle(tmp_path, served):
    agent, client = served(fake_runner(1), client_token="wrong")
    with pytest.raises(AgentError, match="401"):
        client.status()
    client.token = "secret"
    with pytest.raises(AgentError, match="is not here"):
        client.start("r1", "0" * 64, DEFN, 60)
    with pytest.raises(AgentError, match="sha256"):
        client._call("PUT", "/bundles/" + "0" * 64, b"not that")
    sha = client.put_bundle(podagent.make_bundle(small_bundle(tmp_path)))
    for bad in ({"id": "../x", "bundle": sha, "definition": DEFN, "time_limit_s": 5},
                {"id": "r1", "bundle": sha, "definition": "not: a definition", "time_limit_s": 5},
                {"id": "r1", "bundle": sha, "definition": DEFN, "time_limit_s": 0}):
        with pytest.raises(AgentError, match="400"):
            client._call("POST", "/runs", json.dumps(bad).encode())
    with pytest.raises(AgentError, match="404"):
        client.run("nope")


def test_a_relative_work_folder_is_made_absolute(tmp_path, monkeypatch):
    """The pod runner starts in the bundle's folder, so the paths it is given
    must not depend on where the agent was started."""
    monkeypatch.chdir(tmp_path)
    agent = Agent("work")
    assert agent.workdir == tmp_path / "work" and agent.run_dir("r1").is_absolute()


def test_the_real_pod_runner_runs_from_the_bundle(tmp_path, served):
    """The run uses the bundle's code and tasks, not the checkout's: a variant
    that exists only in the bundle is found, and the bundle's commit is passed on."""
    extra = tmp_path / "extra" / "tier1" / "only-in-the-bundle"
    extra.mkdir(parents=True)
    (extra / "prompt.txt").write_text("Draw something.\n")
    bundle = podagent.make_bundle(extra_tasks=tmp_path / "extra")
    defn = DEFN.replace("variants: [canonical]", "variants: [only-in-the-bundle]")

    def runner(run, run_dir):
        return podagent.runner_argv(run, run_dir) + ["--dry-run"]

    agent, client = served(runner)
    client.start("r1", client.put_bundle(bundle), defn, 60, git_sha="abc123")
    status = wait_for(lambda: (s := client.run("r1"))["state"] == "ended" and s, timeout=60)
    text = client.log("r1")
    assert status["exit_code"] == 0, text
    assert "llama3.1-tier1-only-in-the-bundle-none-one-shot" in text
    assert "run code: r1" in text and "maximum lifetime: 60s" in text
    sha = hashlib.sha256(bundle).hexdigest()
    assert (agent.bundle_dir(sha) / "tasks/tier1/only-in-the-bundle/prompt.txt").exists()
