"""The debugging queue (tbd.demo.debug): a game with no ROM becomes one request
with the files the agent reads; failures that were not the model's are left
out; a backend's answer is checked against the interface and its fix is
assembled and checked by the server itself; one request's failure stays its
own; the queue is served to the page."""

import json
import threading
import urllib.error
import urllib.request

import pytest

from tbd.demo import debug
from tbd.demo import runs as demo_runs
from tbd.demo import server as demo_server
from tbd.eval import tasks
from tbd.paths import RACER_CHECK

needs_racer = pytest.mark.skipif(not RACER_CHECK.exists(), reason="racer-check not built")

IDEA = "Make a game where a newt dodges herons crossing a pond."
POOL = {"agents": {"a": {"url": "http://127.0.0.1:1"}},
        "models": [{"name": "Broken", "maker": "Test", "agent": "a",
                    "entry": {"provider": "openai-compat", "model": "broken",
                              "base_url": "http://127.0.0.1:1/v1"}}],
        "defaults": {"samples": 2, "retries": 0, "facts": "none", "time_limit_s": 120}}
FACT = {"text": "STA WSYNC waits for the start of the next line; count one line for each.",
        "problem": "visual", "citations": ["racer-check on out/fixed.asm"]}


def make_run(tmp_path, categories=("assemble_error", "assemble_error")):
    """A run folder as the collector leaves it: one idea, one model, a sample
    for each category, each with one attempt that made no ROM."""
    out = tmp_path / "experiments"
    demo_runs.create_run({"ideas": [IDEA], "models": ["Broken"]}, POOL, out, "run1")
    run_dir = out / "run1"
    for cell, category in zip(demo_runs.run_state(run_dir)["cells"], categories):
        job = run_dir / "live" / "a" / cell["job"]
        attempt = job / "sample-00" / "attempt-1"
        attempt.mkdir(parents=True)
        (job / "config.json").write_text(json.dumps({"facts": "none", "fact_ids": []}))
        (attempt / "attempt.json").write_text(json.dumps(
            {"grade": {"ok": False, "category": category, "detail": "prog.asm (3): error"}}))
        (attempt / "request.json").write_text(json.dumps(
            {"messages": [{"role": "user", "content": "THE PROMPT"}]}))
        (attempt / "response.md").write_text("NAME: Newt\n```asm\n not_an_opcode\n```\n")
        if category == "assemble_error":
            (attempt / "prog.asm").write_text(" not_an_opcode\n")
            (attempt / "assemble.json").write_text(json.dumps({"ok": False, "errors": ["x"]}))
    run = json.loads((run_dir / "run.json").read_text())
    run["state"] = "done"   # so a server started on it doesn't go back to collecting
    (run_dir / "run.json").write_text(json.dumps(run))
    return out, run_dir


def post(run_dir):
    return debug.post_no_rom(run_dir, demo_runs.run_state(run_dir))


def test_a_game_with_no_rom_becomes_one_request_with_its_files(tmp_path):
    out, run_dir = make_run(tmp_path)
    assert post(run_dir) == ["norom-i0-m0-s0", "norom-i0-m0-s1"]
    assert post(run_dir) == []   # posted once
    d = run_dir / "debug" / "norom-i0-m0-s0"
    request = json.loads((d / "request.json").read_text())
    assert (request["kind"], request["run"], request["grade"]["category"]) == \
        ("no_rom", "run1", "assemble_error")
    assert request["game"] | {"folder": None} == {
        "idea": 0, "idea_text": IDEA, "model": "Broken", "model_id": "broken", "sample": 0,
        "job": demo_runs.run_state(run_dir)["cells"][0]["job"], "folder": None, "attempt": 1,
        "task": "design3", "variant": "idea0-s0"}
    assert request["inputs"] == ["assemble.json", "check.toml", "conversation.json",
                                 "program.asm", "prompt.txt", "response.md"]
    assert (d / "inputs/prompt.txt").read_text() == "THE PROMPT"
    assert 'rom = "build/prog.bin"' in (d / "inputs/check.toml").read_text()
    assert (d / "instructions.md").read_text() == debug.INSTRUCTIONS.read_text()
    assert json.loads((d / "status.json").read_text())["state"] == "queued"
    assert [r["id"] for r in debug.list_requests(out)] == ["norom-i0-m0-s1", "norom-i0-m0-s0"]


