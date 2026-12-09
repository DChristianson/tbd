"""The design report (tbd.demo.report) on a finished game's character and foe:
the subjects come from the builder's words or from a namer model; each
picture is described, judged and embedded; the authorship classifier guesses
who drew the character; the reporter writes design-report.json on its own
thread, and a failure is recorded without stopping anything. No request
leaves this machine: the models are fakes, or a stand-in /v1 chat API."""

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from tbd.demo import debug
from tbd.demo import report
from tbd.demo import runs as demo_runs
from tbd.demo import server as demo_server
from tbd.eval import authorship, games
from tbd.eval.describe import ModelSpec
from tbd.eval.grading import PROG_ROM
from tbd.paths import ROOT

IDEA = "Make a game where a newt dodges herons crossing a pond."
EDITED = "A pond game: the player is a tiny newt and the herons want lunch."
FREE = "Make a game about a lighthouse keeper and the fog."
INGREDIENTS = {"character": "a newt", "action": "dodges", "foe": "herons",
               "journey": "crossing", "location": "a pond"}
NEWT = ["00011000", "00111100", "01111110", "00011000", "00100100", "01000010"]
HERON = ["00000110", "00001100", "00011000", "11111000", "00101000", "00101000",
         "00101000", "01000100"]
POOL = {"agents": {"a": {"url": "http://127.0.0.1:1"}},
        "models": [{"name": "Haiku", "maker": "Test", "agent": "a",
                    "entry": {"provider": "openai-compat", "model": "anthropic/claude-haiku-5.5",
                              "base_url": "http://127.0.0.1:1/v1"}}],
        "defaults": {"samples": 2, "retries": 0, "facts": "none", "time_limit_s": 120}}


def game_reply(foe=True):
    text = "NAME: Newt\nMANUAL:\nDodge.\nCHARACTER:\n" + "\n".join(NEWT) + "\n"
    if foe:
        text += "FOE:\n" + "\n".join(HERON) + "\n"
    return text + "```asm\n not_an_opcode\n```\n"


class FakeClients:
    """The describer knows the newt and the heron by their image; the judge
    picks the option whose last word the description holds; the namer
    answers in two lines; embeddings count shared words."""

    def __init__(self, fail=()):
        self.calls, self.fail = [], set(fail)

    def chat(self, spec, messages, images, *, temperature, seed, max_tokens):
        text = messages[-1]["content"]
        kind = ("judge" if text.startswith("Here is a one-sentence description")
                else "namer" if text.startswith("Here is a one-sentence idea") else "describe")
        self.calls.append((kind, str(spec)))
        if kind in self.fail:
            raise RuntimeError(f"{kind} is down")
        if kind == "namer":
            return {"message": {"content": "<think>hm</think>CHARACTER: a newt\nFOE: the herons"
                                if "newt" in text else "CHARACTER: a lighthouse keeper\nFOE: none"}}
        if kind == "judge":
            options = [ln.split(". ", 1)[1] for ln in text.splitlines()
                       if ln[:1].isdigit() and ". " in ln]
            said = text.split("Description: ", 1)[1].split("\n", 1)[0]
            for i, o in enumerate(options, 1):
                if o.split()[-1] in said:
                    return {"message": {"content": str(i)}}
            return {"message": {"content": str(len(options))}}
        from tbd.eval import describe
        from tbd.eval.catalog import design_key
        heron = describe.sprite_image(describe.centred(design_key(HERON)))[0]
        return {"message": {"content": "Some herons in a row." if images[0] == heron
                            else "A small newt."}}

    def embed(self, model, texts):
        self.calls.append(("embed", model))
        vocab = ["newt", "herons", "keeper"]
        return [[1.0 if w in t else 0.0 for w in vocab] + [0.1] for t in texts]

    def check(self, specs, embed):
        return None


def settings(**kw):
    base = dict(describer=ModelSpec("openai-compat", "describer"),
                judge=ModelSpec("ollama", "judge"), embed="embedder",
                namer=ModelSpec("ollama", "namer"))
    return report.Settings(**{**base, **kw})


