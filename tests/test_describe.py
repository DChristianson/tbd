"""The fidelity score (tbd.eval.describe) against fake model clients: no
request reaches Ollama, Anthropic or RunPod."""

import base64
import json
import shutil
import statistics

import pytest

from tbd.eval import describe
from tbd.eval.catalog import design_id, design_key
from tbd.eval.claude_client import claude_body
from tbd.eval.describe import (NONE, Clients, ModelSpec, Sample, bootstrap_ci, centred, combine,
                               describer_id, parse_pick, random_samples, sprite_image,
                               subject_texts, summarize)
from tbd.paths import TASKS

DUDE = ["00011000", "00111100", "00011000", "01111110",
        "00011000", "00111100", "00100100", "01100110"]
CRAB = ["00000000", "10000001", "11011011", "01111110",
        "00111100", "01111110", "10000001", "00000000"]
FROG = ["00000000", "01100110", "11111111", "10111101",
        "11111111", "01111110", "11000011", "00000000"]
VOCAB = ["person", "crab", "frog", "robot", "plumber", "blob"]


def write_job(root, name, *, model, variant, designs, task="design1"):
    """A design job folder as case0 writes it (see tests/test_catalog.py)."""
    job = root / name
    job.mkdir(parents=True)
    (job / "config.json").write_text(json.dumps(
        {"model": model, "task": task, "variant": variant, "mode": "one-shot",
         "grader": "grade_reply", "samples": len(designs)}))
    lines = []
    for i, rows in enumerate(designs):
        folder = job / f"sample-{i:02d}" / "attempt-1"
        folder.mkdir(parents=True)
        (folder / "design.json").write_text(json.dumps({"name": "N", "note": "x", "rows": rows}))
        lines.append(json.dumps({"sample": i, "attempt_no": 1, "requested_model": model,
                                 "grade": {"ok": True, "category": "pass"}}))
    (job / "attempts.jsonl").write_text("\n".join(lines) + "\n")
    return job


@pytest.fixture
def experiment(tmp_path):
    """model-a draws the same crab three times; model-b draws one crab and a frog
    it calls a crab (it is in the crab variant) and a frog in the frog variant."""
    exp = tmp_path / "exp"
    write_job(exp / "jobs", "a-crab", model="model-a", variant="crab",
              designs=[CRAB, CRAB, ["0" * 8] + CRAB[:-1]])
    write_job(exp / "jobs", "b-crab", model="model-b", variant="crab", designs=[CRAB, FROG])
    write_job(exp / "jobs", "b-frog", model="model-b", variant="frog", designs=[FROG])
    return exp


class FakeClients(Clients):
    """The real request bodies, fake replies. The describer recognises CRAB and
    FROG by their image or rows and calls anything else a blob; the judge
    answers with the option its description names."""

    def __init__(self, fail_on=None, **kw):
        super().__init__(**kw)
        self.calls = []
        self.fail_on = fail_on

    def chat(self, spec, messages, images, *, temperature, seed, max_tokens):
        self.calls.append(("chat", str(spec), seed))
        text = messages[-1]["content"]
        if text.startswith("Here is a one-sentence description"):
            options = [ln.split(". ", 1)[1] for ln in text.splitlines()
                       if ln[:1].isdigit() and ". " in ln]
            said = text.split("Description: ", 1)[1].split("\n", 1)[0]
            for i, o in enumerate(options, 1):
                if o.split()[-1] in said:
                    return {"message": {"content": f"<think>hm</think>{i}"}}
            return {"message": {"content": str(len(options))}}
        if self.fail_on and self.fail_on(seed):
            raise describe.RequestFailed("boom", {})
        sprite = describe.sprite_image(centred(design_key(CRAB)))[0]
        frog = describe.sprite_image(centred(design_key(FROG)))[0]
        if images:
            what = "crab" if images[0] == sprite else "frog" if images[0] == frog else "blob"
        else:
            rows = "\n".join(centred(design_key(CRAB)))
            what = "crab" if rows in text else "blob"
        return {"message": {"content": f"A little {what}, seed {seed}."}}

    def embed(self, model, texts):
        self.calls.append(("embed", model, len(texts)))
        return [[1.0 if w in t else 0.0 for w in VOCAB] + [0.1] for t in texts]

    def check(self, specs, embed):
        return None