def test_failures_that_are_not_the_models_are_left_out(tmp_path):
    _, run_dir = make_run(tmp_path, ("server_error", "truncated"))
    # A provider error has nothing to debug; a reply cut off is posted, marked.
    assert post(run_dir) == ["norom-i0-m0-s1"]
    request = json.loads((run_dir / "debug/norom-i0-m0-s1/request.json").read_text())
    assert request["truncated"] is True


def write_answer(out_dir, rec, fixed=None):
    out_dir.mkdir(exist_ok=True)
    (out_dir / "recommendation.json").write_text(json.dumps(rec))
    if fixed is not None:
        (out_dir / "fixed.asm").write_text(fixed)


GOOD = [
    {"diagnosis": "d", "facts": [FACT], "fixed_program": "fixed.asm", "prompt": None, "unfixable": None},
    {"diagnosis": "d", "facts": [], "fixed_program": None,
     "prompt": {"changes": ["Ask for three herons."], "text": "Make a game ..."}, "unfixable": None},
    {"diagnosis": "d", "facts": [FACT], "fixed_program": "fixed.asm",
     "prompt": {"changes": [], "text": "Make a game ..."}, "unfixable": None},
    {"diagnosis": "d", "facts": [], "fixed_program": None, "prompt": None, "unfixable": "cut off"},
]
BAD = [
    {"facts": [], "unfixable": "no diagnosis"},
    {"diagnosis": "d", "facts": [], "prompt": None, "unfixable": None},            # says nothing
    {"diagnosis": "d", "facts": [FACT], "fixed_program": None},                     # a fact with no fix
    {"diagnosis": "d", "facts": [{**FACT, "problem": "design"}], "fixed_program": "fixed.asm"},
    {"diagnosis": "d", "facts": [FACT], "fixed_program": "fixed.asm", "unfixable": "both"},
    {"diagnosis": "d", "prompt": {"changes": []}},                                  # no prompt text
]


@pytest.mark.parametrize("rec", GOOD)
def test_a_recommendation_that_follows_the_interface_is_accepted(tmp_path, rec):
    write_answer(tmp_path, rec, "; fixed" if rec["facts"] else None)
    assert debug.check_recommendation(tmp_path)["diagnosis"] == "d"


@pytest.mark.parametrize("rec", BAD)
def test_a_recommendation_that_does_not_is_refused(tmp_path, rec):
    write_answer(tmp_path, rec, "; fixed" if rec.get("fixed_program") else None)
    with pytest.raises(debug.RequestError):
        debug.check_recommendation(tmp_path)


@needs_racer
def test_the_queue_runs_the_backend_and_checks_its_fix_itself(tmp_path):
    out, run_dir = make_run(tmp_path)
    post(run_dir)
    reference = tasks.load("design3").reference.read_text()
    backend = debug.FakeBackend(recommendation=GOOD[0], fixed_program=reference)
    queue = debug.Queue(out, backend)
    first = queue.next_request()
    assert first.name == "norom-i0-m0-s0"   # oldest first
    status = queue.run_one(first)
    assert (status["state"], status["verified"], status["backend"]) == ("done", True, "fake")
    assert len((first / "verify/build/prog.bin").read_bytes()) == 4096
    # A fix that doesn't pass is reported as such, whatever the backend says.
    backend.fixed_program = " not_an_opcode\n"
    status = queue.run_one(queue.next_request())
    assert (status["state"], status["verified"]) == ("done", False)
    listed = {r["id"]: r for r in debug.list_requests(out)}
    assert (listed["norom-i0-m0-s0"]["verified"], listed["norom-i0-m0-s1"]["verified"]) == (True, False)
    assert listed["norom-i0-m0-s0"]["facts"] == 1 and queue.next_request() is None


