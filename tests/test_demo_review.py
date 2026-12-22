"""Reviewing proposed facts (tbd.demo.review): each is listed with its
diagnosis, its fix's check and its citations; only a fact whose fix passed
can be accepted; accepting writes an agent_discovered fact with a new id and
its provenance, and the store still loads; reference solutions are never
quoted; the builder offers the "agent" condition once the store has such a
fact. Every test writes into a copy of facts/, never the repository's."""

import json
import shutil
import threading
import urllib.request

import pytest

from tbd.demo import review
from tbd.demo import runs as demo_runs
from tbd.demo import server as demo_server
from tbd.eval import facts, tasks
from tbd.paths import FACTS
from tests.test_demo_debug import FACT, POOL, make_run, post
from tests.test_demo_relaunch import REC, answer

OTHER = {"text": "VSYNC must be on for three lines.", "problem": "compile", "citations": []}


@pytest.fixture
def store(tmp_path):
    d = tmp_path / "facts"
    shutil.copytree(FACTS, d)
    return d


def proposed(tmp_path, passed=True):
    out, run_dir = make_run(tmp_path)
    post(run_dir)
    d = run_dir / "debug" / "norom-i0-m0-s0"
    answer(d, {**REC, "facts": [FACT, OTHER]}, passed=passed)
    ver = json.loads((d / "verify/verification.json").read_text())
    ver["change"] = {"from_scratch": False, "similarity": 0.92, "lines_changed": 3,
                     "replaced": False}
    (d / "verify/verification.json").write_text(json.dumps(ver))
    return out, d


def test_each_proposed_fact_is_listed_with_what_backs_it(tmp_path, store):
    out, d = proposed(tmp_path)
    first, second = review.proposals(out, facts.load(store))
    assert (first["key"], second["key"]) == ("run1/norom-i0-m0-s0#1", "run1/norom-i0-m0-s0#2")
    assert (first["text"], first["diagnosis"], first["citations"]) == \
        (FACT["text"], REC["diagnosis"], FACT["citations"])
    assert first["verification"] == {"passed": True, "category": None, "detail": None,
                                          "kept": 0.92, "replaced": False, "from_scratch": False}
    shown = review.describe(first)
    assert "keeps 92% of the model's program" in shown and "racer-check on out/fixed.asm" in shown
    # The other request is still queued, so it proposes nothing yet.
    assert all(p["request"] == "norom-i0-m0-s0" for p in review.proposals(out, facts.load(store)))


def test_accepting_writes_an_agent_fact_with_a_new_id(tmp_path, store):
    out, d = proposed(tmp_path)
    before = facts.load(store)
    fact = review.accept(out, "run1/norom-i0-m0-s0#1", "MIT (this repository)", store_dir=store)
    after = facts.load(store)
    assert [f.fact_id for f in after] == [f.fact_id for f in before] + [fact.fact_id]
    assert int(fact.fact_id[1:]) == max(int(f.fact_id[1:]) for f in before) + 1
    assert (fact.source_type, fact.text, fact.found_by, fact.found_in, fact.cites) == (
        "agent_discovered", FACT["text"], "fake none", "run1/norom-i0-m0-s0",
        tuple(FACT["citations"]))
    assert fact.source_ref.endswith("run1/debug/norom-i0-m0-s0")
    assert (fact.license, fact.confidence) == ("MIT (this repository)", review.DEFAULT_CONFIDENCE)
    assert facts.select(after, "agent") == [fact]
    # The second gets the next id, and a fact with no citations cites the check.
    other = review.accept(out, "run1/norom-i0-m0-s0#2", "MIT", confidence=0.6, store_dir=store)
    assert int(other.fact_id[1:]) == int(fact.fact_id[1:]) + 1 and "verification" in other.cites[0]
    # Accepted facts leave the list of what is to review.
    assert [p["decision"]["accepted"] for p in review.proposals(out, facts.load(store))] == \
        [fact.fact_id, other.fact_id]
    with pytest.raises(review.ReviewError, match="already accepted"):
        review.accept(out, "run1/norom-i0-m0-s0#1", "MIT", store_dir=store)