def run(experiment, *extra, clients=None, logs=None):
    clients = clients or FakeClients()
    logs = logs if logs is not None else []
    code = describe.main([str(experiment), "--describer", "ollama:gemma3:12b",
                          "--judge", "ollama:judge:7b", "--random", "2", *extra],
                         clients=clients, log=logs.append)
    return code, clients, logs


# ---------------------------------------------------------------- pieces

def test_model_specs_and_describer_ids():
    spec = ModelSpec.parse("ollama:gemma3:12b")
    assert (spec.provider, spec.model) == ("ollama", "gemma3:12b")
    assert describer_id(spec, "image") == "ollama-gemma3-12b"
    assert describer_id(spec, "rows", "v2") == "ollama-gemma3-12b-rows-v2"
    assert describer_id(ModelSpec.parse("openai-compat:vendor/m"), "image") == \
        "openai-compat-vendor-m"
    for bad in ("gemma3", "nope:m", "ollama:"):
        with pytest.raises(ValueError):
            ModelSpec.parse(bad)


def test_the_image_is_about_256_px_tall_with_square_pixels_dark_on_light():
    rows = centred("111/101")
    assert rows == ["00111000", "00101000"]   # cropped design centred in 8 columns
    png, settings = sprite_image(centred(design_key(DUDE)))
    assert png.startswith(b"\x89PNG")
    assert settings["scale"] == round(256 / (8 + 4))
    assert settings["height_px"] == 12 * settings["scale"]
    assert settings["width_px"] == 12 * settings["scale"]
    assert settings["fg"] < settings["bg"] and settings["margin_sprite_px"] == 2
    tall = sprite_image(centred(design_key(["10000000"] * 16)))[1]
    assert 240 <= tall["height_px"] <= 272


def test_each_provider_gets_the_image_in_its_own_form():
    png, _ = sprite_image(["10000001"])
    b64 = base64.b64encode(png).decode()
    msgs = [{"role": "user", "content": "what?"}]
    c = Clients(endpoint="ep", base_url="http://127.0.0.1:1/v1")
    o = c.body(ModelSpec("ollama", "m"), msgs, [png], temperature=0.7, seed=1, max_tokens=9)
    assert o["messages"] == [{"role": "user", "content": "what?", "images": [b64]}]
    r = c.body(ModelSpec("runpod", "m"), msgs, [png], temperature=0.7, seed=1, max_tokens=9)
    assert r["input"]["messages"] == o["messages"]
    a = c.body(ModelSpec("anthropic", "claude-haiku-5-5"), msgs, [png], temperature=0.7,
               seed=1, max_tokens=9)
    assert a["messages"][0]["content"][0] == {
        "type": "image", "source": {"type": "base64", "media_type": "image/png", "data": b64}}
    assert a["messages"][0]["content"][1] == {"type": "text", "text": "what?"}
    oc = c.body(ModelSpec("openai-compat", "m"), msgs, [png], temperature=0.7, seed=1,
                max_tokens=9)
    assert oc["messages"][0]["content"][1]["image_url"]["url"] == f"data:image/png;base64,{b64}"
    assert msgs == [{"role": "user", "content": "what?"}]   # never modified
    # Without images every client sends what it sent before.
    assert claude_body("m", msgs, max_tokens=9, effort="low")["messages"] == msgs


def test_judge_answers_are_parsed():
    options = ["a crab", "a frog"]
    assert parse_pick("2", options) == "a frog"
    assert parse_pick("Answer: 3.", options) == NONE
    assert parse_pick("I think it is a crab", options) == "a crab"
    assert parse_pick("9", options) is None
    assert parse_pick("no idea", options) is None


