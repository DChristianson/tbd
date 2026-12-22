"""The demo's run server (tbd.demo): a config becomes variants and one
definition for each agent; a run goes through a real pod agent and the real
pod runner, with a stand-in for the model's API; its state is built from disk
and is the same after a restart with no agent; one agent's failure stays its
own; one run at a time."""

import json
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
import yaml

from tbd.demo import runs as demo_runs
from tbd.demo import server as demo_server
from tbd.eval import podagent, tasks
from tbd.paths import RACER_CHECK

needs_racer = pytest.mark.skipif(not RACER_CHECK.exists(), reason="racer-check not built")

IDEAS = ["Make a game where a newt dodges herons crossing a pond.",
         "Make a game where a kite dodges trees crossing a park."]
ROWS = "\n".join(["00111100", "01111110", "11011011", "11111111"] * 2)


def reply(name, program):
    return f"NAME: {name}\nMANUAL:\nDodge everything.\nCHARACTER:\n{ROWS}\n```asm\n{program}\n```\n"


@pytest.fixture
def model_api():
    """A stand-in /v1 chat API. The model named "good" replies with a game that
    passes; "broken" with one that doesn't assemble; "slow" takes `delay` first;
    "learns" is broken until its messages hold one of the `lessons`."""
    state = {"delay": 0.0, "bodies": [], "lessons": []}
    good = tasks.load("design3").reference.read_text()

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            body = json.dumps({"data": [{"id": m} for m in ("good", "broken", "slow", "learns")]
                               }).encode()
            self.send_response(200)
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            state["bodies"].append(body)
            if body["model"] == "slow":
                time.sleep(state["delay"])
            broken = body["model"] == "broken" or (body["model"] == "learns" and not any(
                lesson in json.dumps(body["messages"]) for lesson in state["lessons"]))
            text = reply("Newt Run", good if not broken else " not_an_opcode\n")
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            for ev in ({"choices": [{"delta": {"content": text}, "finish_reason": None}]},
                       {"choices": [{"delta": {}, "finish_reason": "stop"}]}):
                self.wfile.write(b"data: " + json.dumps(ev).encode() + b"\n\n")
            self.wfile.write(b"data: [DONE]\n\n")

        def log_message(self, *args):
            pass

    srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    state["url"] = f"http://127.0.0.1:{srv.server_port}/v1"
    yield state
    srv.shutdown()


@pytest.fixture
def agents(tmp_path):
    """Starts real pod agents; yields a function that makes one and returns its URL."""
    started = []

    def start(name):
        agent = podagent.Agent(tmp_path / f"agent-{name}")
        server = podagent.serve(agent, "secret", "127.0.0.1", 0)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        started.append((server, agent))
        return f"http://127.0.0.1:{server.server_address[1]}"

    yield start
    for server, agent in started:
        if agent.busy():
            agent._kill(agent.proc)
        server.shutdown()


def make_pool(api, agent_urls, models=("good", "broken")):
    names = list(agent_urls)
    return {"agents": {n: {"url": u, "token_env": "TEST_AGENT_TOKEN"}
                       for n, u in agent_urls.items()},
            "models": [{"name": m.title(), "maker": "Test", "agent": names[i % len(names)],
                        "entry": {"provider": "openai-compat", "model": m, "base_url": api["url"]}}
                       for i, m in enumerate(models)],
            "defaults": {"samples": 1, "retries": 0, "facts": "none", "time_limit_s": 120}}


def wait_done(run_dir, timeout=120):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        state = demo_runs.run_state(run_dir)
        if state["state"] == "done":
            return state
        time.sleep(0.2)
    raise AssertionError(f"run not done: {state['counts']} {state['agents']}")


def test_config_is_checked(model_api):
    pool = make_pool(model_api, {"a": "http://127.0.0.1:1"})
    ok = {"ideas": IDEAS, "models": ["Good"]}
    assert demo_runs.check_config(ok, pool)["samples"] == 1
    for bad in ({"ideas": [], "models": ["Good"]}, {"ideas": IDEAS, "models": ["Nope"]},
                {"ideas": IDEAS, "models": ["Good", "Good"]}, {**ok, "samples": 9},
                {**ok, "time_limit_s": 1}, {**ok, "facts": "all"}, {**ok, "ideas": ["x"] * 4}):
        with pytest.raises(demo_runs.ConfigError):
            demo_runs.check_config(bad, pool)


