"""Relaunching a debugging recommendation (tbd.demo.relaunch): only what the
server verified can be launched; a relaunch is a run of its own for the same
model, idea and seed, with the recommended facts in a store of its own and
never in facts/; it is labelled, linked to its request both ways, and kept
out of the demo-* runs; one run at a time. End to end, through a real pod
agent and a stand-in model API, the model that failed passes once taught."""

import io
import json
import tarfile
import threading
import urllib.error
import urllib.request

import pytest
import yaml

from tbd.demo import debug, relaunch
from tbd.demo import runs as demo_runs
from tbd.demo import server as demo_server
from tbd.eval import facts, podagent, tasks
from tbd.paths import FACTS, RACER_CHECK
from tests.test_demo import IDEAS, agents, make_pool, model_api, wait_done  # noqa: F401 (fixtures)
from tests.test_demo_debug import FACT, IDEA, POOL, make_run, post

needs_racer = pytest.mark.skipif(not RACER_CHECK.exists(), reason="racer-check not built")

PROMPT = {"changes": ["Ask for three herons."], "text": "Make a game with three herons. NAME: ..."}
REC = {"diagnosis": "The frame is a line long.", "facts": [FACT], "fixed_program": "fixed.asm",
       "prompt": PROMPT, "unfixable": None}


def answer(request_dir, rec=REC, passed=True):
    """A done request, as the queue leaves it, without running a check."""
    (request_dir / "out").mkdir(exist_ok=True)
    (request_dir / "out/recommendation.json").write_text(json.dumps(rec))
    if rec.get("facts"):
        (request_dir / "out/fixed.asm").write_text("; fixed\n")
        (request_dir / "verify").mkdir(exist_ok=True)
        (request_dir / "verify/verification.json").write_text(json.dumps({"passed": passed}))
    status = json.loads((request_dir / "status.json").read_text())
    debug.write_json(request_dir / "status.json",
                     {**status, "state": "done", "backend": "fake", "model": "none"})


def request(tmp_path):
    out, run_dir = make_run(tmp_path)
    post(run_dir)
    return out, run_dir, run_dir / "debug" / "norom-i0-m0-s1"


def test_only_verified_facts_and_a_revised_prompt_are_offered(tmp_path):
    out, run_dir, d = request(tmp_path)
    assert relaunch.options(d) == {"facts": False, "prompt": False}   # queued
    answer(d, passed=False)
    assert relaunch.options(d) == {"facts": False, "prompt": True}
    with pytest.raises(demo_runs.ConfigError, match="passed"):
        relaunch.launch(d, POOL, out, True, False)
    answer(d, {**REC, "prompt": None}, passed=True)
    assert relaunch.options(d) == {"facts": True, "prompt": False}
    with pytest.raises(demo_runs.ConfigError, match="prompt"):
        relaunch.launch(d, POOL, out, False, True)
    with pytest.raises(demo_runs.ConfigError, match="choose"):
        relaunch.launch(d, POOL, out, False, False)
    # The model must still be in the pool, as the same model.
    other = {**POOL, "models": [{**POOL["models"][0], "entry": {**POOL["models"][0]["entry"],
                                                                 "model": "renamed"}}]}
    with pytest.raises(demo_runs.ConfigError, match="the model that failed"):
        relaunch.launch(d, other, out, True, False)
    assert not (d / relaunch.LOG).exists()


def test_a_relaunch_is_a_run_of_its_own_with_its_own_facts(tmp_path):
    out, run_dir, d = request(tmp_path)
    answer(d)
    store = sorted(p.read_bytes() for p in FACTS.glob("*.toml"))
    run = relaunch.launch(d, POOL, out, True, False)
    new = out / run["id"]
    assert run["id"].startswith("relaunch-") and not list(out.glob("demo-*"))
    # The same model, idea and seed as the game it repeats (sample 1: seed 43).
    assert (run["config"]["ideas"], [m["model"] for m in run["models"]]) == ([IDEA], ["broken"])
    defn = yaml.safe_load((new / "a.yaml").read_text())
    assert (defn["facts"], defn["tasks"][0]["seed"]) == (["agent"], 43)
    # The prompt the model was first sent, and the facts in the run's own store.
    assert (new / "tasks/design3/idea0-s0/prompt.txt").read_text() == "THE PROMPT"
    [fact] = facts.load(new / "facts")
    assert (fact.fact_id, fact.text, fact.source_type, fact.found_in, fact.cites) == (
        "F9001", FACT["text"], "agent_discovered", "run1/norom-i0-m0-s1", tuple(FACT["citations"]))
    assert sorted(p.read_bytes() for p in FACTS.glob("*.toml")) == store   # facts/ untouched
    # Labelled, and linked both ways.
    label = demo_runs.run_state(new)["relaunch"]
    assert (label["run"], label["request"], label["uses"]) == ("run1", "norom-i0-m0-s1", ["facts"])
    assert [r["relaunch"]["request"] for r in demo_runs.list_runs(out) if r["relaunch"]] == \
        ["norom-i0-m0-s1"]
    [listed] = [r for r in debug.list_requests(out) if r["id"] == "norom-i0-m0-s1"]
    assert listed["relaunches"] == [{"run": run["id"], "uses": ["facts"], "run_state": "active",
                                     "state": "pending", "name": None}]