def test_subject_text_comes_from_the_task_folder_and_old_ids_resolve_to_the_archive():
    texts = subject_texts([("design1", "crab"), ("t6", "frog")])
    assert texts == {("design1", "crab"): "a crab", ("t6", "frog"): "a frog"}
    with pytest.raises(FileNotFoundError):
        subject_texts([("design1", "no-such-variant")])


def test_random_bitmaps_match_height_and_density_and_repeat_with_the_seed():
    samples = [Sample("m", "design1", "crab", design_key(CRAB), tuple(CRAB), "x"),
               Sample("m", "design1", "crab", design_key(DUDE), tuple(DUDE + ["0" * 8] * 4), "y")]
    a = random_samples(samples, 10, seed=42)
    assert a == random_samples(samples, 10, seed=42)
    assert a != random_samples(samples, 10, seed=43)
    shapes = {(len(s.rows), sum(r.count("1") for r in s.rows)) for s in samples}
    for s in a:
        assert s.author == "random" and s.subject == ("design1", "crab")
        assert (len(s.rows), sum(r.count("1") for r in s.rows)) in shapes
        assert all(len(r) == 8 for r in s.rows)


def test_bootstrap_is_seeded_and_brackets_the_mean():
    values = [0.1, 0.5, 0.9, 0.4, 0.6]
    ci = bootstrap_ci(values, seed=1)
    assert ci == bootstrap_ci(values, seed=1)
    assert ci[0] <= statistics.mean(values) <= ci[1]
    assert bootstrap_ci([], seed=1) is None
    assert bootstrap_ci([0.3, 0.3], seed=1) == [0.3, 0.3]


def rec(design, repeat, cos, pick):
    return {"design_id": design, "repeat": repeat, "description": "d",
            "embed": {"cosine": {"a crab": cos}}, "judge": {"pick": pick}}


def test_a_design_drawn_three_times_counts_three_times():
    k1, k2 = design_key(CRAB), design_key(DUDE)
    samples = ([Sample("m", "design1", "crab", k1, tuple(CRAB), f"s{i}") for i in range(3)]
               + [Sample("m", "design1", "crab", k2, tuple(DUDE), "s3")])
    records = {design_id(k1): [rec(design_id(k1), 1, 0.8, "a crab"),
                               rec(design_id(k1), 2, 0.6, "a crab")],
               design_id(k2): [rec(design_id(k2), 1, 0.2, NONE),
                               rec(design_id(k2), 2, 0.2, NONE)]}
    s = summarize(samples, records, {("design1", "crab"): "a crab"}, ["a crab"], seed=42)
    m = s["authors"]["m"]
    assert m["cosine"] == pytest.approx((0.7 * 3 + 0.2) / 4)   # not (0.7 + 0.2) / 2
    assert m["judge_correct"] == pytest.approx(0.75)
    assert m["confusion"] == {"a crab": {"a crab": 6, NONE: 2}}
    assert m["repeat_stdev_cosine"] == pytest.approx(statistics.stdev([0.8, 0.6]) * 3 / 4)
    assert s["repeat_spread"]["judge_agreement"] == 1.0
    assert s["repeat_spread"]["mean_stdev_cosine"] == pytest.approx(
        statistics.stdev([0.8, 0.6]) / 2, abs=1e-5)


def test_combine_puts_describers_side_by_side_and_finds_disagreements():
    def one(cos):
        return {"authors": {"m": {"cosine": cos, "cosine_ci95": None, "judge_correct": 1.0}},
                "designs": [{"id": "d1", "task": "design1", "variant": "crab",
                             "subject": "a crab", "cosine": cos, "picks": {"a crab": 3}}]}
    c = combine({"x": one(0.9), "y": one(0.3)})
    assert c["authors"]["m"]["mean_cosine"] == pytest.approx(0.6)
    assert set(c["authors"]["m"]["per_describer"]) == {"x", "y"}
    assert c["disagreements"][0]["cosine_range"] == pytest.approx(0.6)