def test_a_fixed_program_without_facts_is_not_checked(tmp_path):
    out, run_dir = make_run(tmp_path)
    post(run_dir)
    queue = debug.Queue(out, debug.FakeBackend(recommendation=GOOD[1], fixed_program="; stray"))
    status = queue.run_one(queue.next_request())
    assert (status["state"], status["verified"]) == ("done", None)
    assert not (run_dir / "debug/norom-i0-m0-s0/verify").exists()


def test_a_backend_failure_or_a_bad_answer_fails_only_that_request(tmp_path):
    out, run_dir = make_run(tmp_path)
    post(run_dir)

    class Crashes:
        name = "crashes"

        def run(self, request_dir, out_dir, time_limit_s):
            raise RuntimeError("the agent fell over")

    queue = debug.Queue(out, Crashes())
    status = queue.run_one(queue.next_request())
    assert status["state"] == "failed" and "fell over" in status["error"]
    queue.backend = debug.FakeBackend(recommendation=BAD[1])
    status = queue.run_one(queue.next_request())
    assert status["state"] == "failed" and "no facts, no prompt" in status["error"]
    assert queue.next_request() is None


def test_the_queue_works_on_its_own_thread_and_a_restart_does_not_rerun(tmp_path):
    out, run_dir = make_run(tmp_path)
    post(run_dir)
    d = run_dir / "debug" / "norom-i0-m0-s0"
    debug.write_json(d / "status.json", {"state": "running"})   # the server stopped mid-request
    backend = debug.FakeBackend()
    queue = debug.Queue(out, backend, poll_s=0.05)
    assert json.loads((d / "status.json").read_text())["state"] == "failed"
    queue.start()
    try:
        for _ in range(100):
            if backend.calls:
                break
            threading.Event().wait(0.05)
        assert backend.calls == ["norom-i0-m0-s1"]
    finally:
        queue.stop()


def test_the_debugger_config_names_a_backend(tmp_path):
    conf = tmp_path / "debugger.yaml"
    conf.write_text("backend: fake\ntime_limit_s: 60\n")
    backend, limit = debug.load_backend(conf)
    assert (backend.name, limit) == ("fake", 60.0)
    conf.write_text("backend: nope\n")
    with pytest.raises(debug.RequestError):
        debug.load_backend(conf)