def make_run(tmp_path, ideas=(IDEA,), ingredients=(INGREDIENTS,), replies=None):
    """A run folder as the collector leaves it, one model and two samples of
    each idea: sample 1 drew a character and a foe and made no ROM, sample 2
    drew only a character and made a ROM that fails the check."""
    out = tmp_path / "experiments"
    config = {"ideas": list(ideas), "models": ["Haiku"]}
    if ingredients is not None:
        config["ingredients"] = list(ingredients)
    demo_runs.create_run(config, POOL, out, "run1")
    run_dir = out / "run1"
    for cell in demo_runs.run_state(run_dir)["cells"]:
        job = run_dir / "live" / "a" / cell["job"]
        attempt = job / "sample-00" / "attempt-1"
        attempt.mkdir(parents=True)
        (job / "config.json").write_text(json.dumps({"facts": "none", "fact_ids": []}))
        reply = (replies or {}).get((cell["idea"], cell["sample"]), game_reply(cell["sample"] == 0))
        games.save_game_files(reply, attempt, "")
        (attempt / "response.md").write_text(reply)
        (attempt / "attempt.json").write_text(json.dumps(
            {"grade": {"ok": False, "category": "assemble_error" if cell["sample"] == 0
                       else "timing", "detail": "x"}}))
        (attempt / "prog.asm").write_text(" not_an_opcode\n")
        if cell["sample"] == 1:
            (attempt / PROG_ROM).parent.mkdir(parents=True, exist_ok=True)
            (attempt / PROG_ROM).write_bytes(b"\0" * 4096)
    return out, run_dir


# ---------------------------------------------------------------- subjects

def test_the_builder_sends_its_ingredients_and_they_are_checked():
    ok = {"ideas": [IDEA, FREE], "models": ["Haiku"], "ingredients": [INGREDIENTS, None]}
    assert demo_runs.check_config(ok, POOL)["ingredients"] == [INGREDIENTS, None]
    assert "ingredients" not in demo_runs.check_config({**ok, "ingredients": None}, POOL)
    for bad in ([INGREDIENTS], [INGREDIENTS, {"hat": "x"}], [INGREDIENTS, {"foe": 3}],
                [INGREDIENTS, {"foe": "x" * 101}], "a newt"):
        with pytest.raises(demo_runs.ConfigError):
            demo_runs.check_config({**ok, "ingredients": bad}, POOL)


def test_a_word_is_the_builders_only_while_the_sentence_holds_it():
    assert report.builder_words(IDEA, INGREDIENTS) == {
        "character": {"word": "a newt", "found": "builder"},
        "foe": {"word": "herons", "found": "builder"}}
    # The edit kept "herons" but not "a newt".
    assert report.builder_words(EDITED, INGREDIENTS) == {
        "character": None, "foe": {"word": "herons", "found": "builder"}}
    assert report.builder_words(IDEA, None) == {"character": None, "foe": None}
    # A whole word only: "a newt" is not in "a newtonian".
    assert report.builder_words("Make a game where a newtonian apple falls.",
                                INGREDIENTS)["character"] is None


@pytest.mark.parametrize("answer, named", [
    ("CHARACTER: a newt\nFOE: herons", ("a newt", "herons")),
    ("**Character:** a newt.\n**Foe:** none", ("a newt", None)),
    ("CHARACTER: a newt FOE: herons", ("a newt", "herons")),
    ("I think it's a newt.", (None, None)),
])
def test_the_namers_answer_is_read(answer, named):
    got = report.parse_named(answer)
    assert (got["character"], got["foe"]) == named


def test_the_namer_is_asked_only_for_the_words_the_builder_did_not_give():
    clients = FakeClients()
    found = report.find_subjects([IDEA, EDITED, FREE], [INGREDIENTS, INGREDIENTS, None],
                                 settings(), clients)
    assert "namer" not in found[0]
    assert found[1]["character"] == {"word": "a newt", "found": "namer"}
    assert found[1]["foe"] == {"word": "herons", "found": "builder"}
    assert found[1]["namer"]["answer"] == "CHARACTER: a newt\nFOE: the herons"
    assert found[2]["character"] == {"word": "a lighthouse keeper", "found": "namer"}
    assert found[2]["foe"] is None   # the namer said there is none
    assert [c for c in clients.calls if c[0] == "namer"] == [("namer", "ollama:namer")] * 2