def test_the_pool_sets_each_run_s_spending_cap_and_a_viewer_can_t(model_api):
    pool = make_pool(model_api, {"a": "http://127.0.0.1:1"})
    pool["defaults"]["budget_usd"] = 10
    config = demo_runs.check_config({"ideas": IDEAS, "models": ["Good"], "budget_usd": 1000},
                                    pool)
    assert config["budget_usd"] == 10
    assert demo_runs.definition("r", config, [{"model": "good"}])["budget_usd"] == 10
    assert demo_runs.load_pool(demo_runs.ROOT / "demo" / "pool.yaml")["defaults"]["budget_usd"]


def test_a_run_becomes_variants_and_one_definition_for_each_agent(tmp_path, model_api):
    pool = make_pool(model_api, {"a": "http://127.0.0.1:1", "b": "http://127.0.0.1:2"})
    run = demo_runs.create_run({"ideas": IDEAS, "models": ["Good", "Broken"], "samples": 2,
                                "retries": 1}, pool, tmp_path, "run1")
    run_dir = tmp_path / "run1"
    prompt = (run_dir / "tasks/design3/idea1-s0/prompt.txt").read_text()
    assert prompt.startswith(IDEAS[1] + "\n") and "NAME:" in prompt and "FOE:" in prompt
    assert prompt == (run_dir / "tasks/design3/idea1-s1/prompt.txt").read_text()
    a = yaml.safe_load((run_dir / "a.yaml").read_text())
    assert [m["model"] for m in a["models"]] == ["good"]
    assert yaml.safe_load((run_dir / "b.yaml").read_text())["models"][0]["model"] == "broken"
    # One job for each idea and sample, all at once, each sample number with its own seed.
    assert [(t["variants"], t["seed"]) for t in a["tasks"]] == [
        (["idea0-s0"], 42), (["idea0-s1"], 43), (["idea1-s0"], 42), (["idea1-s1"], 43)]
    assert (a["samples"], a["parallel"], a["modes"], a["retries"]) == (1, 4, ["tool-feedback"], 1)
    assert "token" not in json.dumps(run).replace("token_env", "")
    state = demo_runs.run_state(run_dir)
    assert state["total"] == 8 and state["counts"] == {"pending": 8}
    with pytest.raises(FileExistsError):
        demo_runs.create_run({"ideas": IDEAS, "models": ["Good"]}, pool, tmp_path, "run1")


def test_a_one_by_one_run_is_one_game(tmp_path, model_api):
    pool = make_pool(model_api, {"a": "http://127.0.0.1:1"})
    demo_runs.create_run({"ideas": IDEAS[:1], "models": ["Broken"], "samples": 1}, pool, tmp_path, "one")
    state = demo_runs.run_state(tmp_path / "one")
    assert (state["total"], state["ideas"], [m["name"] for m in state["models"]]) == \
        (1, IDEAS[:1], ["Broken"])