# ---------------------------------------------------------------- the CLI

def test_a_run_describes_each_distinct_design_and_scores_it(experiment):
    attempts_before = {p: p.read_bytes() for p in (experiment / "jobs").rglob("*") if p.is_file()}
    code, clients, logs = run(experiment, "--repeats", "2")
    assert code == 0
    folder = experiment / "describe" / "ollama-gemma3-12b"
    records = sorted((folder / "records").glob("*.json"))
    # CRAB (5 samples incl. a shifted copy) and FROG, plus 2 random per subject.
    distinct = {r.name.split(".")[0] for r in records}
    assert design_id(design_key(CRAB)) in distinct and design_id(design_key(FROG)) in distinct
    assert len(records) == 2 * len(distinct)
    r = json.loads((folder / "records" / f"{design_id(design_key(CRAB))}.r2.json").read_text())
    assert r["description"].startswith("A little crab") and r["seed"] == 43
    assert r["request"]["messages"][0]["images"]          # the PNG, base64
    assert "NAME" not in json.dumps(r["request"]) and "Design a small" not in json.dumps(r["request"])
    assert r["image"]["scale"] and r["embed"]["model"] == "nomic-embed-text"
    assert r["judge"]["pick"] == "a crab" and r["judge"]["model"] == "judge:7b"
    assert r["embed"]["cosine"]["a crab"] > r["embed"]["cosine"]["a frog"]
    summary = json.loads((folder / "summary.json").read_text())
    a, b = summary["authors"]["model-a"], summary["authors"]["model-b"]
    assert a["samples"] == 3 and a["judge_correct"] == 1.0
    # model-b's frog in the crab variant reads as a frog: a confusion, not a hit.
    assert b["confusion"]["a crab"] == {"a crab": 2, "a frog": 2}
    assert b["judge_correct"] == pytest.approx(2 / 3)
    assert summary["authors"]["random"]["confusion"]["a crab"] == {NONE: 4}
    assert "human" not in summary["authors"]   # no human sprites exist yet
    settings = json.loads((folder / "settings.json").read_text())
    assert settings["as"] == "image" and settings["image"]["target_height_px"] == 256
    assert settings["options"] == ["a crab", "a frog", NONE]
    combined = json.loads((experiment / "describe" / "summary.json").read_text())
    assert combined["describers"] == ["ollama-gemma3-12b"]
    # attempts are only read
    assert {p: p.read_bytes() for p in (experiment / "jobs").rglob("*") if p.is_file()} \
        == attempts_before


def test_several_folders_are_described_together_into_out(experiment, tmp_path, capsys):
    topup = tmp_path / "topup"
    write_job(topup / "jobs", "a-crab", model="model-a", variant="crab", designs=[CRAB, FROG])
    both = [str(experiment), str(topup), "--describer", "ollama:gemma3:12b",
            "--judge", "ollama:judge:7b", "--random", "2"]
    with pytest.raises(SystemExit):
        describe.main(both, clients=FakeClients(), log=lambda *_: None)
    assert "--out is required" in capsys.readouterr().err
    out = tmp_path / "fidelity"
    code = describe.main(both + ["--out", str(out)], clients=FakeClients(), log=lambda *_: None)
    assert code == 0 and not (experiment / "describe").exists()
    summary = json.loads((out / "ollama-gemma3-12b" / "summary.json").read_text())
    assert summary["authors"]["model-a"]["samples"] == 5
    settings = json.loads((out / "ollama-gemma3-12b" / "settings.json").read_text())
    assert settings["sources"] == [str(experiment.resolve()), str(topup.resolve())]
    # Other folders into the same output: refused, since results would mix.
    with pytest.raises(SystemExit):
        describe.main([str(experiment)] + both[2:] + ["--out", str(out)],
                      clients=FakeClients(), log=lambda *_: None)
    assert "sources" in capsys.readouterr().err