def test_a_namer_that_fails_or_is_missing_is_recorded():
    found = report.find_subjects([FREE], None, settings(), FakeClients(fail={"namer"}))
    assert found[0]["character"] is None and "namer is down" in found[0]["namer"]["error"]
    found = report.find_subjects([FREE], None, settings(namer=None), FakeClients())
    assert found[0]["namer"] == {"model": None, "error": "no namer model is configured"}


# ---------------------------------------------------------------- the report

def test_a_game_with_a_foe_and_one_without(tmp_path):
    _, run_dir = make_run(tmp_path)
    state = demo_runs.run_state(run_dir)
    clients = FakeClients()
    with_foe, without = (report.build_report(run_dir, state, c, settings(), clients)
                         for c in state["cells"])
    assert with_foe["game"] == {"idea": 0, "idea_text": IDEA, "model": "Haiku",
                                "model_id": "anthropic/claude-haiku-5.5", "sample": 0}
    assert with_foe["subjects"] == {"character": {"word": "a newt", "found": "builder"},
                                    "foe": {"word": "herons", "found": "builder"}}
    fid = with_foe["fidelity"]
    assert fid["options"] == ["a newt", "herons", "none of these"]
    assert (fid["describer"], fid["judge"], fid["embed"]) == \
        ("openai-compat:describer", "ollama:judge", "embedder")
    char, foe = fid["pictures"]["character"], fid["pictures"]["foe"]
    assert (char["subject"], char["rows"], char["matched"]) == ("a newt", NEWT, 1.0)
    assert char["descriptions"][0]["text"] == "A small newt."
    assert char["descriptions"][0]["pick"] == "a newt"
    assert (foe["subject"], foe["matched"], foe["rows"]) == ("herons", 1.0, HERON)
    assert foe["similarity"] > foe["descriptions"][0]["cosine"]["a newt"]
    assert list(without["fidelity"]["pictures"]) == ["character"]
    assert "error" not in with_foe and "authorship" not in with_foe
    # The builder gave both words, so the namer was never asked.
    assert not [c for c in clients.calls if c[0] == "namer"]
    assert json.loads((run_dir / report.SUBJECTS).read_text())["ideas"][0]["foe"]["word"] == "herons"


def test_repeats_each_describe_the_picture_again(tmp_path):
    _, run_dir = make_run(tmp_path)
    state = demo_runs.run_state(run_dir)
    clients = FakeClients()
    r = report.build_report(run_dir, state, state["cells"][1], settings(repeats=3), clients)
    pic = r["fidelity"]["pictures"]["character"]
    assert [d["repeat"] for d in pic["descriptions"]] == [1, 2, 3]
    assert [c[0] for c in clients.calls].count("describe") == 3


def test_a_model_failure_is_written_into_the_report(tmp_path):
    _, run_dir = make_run(tmp_path)
    state = demo_runs.run_state(run_dir)
    r = report.build_report(run_dir, state, state["cells"][0], settings(),
                            FakeClients(fail={"judge"}))
    assert set(r["fidelity"]["pictures"]) == {"character", "foe"}
    assert all("judge is down" in p["error"] for p in r["fidelity"]["pictures"].values())


def test_an_edited_idea_gets_its_subjects_from_the_namer(tmp_path):
    _, run_dir = make_run(tmp_path, ideas=(EDITED,), ingredients=(INGREDIENTS,))
    state = demo_runs.run_state(run_dir)
    r = report.build_report(run_dir, state, state["cells"][0], settings(), FakeClients())
    assert r["subjects"]["character"] == {"word": "a newt", "found": "namer"}
    assert r["subjects"]["foe"] == {"word": "herons", "found": "builder"}
    assert r["subjects"]["namer"]["model"] == "ollama:namer"


# ---------------------------------------------------------------- authorship