def test_a_prompt_relaunch_sends_the_revised_prompt_and_no_facts(tmp_path):
    out, run_dir, d = request(tmp_path)
    answer(d)
    run = relaunch.launch(d, POOL, out, False, True)
    new = out / run["id"]
    assert (new / "tasks/design3/idea0-s0/prompt.txt").read_text() == PROMPT["text"]
    assert not (new / "facts").exists() and run["config"]["facts"] == "none"
    assert run["relaunch"]["prompt_changes"] == PROMPT["changes"]


def test_the_bundle_carries_a_relaunchs_facts_in_place_of_the_store(tmp_path):
    own = tmp_path / "facts"
    own.mkdir()
    (own / "agent.toml").write_text("# only this\n")
    with tarfile.open(fileobj=io.BytesIO(podagent.make_bundle(facts=own)), mode="r:gz") as tar:
        names = [n for n in tar.getnames() if n.startswith("facts/")]
    assert names == ["facts/agent.toml"]


@needs_racer
def test_a_relaunch_end_to_end(tmp_path, model_api, agents, monkeypatch):
    """The model that failed is relaunched with the recommended facts, then
    with the revised prompt; it passes each time, its original game is
    unchanged, and the request shows both outcomes."""
    monkeypatch.setenv("TEST_AGENT_TOKEN", "secret")
    pool = make_pool(model_api, {"a": agents("a")}, models=("learns",))
    out = tmp_path / "experiments"
    runs = demo_runs.Runs(out, pool, poll_s=0.2)
    http = demo_server.serve(runs, port=0)
    threading.Thread(target=http.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{http.server_address[1]}"

    def call(path, body=None):
        req = urllib.request.Request(base + path, data=None if body is None
                                     else json.dumps(body).encode())
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.loads(r.read())

    try:
        first = runs.start({"ideas": IDEAS[:1], "models": ["Learns"]})
        state = wait_done(out / first["id"])
        assert state["cells"][0]["state"] == "no_rom"
        [req] = call("/api/debug")["requests"]
        assert req["launch"] == {"facts": False, "prompt": False}
        # The debugger answers with a fact, a fix that passes and a revised prompt.
        rec = {**REC, "prompt": {"changes": ["Mention herons."], "text": "HERONS PLEASE"}}
        queue = debug.Queue(out, debug.FakeBackend(
            recommendation=rec, fixed_program=tasks.load("design3").reference.read_text()))
        assert queue.run_one(queue.next_request())["verified"] is True
        model_api["lessons"] = ["[F9001]", "HERONS PLEASE"]
        n = len(model_api["bodies"])

        path = f"/api/debug/{first['id']}/{req['id']}/relaunch"
        with pytest.raises(urllib.error.HTTPError) as bad:
            call(path, {"facts": "yes"})
        assert bad.value.code == 400
        launched = call(path, {"facts": True})
        with pytest.raises(urllib.error.HTTPError) as busy:      # one run at a time
            call(path, {"prompt": True})
        assert busy.value.code == 409
        done = wait_done(out / launched["id"])
        assert done["cells"][0]["state"] == "passed"
        assert done["relaunch"]["uses"] == ["facts"]
        sent = model_api["bodies"][n]["messages"][0]["content"]
        original = model_api["bodies"][0]["messages"][0]["content"]
        assert sent == f"Reference notes:\n[F9001] {FACT['text']}\n\n{original}"
        config = json.loads(next((out / launched["id"]).rglob("config.json")).read_text())
        assert (config["facts"], config["fact_ids"]) == ("agent", ["F9001"])

        second = call(path, {"prompt": True})
        assert wait_done(out / second["id"])["cells"][0]["state"] == "passed"
        assert model_api["bodies"][-1]["messages"][0]["content"] == "HERONS PLEASE"

        # The request shows both, and the original game is as it was.
        [req] = [r for r in call("/api/debug")["requests"] if r["run"] == first["id"]]
        assert [(r["run"], r["uses"], r["state"]) for r in req["relaunches"]] == [
            (launched["id"], ["facts"], "passed"), (second["id"], ["prompt"], "passed")]
        assert demo_runs.run_state(out / first["id"]) == state
        listed = {r["id"]: r["relaunch"] for r in call("/api/runs")["runs"]}
        assert listed[first["id"]] is None and listed[second["id"]]["request"] == req["id"]
    finally:
        http.shutdown()