def test_settings_written_before_sources_were_recorded_still_resume(experiment):
    assert run(experiment)[0] == 0
    path = experiment / "describe" / "ollama-gemma3-12b" / "settings.json"
    old = json.loads(path.read_text())
    del old["sources"]
    path.write_text(json.dumps(old))
    code, clients, _ = run(experiment)
    assert code == 0 and not [c for c in clients.calls if c[0] == "chat"]


def test_a_rerun_sends_nothing_new_and_more_repeats_add_only_the_new_ones(experiment):
    run(experiment, "--repeats", "1")
    folder = experiment / "describe" / "ollama-gemma3-12b" / "records"
    first = {p.name: p.read_bytes() for p in folder.iterdir()}
    code, clients, _ = run(experiment, "--repeats", "1")
    assert code == 0
    assert [c for c in clients.calls if c[0] == "chat"] == []
    code, clients, _ = run(experiment, "--repeats", "2")
    chats = [c for c in clients.calls if c[0] == "chat"]
    assert len(chats) == 2 * len(first)          # one describe and one judge each
    assert all(c[2] == 43 for c in chats if c[1] == "ollama:gemma3:12b")
    for name, data in first.items():
        assert (folder / name).read_bytes() == data   # never overwritten


def test_other_settings_are_refused_and_a_tag_gives_a_new_folder(experiment, capsys):
    run(experiment, "--repeats", "1")
    with pytest.raises(SystemExit):
        run(experiment, "--repeats", "1", "--embed", "other-embed")
    assert "embed" in capsys.readouterr().err
    code, _, _ = run(experiment, "--repeats", "1", "--embed", "other-embed", "--tag", "e2")
    assert code == 0
    assert (experiment / "describe" / "ollama-gemma3-12b-e2" / "settings.json").exists()


def test_rows_mode_sends_text_and_gets_its_own_folder(experiment):
    code, clients, _ = run(experiment, "--repeats", "1", "--as", "rows")
    assert code == 0
    folder = experiment / "describe" / "ollama-gemma3-12b-rows"
    r = json.loads((folder / "records" / f"{design_id(design_key(CRAB))}.r1.json").read_text())
    assert r["image"] is None and "images" not in r["request"]["messages"][0]
    assert "\n".join(centred(design_key(CRAB))) in r["request"]["messages"][0]["content"]
    assert r["description"].startswith("A little crab")


def test_a_failed_request_saves_nothing_and_is_retried_by_the_next_run(experiment):
    code, _, logs = run(experiment, "--repeats", "2",
                        clients=FakeClients(fail_on=lambda seed: seed == 43))
    assert code == 1 and any("failed: boom" in line for line in logs)
    folder = experiment / "describe" / "ollama-gemma3-12b" / "records"
    assert not list(folder.glob("*.r2.json")) and list(folder.glob("*.r1.json"))
    assert run(experiment, "--repeats", "2")[0] == 0
    assert len(list(folder.glob("*.r2.json"))) == len(list(folder.glob("*.r1.json")))


def test_dry_run_prints_the_requests_and_sends_and_writes_nothing(experiment):
    clients = FakeClients()
    code, _, logs = run(experiment, "--dry-run", "--describer", "anthropic:claude-haiku-5-5",
                        clients=clients)
    assert code == 0
    assert clients.calls == []
    assert not (experiment / "describe").exists()
    out = "\n".join(logs)
    assert "first describe request (ollama:gemma3:12b" in out
    assert '"images": [' in out and '"type": "image"' in out
    assert "/api/embed" in out and "none of these" in out


def test_human_sprites_join_as_one_more_author(experiment, tmp_path):
    root = tmp_path / "tasks"
    for v in ("crab", "frog"):
        shutil.copytree(TASKS / "design1" / v, root / "design1" / v)
    (root / "design1" / "crab" / "human").mkdir()
    (root / "design1" / "crab" / "human" / "ann.txt").write_text(
        "NAME: Crab\nNOTE: claws up.\nROWS:\n" + "\n".join(CRAB) + "\n")
    (root / "design1" / "crab" / "human" / "bad.txt").write_text("no rows here\n")
    plan = describe.make_plan(experiment, random_per_subject=0, seed=42, root=root)
    human = [s for s in plan.samples if s.author == "human"]
    assert len(human) == 1 and human[0].key == design_key(CRAB)