def test_an_id_the_store_once_used_is_not_given_again(store):
    # The repository's history holds at least every id in the store now.
    assert {int(f.fact_id[1:]) for f in facts.load(FACTS)} <= review.ids_ever_used(FACTS)
    (store / "high.toml").write_text(facts.to_toml(facts.Fact(
        "F120", "A fact.", "official_doc", "vendor/atari2600/vcs.h", "GPL", 0.9)))
    assert review.next_id(store) == "F121"


def test_what_cannot_be_accepted(tmp_path, store):
    out, d = proposed(tmp_path, passed=False)
    with pytest.raises(review.ReviewError, match="did not pass"):
        review.accept(out, "run1/norom-i0-m0-s0#1", "MIT", store_dir=store)
    answer(d, {**REC, "facts": [{**FACT, "text": "x " * 200}]})
    with pytest.raises(review.ReviewError, match="shorter wording"):
        review.accept(out, "run1/norom-i0-m0-s0#1", "MIT", store_dir=store)
    for bad in ("run1/norom-i0-m0-s0#9", "run1/norom-i0-m0-s0", "nope/x#1"):
        with pytest.raises(review.ReviewError):
            review.accept(out, bad, "MIT", store_dir=store)
    with pytest.raises(review.ReviewError, match="license"):
        review.accept(out, "run1/norom-i0-m0-s0#1", " ", text="Short.", store_dir=store)
    # A reference solution's line never reaches the store.
    line = next(l.strip() for l in tasks.load("tier1").reference.read_text().splitlines()
                if len(l.strip().lstrip(";").strip()) >= 30)
    with pytest.raises(review.ReviewError, match="reference solution"):
        review.accept(out, "run1/norom-i0-m0-s0#1", "MIT", text=f"Write {line}", store_dir=store)
    assert sorted(p.name for p in store.glob("*.toml")) == sorted(p.name for p in FACTS.glob("*.toml"))
    # A reworded fact is accepted.
    fact = review.accept(out, "run1/norom-i0-m0-s0#1", "MIT", text="A short wording.",
                         store_dir=store)
    assert fact.text == "A short wording."


def test_a_rejected_fact_leaves_the_list(tmp_path, store):
    out, d = proposed(tmp_path)
    review.reject(out, "run1/norom-i0-m0-s0#2", "too specific to this game", store_dir=store)
    [rejected] = [p for p in review.proposals(out, facts.load(store)) if p["decision"]]
    assert rejected["decision"]["rejected"] == "too specific to this game"


def test_the_command_says_the_store_changed(tmp_path, store, monkeypatch, capsys):
    out, d = proposed(tmp_path)
    monkeypatch.setattr(review, "FACTS", store)
    assert review.main(["--out", str(out), "list"]) == 0
    assert "run1/norom-i0-m0-s0#1  [to review]" in capsys.readouterr().out
    assert review.main(["--out", str(out), "accept", "run1/norom-i0-m0-s0#1",
                        "--license", "MIT"]) == 0
    said = capsys.readouterr().out
    assert "tracked by git" in said and "commit it" in said
    assert review.main(["--out", str(out), "accept", "run1/norom-i0-m0-s0#1",
                        "--license", "MIT"]) == 1
    assert "already accepted" in capsys.readouterr().err


def test_the_builder_offers_the_agent_condition_once_the_store_has_one(tmp_path, store, monkeypatch):
    monkeypatch.setattr(demo_server, "FACTS", store)
    runs = demo_runs.Runs(tmp_path / "experiments", POOL)
    http = demo_server.serve(runs, port=0)
    threading.Thread(target=http.serve_forever, daemon=True).start()
    get = lambda: json.loads(urllib.request.urlopen(
        f"http://127.0.0.1:{http.server_address[1]}/api/pool", timeout=10).read())
    try:
        assert "agent" not in get()["facts"]
        out, d = proposed(tmp_path / "x")
        review.accept(out, "run1/norom-i0-m0-s0#1", "MIT", store_dir=store)
        assert get()["facts"] == ["none", "contributed", "agent"]
    finally:
        http.shutdown()