def classifier(labels=("claude-haiku-5-5", "gpt-6-2-sol"), sources=()):
    """A saved classifier that likes a set pixel in the top-left corner for
    the second label."""
    n = authorship.WIDTH * authorship.HEIGHT
    weights = [[0.0] * n, [3.0] + [0.0] * (n - 1)]
    return {"authorship_model_version": authorship.MODEL_VERSION, "features": "as_written",
            "width": authorship.WIDTH, "height": authorship.HEIGHT, "labels": list(labels),
            "weights": weights, "intercepts": [0.5, 0.0],
            "trained_on": {"sources": list(sources), "samples": 85},
            "cross_validation": {"accuracy": 0.62, "chance": 0.33}, "trained": "2026-12-08"}


def test_the_guess_is_shown_next_to_the_true_model(tmp_path):
    models = [{"name": "Haiku", "model": "anthropic/claude-haiku-5.5"},
              {"name": "Sol", "model": "openai/gpt-6.2-sol"}]
    g = report.guess_author(classifier(), NEWT, "anthropic/claude-haiku-5.5", models, "run1")
    assert (g["guess"], g["guess_name"], g["truth_name"], g["correct"], g["known"]) == \
        ("claude-haiku-5-5", "Haiku", "Haiku", True, True)
    assert g["probability"] == pytest.approx(1 / (1 + 2.718281828 ** -0.5), abs=1e-3)
    corner = ["10000000"] + NEWT
    g = report.guess_author(classifier(), corner, "anthropic/claude-haiku-5.5", models, "run1")
    assert (g["guess_name"], g["correct"]) == ("Sol", False)
    assert g["classifier"]["accuracy"] == 0.62 and not g["trained_on_this_run"]
    g = report.guess_author(classifier(sources=["/x/experiments/run1"]), NEWT,
                            "moonshotai/kimi-k2.7-code", models, "run1")
    assert (g["known"], g["truth_name"], g["trained_on_this_run"]) == \
        (False, "moonshotai/kimi-k2.7-code", True)


def test_authorship_alone_needs_no_model_calls(tmp_path):
    _, run_dir = make_run(tmp_path)
    state = demo_runs.run_state(run_dir)
    clients = FakeClients()
    s = report.Settings(authorship=classifier())
    r = report.build_report(run_dir, state, state["cells"][0], s, clients)
    assert "fidelity" not in r and r["authorship"]["truth_name"] == "Haiku"
    assert clients.calls == []


def test_the_saved_classifier_scores_a_character_when_it_is_here():
    path = ROOT / "experiments/_reports/authorship-model-v2/authorship-model.json"
    if not path.exists():
        pytest.skip("the saved classifier is not in this checkout")
    g = report.guess_author(authorship.load_model(path), NEWT, "openai/gpt-6.2-sol",
                            [{"name": "Sol", "model": "openai/gpt-6.2-sol"}], "run1")
    assert g["guess"] in g["classifier"]["labels"] and 0 < g["probability"] <= 1


# ---------------------------------------------------------------- the config

def test_the_config_file(tmp_path):
    path = tmp_path / "report.yaml"
    path.write_text("describer: openai-compat:m\njudge: ollama:phi4\nnamer: ollama:phi4\n"
                    "openai_compat: {base_url: http://127.0.0.1:1/v1, api_key_env: K}\n"
                    "repeats: 2\nauthorship_model: nowhere/authorship-model.json\n")
    logs = []
    s = report.load_settings(path, log=logs.append)
    assert (str(s.describer), str(s.judge), s.embed, s.repeats, s.base_url) == \
        ("openai-compat:m", "ollama:phi4", None, 2, "http://127.0.0.1:1/v1")
    # A classifier that isn't there leaves authorship out, and says so.
    assert s.authorship is None and "no authorship classifier" in logs[0]
    for bad in ("describer: openai-compat:m\n", "describer: nope:m\njudge: ollama:x\n",
                "repeats: 9\n", "- a list\n"):
        path.write_text(bad)
        with pytest.raises(report.ConfigError):
            report.load_settings(path)
    model = tmp_path / "authorship-model.json"
    model.write_text(json.dumps(classifier()))
    path.write_text(f"authorship_model: {model}\n")
    s = report.load_settings(path)
    assert s.authorship["labels"] == ["claude-haiku-5-5", "gpt-6-2-sol"]
    assert s.active and not s.fidelity