def test_limit_keeps_the_most_drawn_designs(experiment):
    plan = describe.make_plan(experiment, random_per_subject=2, seed=42, limit=1)
    assert list(plan.designs) == [design_id(design_key(CRAB))]
    assert {s.id for s in plan.samples} == {design_id(design_key(CRAB))}


def test_describers_and_the_judge_are_required(experiment, capsys):
    with pytest.raises(SystemExit):
        describe.main([str(experiment), "--judge", "ollama:j"], clients=FakeClients())
    with pytest.raises(SystemExit):
        describe.main([str(experiment), "--describer", "ollama:d"], clients=FakeClients())
    with pytest.raises(SystemExit):
        describe.main([str(experiment), "--describer", "d", "--judge", "ollama:j"],
                      clients=FakeClients())


def test_a_model_that_is_not_available_stops_the_run_before_any_request(experiment):
    class Missing(FakeClients):
        def check(self, specs, embed):
            self.checked = ([str(x) for x in specs], embed)
            return "not pulled in Ollama: judge:7b"
    clients = Missing()
    code, _, logs = run(experiment, clients=clients)
    assert code == 1 and "not pulled in Ollama: judge:7b" in logs
    assert clients.checked == (["ollama:gemma3:12b", "ollama:judge:7b"], "nomic-embed-text")
    assert clients.calls == []
    assert not list((experiment / "describe").glob("*/records/*.json"))


def test_the_check_asks_ollama_for_every_ollama_model_and_the_embedding_model(monkeypatch):
    asked = []
    monkeypatch.setattr("tbd.eval.experiment.ollama_check",
                        lambda models: asked.append(models) or None)
    specs = [ModelSpec.parse("ollama:mistral-small3.2"), ModelSpec.parse("ollama:phi4")]
    assert Clients().check(specs, "nomic-embed-text") is None
    assert asked == [["mistral-small3.2", "phi4", "nomic-embed-text"]]


def test_a_describer_stops_after_failures_in_a_row(experiment):
    clients = FakeClients(fail_on=lambda seed: True)
    code, _, logs = run(experiment, "--repeats", "3", clients=clients)
    assert code == 1
    describes = [c for c in clients.calls if c[0] == "chat" and c[1] == "ollama:gemma3:12b"]
    assert len(describes) == describe.MAX_CONSECUTIVE_FAILURES
    assert any("stopped after 5 failures in a row" in line for line in logs)


def test_an_anthropic_error_reply_fails_one_request_not_the_run(monkeypatch):
    import sys
    import types

    class APIStatusError(Exception):
        status_code = 529
    monkeypatch.setitem(sys.modules, "anthropic", types.SimpleNamespace(APIStatusError=APIStatusError))

    def overloaded(*a, **kw):
        raise APIStatusError("overloaded")
    monkeypatch.setattr("tbd.eval.claude_client.claude_chat", overloaded)
    with pytest.raises(describe.ServerError, match="HTTP 529 from Anthropic"):
        Clients().chat(ModelSpec.parse("anthropic:claude-haiku-5-5"),
                       [{"role": "user", "content": "hi"}], None,
                       temperature=0.7, seed=42, max_tokens=100)


def test_num_thread_goes_to_ollama_requests_only():
    msgs = [{"role": "user", "content": "hi"}]
    opts = dict(temperature=0.7, seed=42, max_tokens=100)
    clients = Clients(num_thread=8)
    ollama = clients.body(ModelSpec.parse("ollama:phi4"), msgs, None, **opts)
    assert ollama["options"]["num_thread"] == 8
    claude = clients.body(ModelSpec.parse("anthropic:claude-haiku-5-5"), msgs, None, **opts)
    assert "num_thread" not in json.dumps(claude)
    default = Clients().body(ModelSpec.parse("ollama:phi4"), msgs, None, **opts)
    assert "num_thread" not in default["options"]