def test_the_queue_is_served(tmp_path):
    out, run_dir = make_run(tmp_path)
    post(run_dir)
    runs = demo_runs.Runs(out, POOL)
    http = demo_server.serve(runs, port=0)
    threading.Thread(target=http.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{http.server_address[1]}"

    def get(path):
        with urllib.request.urlopen(base + path, timeout=10) as r:
            return json.loads(r.read())

    try:
        listed = get("/api/debug")
        assert listed["debugger"] is None
        assert [r["state"] for r in listed["requests"]] == ["queued", "queued"]
        one = get("/api/debug/run1/norom-i0-m0-s0")
        assert one["request"]["id"] == "norom-i0-m0-s0" and one["recommendation"] is None
        for bad in ("/api/debug/run1/nope", "/api/debug/run1/..", "/api/debug/nope/x"):
            with pytest.raises(urllib.error.HTTPError) as e:
                get(bad)
            assert e.value.code == 404
    finally:
        http.shutdown()


# ---------------------------------------------------------------- playthroughs

PLAY = {"duration_ms": 5000,
        "events": [{"t": 1000, "input": "left", "down": True},
                   {"t": 1500, "input": "left", "down": False},
                   {"t": 200, "input": "reset", "down": True}],
        "phrases": [{"t": 2500, "text": "the frog walks through the car"}]}


def with_rom(run_dir, sample=0):
    """Give one game of make_run's a ROM, as a game that runs but fails the check."""
    cell = demo_runs.run_state(run_dir)["cells"][sample]
    attempt = run_dir / cell["folder"] / "attempt-1"
    (attempt / "build").mkdir()
    (attempt / "build/prog.bin").write_bytes(b"\0" * 4096)
    (attempt / "attempt.json").write_text(json.dumps(
        {"grade": {"ok": False, "category": "timing", "detail": "frame_length: 263 lines"}}))
    return cell


def test_a_playthrough_becomes_a_request_with_its_inputs_and_words(tmp_path):
    out, run_dir = make_run(tmp_path)
    with_rom(run_dir)
    rid = debug.post_playthrough(run_dir, demo_runs.run_state(run_dir), 0, 0, 0, PLAY)
    assert rid.startswith("play-i0-m0-s0-")
    d = run_dir / "debug" / rid
    request = json.loads((d / "request.json").read_text())
    assert (request["kind"], request["grade"]["category"]) == ("playthrough", "timing")
    assert {"inputs.json", "transcript.json", "game.rom", "program.asm"} <= set(request["inputs"])
    inputs = json.loads((d / "inputs/inputs.json").read_text())
    assert [(e["t"], e["frame"], e["input"]) for e in inputs["events"]] == \
        [(200, 12, "reset"), (1000, 60, "left"), (1500, 90, "left")]
    assert inputs["frames_are_approximate"] is True
    said = json.loads((d / "inputs/transcript.json").read_text())["phrases"]
    assert said == [{"t": 2500, "frame": 150, "text": "the frog walks through the car"}]
    assert debug.list_requests(out)[0]["kind"] == "playthrough"


@pytest.mark.parametrize("bad", [
    {**PLAY, "events": [{"t": 1, "input": "jump", "down": True}]},
    {**PLAY, "events": [{"t": 9000, "input": "up", "down": True}]},     # after the end
    {**PLAY, "phrases": [{"t": 1, "text": " "}]},
    {**PLAY, "events": [], "phrases": []},
    {**PLAY, "duration_ms": -1},
    {**PLAY, "events": [{"t": 1, "input": "up", "down": True}] * 15_001},
    {**PLAY, "phrases": [{"t": 1, "text": "x" * 301}]},
])
def test_a_playthrough_is_checked(bad):
    with pytest.raises(debug.RequestError):
        debug.check_playthrough(bad)


def test_only_a_game_with_a_rom_can_be_played_back(tmp_path):
    out, run_dir = make_run(tmp_path)
    with pytest.raises(debug.RequestError, match="no ROM"):
        debug.post_playthrough(run_dir, demo_runs.run_state(run_dir), 0, 0, 0, PLAY)
    with pytest.raises(debug.RequestError, match="no such game"):
        debug.post_playthrough(run_dir, demo_runs.run_state(run_dir), 2, 0, 0, PLAY)


def test_a_playthrough_is_posted_through_the_server(tmp_path):
    out, run_dir = make_run(tmp_path)
    with_rom(run_dir)
    http = demo_server.serve(demo_runs.Runs(out, POOL), port=0)
    threading.Thread(target=http.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{http.server_address[1]}"

    def post_play(game, body):
        req = urllib.request.Request(f"{base}/api/runs/run1/playthrough?game={game}",
                                     data=json.dumps(body).encode(), method="POST")
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, json.loads(r.read())

    try:
        status, got = post_play("0-0-0", PLAY)
        assert status == 201 and (run_dir / "debug" / got["id"] / "inputs/inputs.json").exists()
        for game, body in (("0-0-1", PLAY), ("x", PLAY), ("0-0-0", {"events": "no"})):
            with pytest.raises(urllib.error.HTTPError) as e:
                post_play(game, body)
            assert e.value.code == 400
        req = urllib.request.Request(f"{base}/api/runs/run1/playthrough?game=0-0-0",
                                     data=b"not json", method="POST")
        with pytest.raises(urllib.error.HTTPError) as e:
            urllib.request.urlopen(req, timeout=10)
        assert e.value.code == 400 and json.loads(e.value.read())["error"] == "the body must be JSON"
        req = urllib.request.Request(f"{base}/api/runs/nope/playthrough?game=0-0-0",
                                     data=json.dumps(PLAY).encode(), method="POST")
        with pytest.raises(urllib.error.HTTPError) as e:
            urllib.request.urlopen(req, timeout=10)
        assert e.value.code == 404
    finally:
        http.shutdown()