def test_the_checked_in_config_loads():
    """The demo ships with fidelity off (it needs phi4 in Ollama), so its
    report holds only the authorship guess."""
    s = report.load_settings(report.DEFAULT_CONFIG, log=lambda m: None)
    assert not s.fidelity and s.namer is None and s.embed is None


def test_unreachable_models_leave_only_authorship(tmp_path, monkeypatch, capsys):
    import argparse
    model = tmp_path / "authorship-model.json"
    model.write_text(json.dumps(classifier()))
    path = tmp_path / "report.yaml"
    path.write_text("describer: openai-compat:m\njudge: openai-compat:j\n"
                    "openai_compat: {base_url: http://127.0.0.1:1/v1, api_key_env: TBD_TEST_KEY}\n"
                    f"authorship_model: {model}\n")
    monkeypatch.delenv("TBD_TEST_KEY", raising=False)
    reporter = demo_server.start_reporter(path, argparse.ArgumentParser(), FakeClients())
    assert reporter is not None and not reporter.settings.fidelity
    assert reporter.settings.authorship is not None
    assert "TBD_TEST_KEY is not set" in capsys.readouterr().out
    path.write_text("describer: openai-compat:m\njudge: openai-compat:j\n"
                    "openai_compat: {base_url: http://127.0.0.1:1/v1, api_key_env: TBD_TEST_KEY}\n")
    assert demo_server.start_reporter(path, argparse.ArgumentParser(), FakeClients()) is None


# ---------------------------------------------------------------- the reporter

def wait_idle(reporter, timeout=10):
    deadline = time.monotonic() + timeout
    while not reporter.idle():
        assert time.monotonic() < deadline, "the reporter did not finish"
        time.sleep(0.02)


def test_the_reporter_writes_each_report_beside_the_game(tmp_path):
    _, run_dir = make_run(tmp_path)
    clients = FakeClients()
    order = []
    reporter = report.Reporter(settings(), demo_runs.run_state, clients)
    reporter.notify(run_dir, then=lambda: order.append(
        [c["sample"] for c in demo_runs.run_state(run_dir)["cells"] if c["design_report"]]))
    wait_idle(reporter)
    cells = demo_runs.run_state(run_dir)["cells"]
    for c in cells:
        assert c["design_report"] == f"{c['folder']}/design-report.json"
        assert json.loads((run_dir / c["design_report"]).read_text())["game"]["sample"] == c["sample"]
    # The game with no ROM was reported before the debugger was told.
    assert order == [[0]]
    # A second sweep finds every report written and asks no model.
    n = len(clients.calls)
    reporter.notify(run_dir)
    wait_idle(reporter)
    assert len(clients.calls) == n


def test_a_game_with_no_rom_goes_to_the_debugger_with_its_report(tmp_path):
    _, run_dir = make_run(tmp_path)
    collector = demo_runs.Collector(run_dir, reporter=report.Reporter(
        settings(), demo_runs.run_state, FakeClients()))
    collector.arrived()
    wait_idle(collector.reporter)
    inputs = run_dir / "debug" / debug.no_rom_id(0, 0, 0) / "inputs"
    assert json.loads((inputs / "design-report.json").read_text())["fidelity"]


def test_a_failure_is_recorded_and_the_debugger_still_hears(tmp_path):
    _, run_dir = make_run(tmp_path)
    told, logs = [], []

    def broken_state(run_dir):
        raise OSError("disk gone")
    reporter = report.Reporter(settings(), broken_state, FakeClients(), log=logs.append)
    reporter.notify(run_dir, then=lambda: told.append(1))
    wait_idle(reporter)
    assert told == [1] and "disk gone" in logs[0]
    # A model failure is kept in the report and is not tried again.
    clients = FakeClients(fail={"describe"})
    reporter = report.Reporter(settings(), demo_runs.run_state, clients)
    reporter.notify(run_dir)
    wait_idle(reporter)
    cell = demo_runs.run_state(run_dir)["cells"][0]
    saved = json.loads((run_dir / cell["design_report"]).read_text())
    assert "describe is down" in saved["fidelity"]["pictures"]["character"]["error"]
    n = len(clients.calls)
    reporter.notify(run_dir)
    wait_idle(reporter)
    assert len(clients.calls) == n