@needs_racer
def test_a_run_end_to_end_and_reloaded_from_disk(tmp_path, model_api, agents, monkeypatch):
    monkeypatch.setenv("TEST_AGENT_TOKEN", "secret")
    pool = make_pool(model_api, {"a": agents("a"), "gone": "http://127.0.0.1:9"},
                     models=("good", "slow", "broken"))
    pool["models"][1]["agent"] = "gone"      # "slow" is on an agent that isn't there
    pool["models"][2]["agent"] = "a"
    out = tmp_path / "experiments"
    runs = demo_runs.Runs(out, pool, poll_s=0.2)
    http = demo_server.serve(runs, port=0)
    threading.Thread(target=http.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{http.server_address[1]}"

    def call(path, body=None):
        req = urllib.request.Request(base + path, data=None if body is None
                                     else json.dumps(body).encode())
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.read()

    assert [m["name"] for m in json.loads(call("/api/pool"))["models"]] == ["Good", "Slow", "Broken"]
    started = json.loads(call("/api/runs", {"ideas": IDEAS[:1], "models": ["Good", "Slow", "Broken"]}))
    with pytest.raises(urllib.error.HTTPError) as refused:      # one run at a time
        call("/api/runs", {"ideas": IDEAS[:1], "models": ["Good"]})
    assert refused.value.code == 409
    run_dir = out / started["id"]
    state = wait_done(run_dir)
    good, slow, broken = state["cells"]
    assert (good["state"], good["name"], good["manual"]) == ("passed", "Newt Run", "Dodge everything.")
    assert (broken["state"], broken["name"]) == ("no_rom", "Newt Run")
    assert broken["reason"].startswith("assemble_error") and broken["rom"] is None
    assert slow["state"] == "no_rom" and "did not take the run" in slow["reason"]
    assert state["agents"]["a"]["state"] == "ended" and state["agents"]["gone"]["state"] == "failed"
    assert state["counts"] == {"passed": 1, "no_rom": 2}
    # The broken game is queued for the debugger; the one whose agent was
    # never reached is not, because there is nothing of the model's to debug.
    queue = json.loads(call("/api/debug"))["requests"]
    assert [(r["id"], r["state"], r["grade"]["category"]) for r in queue] == \
        [("norom-i0-m2-s0", "queued", "assemble_error")]
    # The game's files are served, and the sample's folder downloads whole.
    assert call(f"/files/{state['id']}/{good['screenshot']}").startswith(b"\x89PNG")
    assert len(call(f"/files/{state['id']}/{good['rom']}")) == 4096
    assert call(f"/files/{state['id']}/{good['character_png']}").startswith(b"\x89PNG")
    assert call(f"/api/runs/{state['id']}/sample?path={good['folder']}")[:2] == b"\x1f\x8b"
    with pytest.raises(urllib.error.HTTPError):
        call(f"/files/{state['id']}/../../etc/passwd")
    # The kept copy is the agent's checked archive, in the usual layout.
    assert good["folder"].startswith("agents/a/jobs/")
    assert (run_dir / "agents/a/manifest.json").exists()
    # A new server, with no agent to ask, shows the same run from disk.
    http.shutdown()
    again = demo_runs.Runs(out, make_pool(model_api, {"a": "http://127.0.0.1:9"}), poll_s=0.2)
    assert not again.busy()
    assert demo_runs.run_state(run_dir) == state
    assert [r["id"] for r in demo_runs.list_runs(out)] == [state["id"]]


@needs_racer
def test_the_time_limit_ends_a_run_and_keeps_what_finished(tmp_path, model_api, agents, monkeypatch):
    monkeypatch.setenv("TEST_AGENT_TOKEN", "secret")
    monkeypatch.setattr(podagent, "GRACE", "3s")
    model_api["delay"] = 300
    pool = make_pool(model_api, {"a": agents("a")}, models=("good", "slow"))
    pool["models"][1]["agent"] = "a"
    runs = demo_runs.Runs(tmp_path / "experiments", pool, poll_s=0.2)
    started = runs.start({"ideas": IDEAS[:1], "models": ["Good", "Slow"], "time_limit_s": 30})
    state = wait_done(tmp_path / "experiments" / started["id"])
    good, slow = state["cells"]
    assert good["state"] == "passed"
    assert slow["state"] == "no_rom" and slow["reason"]
    assert state["agents"]["a"]["state"] == "ended"


def test_the_pages_are_served_from_the_package(tmp_path, model_api):
    """The demo must work with no network: the page and everything it loads
    come from this server, and nothing in them names another host."""
    runs = demo_runs.Runs(tmp_path, make_pool(model_api, {"a": "http://127.0.0.1:9"}))
    http = demo_server.serve(runs, port=0)
    threading.Thread(target=http.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{http.server_address[1]}"
    try:
        page = urllib.request.urlopen(base + "/", timeout=10).read().decode()
        assert "/static/app.js" in page and "/static/style.css" in page
        for name in ("app.js", "style.css"):
            text = urllib.request.urlopen(f"{base}/static/{name}", timeout=10).read().decode()
            assert text and "http://" not in text and "https://" not in text
        assert "https://" not in page and "http://" not in page
        with pytest.raises(urllib.error.HTTPError):
            urllib.request.urlopen(base + "/static/../server.py", timeout=10)
    finally:
        http.shutdown()


def test_the_emulator_is_served_and_matches_its_notice(tmp_path, model_api):
    """vendor/6502.ts/NOTICE.md records each bundle's git blob id."""
    import hashlib
    notice = (demo_server.EMULATOR / "NOTICE.md").read_text()
    runs = demo_runs.Runs(tmp_path, make_pool(model_api, {"a": "http://127.0.0.1:9"}))
    http = demo_server.serve(runs, port=0)
    threading.Thread(target=http.serve_forever, daemon=True).start()
    try:
        for name in ("stellerator-embedded.js", "stellerator.js"):
            data = urllib.request.urlopen(
                f"http://127.0.0.1:{http.server_address[1]}/emulator/{name}", timeout=10).read()
            blob = hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()
            assert f"{blob}  {name}" in notice
    finally:
        http.shutdown()