# ---------------------------------------------------------------- --parallel

class SlowClients(FakeClients):
    """FakeClients whose describe requests take a moment, counting how many
    are in flight at once."""

    def __init__(self, **kw):
        super().__init__(**kw)
        import threading
        self.lock = threading.Lock()
        self.now = self.most = 0

    def chat(self, spec, messages, images, **kw):
        import time
        if str(spec) != "ollama:gemma3:12b":
            return super().chat(spec, messages, images, **kw)
        with self.lock:
            self.now += 1
            self.most = max(self.most, self.now)
        try:
            time.sleep(0.02)
            return super().chat(spec, messages, images, **kw)
        finally:
            with self.lock:
                self.now -= 1


def records(folder):
    """Each record without the fields that say when and how it was sent."""
    out = {}
    for p in sorted(folder.glob("*.json")):
        r = json.loads(p.read_text())
        out[p.name] = {k: v for k, v in r.items() if k not in ("time", "parallel")}
    return out


def test_parallel_requests_give_the_same_records(experiment, tmp_path):
    other = tmp_path / "copy"
    shutil.copytree(experiment, other)
    one = SlowClients()
    assert run(experiment, "--repeats", "2", clients=one)[0] == 0
    four = SlowClients()
    code, _, logs = run(other, "--repeats", "2", "--parallel", "4", clients=four)
    assert code == 0 and one.most == 1 and four.most > 1
    assert any("4 at a time" in line for line in logs)
    a = experiment / "describe" / "ollama-gemma3-12b" / "records"
    b = other / "describe" / "ollama-gemma3-12b" / "records"
    assert records(a) == records(b) and records(a)
    assert {json.loads(p.read_text())["parallel"] for p in b.glob("*.json")} == {4}


def test_parallel_stops_after_failures_in_a_row_and_sends_little_more(experiment):
    clients = FakeClients(fail_on=lambda seed: True)
    code, _, logs = run(experiment, "--repeats", "3", "--parallel", "2", clients=clients)
    assert code == 1 and any("stopped after 5 failures in a row" in line for line in logs)
    describes = [c for c in clients.calls if c[0] == "chat" and c[1] == "ollama:gemma3:12b"]
    # At most the one other request under way when the fifth failure came back.
    assert describe.MAX_CONSECUTIVE_FAILURES <= len(describes) <= describe.MAX_CONSECUTIVE_FAILURES + 1


def test_an_unexpected_error_sends_nothing_more(experiment):
    class Broken(FakeClients):
        def chat(self, spec, messages, images, **kw):
            self.calls.append(("chat", str(spec), kw["seed"]))
            raise RuntimeError("bug")
    clients = Broken()
    with pytest.raises(RuntimeError):
        run(experiment, "--repeats", "3", "--parallel", "2", clients=clients)
    # Only the requests already in flight were sent; nothing was queued.
    assert len([c for c in clients.calls if c[0] == "chat"]) <= 2


def test_after_an_unexpected_error_records_under_way_are_saved(experiment):
    import threading
    gate = threading.Event()

    class OneBreaks(FakeClients):
        def chat(self, spec, messages, images, **kw):
            if str(spec) == "ollama:gemma3:12b" and kw["seed"] == 42 and not gate.is_set():
                gate.set()
                raise RuntimeError("bug")
            if str(spec) == "ollama:gemma3:12b":
                gate.wait(1)   # the other record is under way when the bug surfaces
            return super().chat(spec, messages, images, **kw)
    with pytest.raises(RuntimeError):
        run(experiment, "--repeats", "2", "--parallel", "2", clients=OneBreaks())
    folder = experiment / "describe" / "ollama-gemma3-12b" / "records"
    assert len(list(folder.glob("*.json"))) == 1


def test_parallel_must_be_at_least_one(experiment):
    with pytest.raises(SystemExit):
        run(experiment, "--parallel", "0")