def test_a_report_follows_its_game_into_the_stored_archive(tmp_path):
    import shutil
    _, run_dir = make_run(tmp_path)
    clients = FakeClients()
    reporter = report.Reporter(settings(), demo_runs.run_state, clients)
    reporter.notify(run_dir)
    wait_idle(reporter)
    n = len(clients.calls)
    # The agent's archive arrives: the games' folders are now under agents/.
    for c in demo_runs.run_state(run_dir)["cells"]:
        dest = run_dir / "agents" / "a" / "jobs" / c["job"] / "sample-00"
        shutil.copytree(run_dir / c["folder"], dest,
                        ignore=shutil.ignore_patterns(report.REPORT))
    assert all(c["folder"].startswith("agents/") and c["design_report"] is None
               for c in demo_runs.run_state(run_dir)["cells"])
    reporter.notify(run_dir)
    wait_idle(reporter)
    assert all(c["design_report"] and c["design_report"].startswith("agents/")
               for c in demo_runs.run_state(run_dir)["cells"])
    assert len(clients.calls) == n   # copied, not made again


def test_a_game_with_no_picture_gets_no_report(tmp_path):
    reply = "NAME: Newt\nMANUAL:\nDodge.\n```asm\n not_an_opcode\n```\n"
    _, run_dir = make_run(tmp_path, replies={(0, 0): reply, (0, 1): reply})
    reporter = report.Reporter(settings(), demo_runs.run_state, FakeClients())
    reporter.notify(run_dir)
    wait_idle(reporter)
    assert all(c["design_report"] is None for c in demo_runs.run_state(run_dir)["cells"])


# ---------------------------------------------------------------- the real clients

@pytest.fixture
def chat_api():
    """A stand-in /v1 chat API (as in test_demo.py): it describes any image
    as a newt, and answers a judge with 1 and a namer in two lines."""
    bodies = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            bodies.append(body)
            content = body["messages"][-1]["content"]
            text = content if isinstance(content, str) else " ".join(
                p.get("text", "") for p in content if isinstance(p, dict))
            answer = ("1" if text.startswith("Here is a one-sentence description") else
                      "CHARACTER: a newt\nFOE: herons" if text.startswith("Here is a one")
                      else "A small newt.")
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            for ev in ({"choices": [{"delta": {"content": answer}, "finish_reason": None}]},
                       {"choices": [{"delta": {}, "finish_reason": "stop"}]}):
                self.wfile.write(b"data: " + json.dumps(ev).encode() + b"\n\n")
            self.wfile.write(b"data: [DONE]\n\n")

        def log_message(self, *args):
            pass

    srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_port}/v1", bodies
    srv.shutdown()


def test_the_report_through_the_real_clients(tmp_path, chat_api):
    url, bodies = chat_api
    _, run_dir = make_run(tmp_path, ideas=(FREE,), ingredients=None)
    s = report.Settings(describer=ModelSpec("openai-compat", "d"),
                        judge=ModelSpec("openai-compat", "j"),
                        namer=ModelSpec("openai-compat", "n"), base_url=url)
    state = demo_runs.run_state(run_dir)
    r = report.build_report(run_dir, state, state["cells"][0], s, s.clients())
    assert r["subjects"]["character"] == {"word": "a newt", "found": "namer"}
    pic = r["fidelity"]["pictures"]["character"]
    assert (pic["descriptions"][0]["text"], pic["matched"], pic["similarity"]) == \
        ("A small newt.", 1.0, None)
    # The describer was sent the picture; the namer and the judge only text.
    assert [b["model"] for b in bodies][:3] == ["n", "d", "j"]
    assert any(p.get("type") == "image_url" for p in bodies[1]["messages"][-1]["content"])
