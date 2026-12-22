"""The curriculum (curriculum/README.md): its files, the standings and the page.
No model calls, and no tools: grading is stubbed where a test needs it."""

import json
import shutil
from pathlib import Path

import pytest

from tbd.curriculum import roster, site, standings
from tbd.paths import CURRICULUM, TASKS


def _copy(tmp_path) -> Path:
    d = tmp_path / "curriculum"
    shutil.copytree(CURRICULUM, d)
    return d


def _append(path: Path, text: str) -> None:
    path.write_text(path.read_text() + "\n" + text)


MODEL = """[[model]]
id = "{id}"
name = "A model"
open_weights = true
runs_as = ["{run}"]
status = "{status}"
tier = 1
since = 2026-12-07
decided_by = "tbd-kip.4"
"""


# ---------------------------------------------------------------- files

def test_committed_files_load():
    cur = roster.load()
    assert any(m.status == "student" for m in cur.models)
    assert cur.policy["promotion"]["canonical_required"] is True


def test_committed_standings_name_only_roster_models():
    data = json.loads((CURRICULUM / "standings.json").read_text())
    assert set(data["models"]) <= set(roster.load().by_id())


@pytest.mark.parametrize("entry, message", [
    (MODEL.format(id="x", run="x-run", status="retired"), "status"),
    (MODEL.format(id="qwen3.6-27b", run="x-run", status="student"), "duplicate id"),
    (MODEL.format(id="x", run="qwen3.6:27b", status="student"), "runs_as of both"),
    (MODEL.format(id="Has Caps", run="x-run", status="student"), "lower case"),
])
def test_roster_rejects(tmp_path, entry, message):
    d = _copy(tmp_path)
    _append(d / "models.toml", entry)
    with pytest.raises(roster.CurriculumError, match=message):
        roster.load(d)


@pytest.mark.parametrize("run, message", [
    ('run = { provider = "ollama", model = "other-name" }', "must be one of runs_as"),
    ('run = { model = "x-run" }', "provider must be"),
    ('run = "x-run"', "must be a table"),
    ('via.openrouter = { provider = "openai-compat", model = "other" }', "via.openrouter"),
])
def test_roster_rejects_a_bad_run_table(tmp_path, run, message):
    d = _copy(tmp_path)
    _append(d / "models.toml", MODEL.format(id="x", run="x-run", status="student") + run + "\n")
    with pytest.raises(roster.CurriculumError, match=message):
        roster.load(d)


@pytest.mark.parametrize("price", ['price = { input = 1.0 }', 'price = { input = -1, output = 2 }',
                                   'price = "cheap"'])
def test_roster_rejects_a_bad_price(tmp_path, price):
    d = _copy(tmp_path)
    _append(d / "models.toml", MODEL.format(id="x", run="x-run", status="student") + price + "\n")
    with pytest.raises(roster.CurriculumError, match="price"):
        roster.load(d)


def test_every_paid_roster_model_has_a_price():
    from tbd.eval import spend
    for m in roster.load().models:
        e = m.entry()
        if spend.metered(e["provider"], e.get("base_url")):
            assert m.price, m.id


def test_every_roster_model_can_be_run():
    for m in roster.load().models:
        assert m.entry()["model"] in m.runs_as


def test_resolve_entry():
    cur = roster.load()
    assert roster.resolve_entry({"roster": "claude-opus-5.5"}, cur) == {
        "provider": "anthropic", "model": "claude-opus-5-5"}
    via = roster.resolve_entry({"roster": "claude-opus-5.5", "via": "openrouter",
                                "max_tokens": 9000}, cur)
    assert via["model"] == "anthropic/claude-opus-5.5"
    assert via["provider"] == "openai-compat" and via["max_tokens"] == 9000
    plain = {"provider": "ollama", "model": "llama3.1"}
    assert roster.resolve_entry(plain, cur) is plain


@pytest.mark.parametrize("ref, message", [
    ({"roster": "nobody"}, "no such id"),
    ({"roster": "qwen3.6-27b", "via": "openrouter"}, "no via.openrouter"),
    ({"roster": "claude-opus-5.5", "model": "claude-haiku-5-5"}, "can't set"),
])
def test_resolve_entry_rejects(ref, message):
    with pytest.raises(roster.CurriculumError, match=message):
        roster.resolve_entry(ref, roster.load())


def test_experiment_expands_a_roster_reference_like_the_entry_it_names():
    from tbd.eval import experiment
    base = {"experiment": "x", "facts": ["none"], "modes": ["one-shot"],
            "tasks": [{"id": "tier1", "variants": ["canonical"]}], "max_tokens": 1000}
    inline = experiment.expand({**base, "models": [
        {"provider": "openai-compat", "model": "anthropic/claude-haiku-5.5",
         "base_url": "https://openrouter.ai/api/v1", "api_key_env": "TBD_OPENROUTER_API_KEY",
         "max_tokens": 64000}]})
    ref = experiment.expand({**base, "models": [
        {"roster": "claude-haiku-5.5", "via": "openrouter", "max_tokens": 64000}]})
    assert [vars(j) for j in ref] == [vars(j) for j in inline]
    with pytest.raises(experiment.DefinitionError, match="no such id"):
        experiment.expand({**base, "models": [{"roster": "nobody"}]})


def test_demo_pool_resolves_roster_references():
    from tbd.demo import runs
    from tbd.paths import ROOT
    pool = runs.load_pool(ROOT / "demo" / "pool.yaml")
    for m in pool["models"]:
        assert "roster" not in m["entry"] and m["entry"]["model"]


FINDING = """[[finding]]
id = "N001"
models = {models}
tier = 1
kind = "failure"
pattern = "Turned the picture on a line early."
evidence = {evidence}
outcome = "{outcome}"
"""


@pytest.mark.parametrize("models, evidence, outcome, message", [
    ('["qwen3.6-27b"]', "[]", "open", "evidence"),
    ('["nobody"]', '["e/j/sample-00/attempt-1"]', "open", "not in the roster"),
    ('["qwen3.6-27b"]', '["e/j/sample-00/attempt-1"]', "maybe", "outcome"),
])
def test_findings_reject(tmp_path, models, evidence, outcome, message):
    d = _copy(tmp_path)
    _append(d / "findings.toml", FINDING.format(models=models, evidence=evidence, outcome=outcome))
    with pytest.raises(roster.CurriculumError, match=message):
        roster.load(d)


def test_finding_accepted(tmp_path):
    d = _copy(tmp_path)
    _append(d / "findings.toml", FINDING.format(
        models='["qwen3.6-27b"]', evidence='["e/j/sample-00/attempt-1"]', outcome="fact:F019"))
    assert roster.load(d).findings[0].outcome == "fact:F019"


def test_external_needs_a_roster_model(tmp_path):
    d = _copy(tmp_path)
    (d / "external.toml").write_text(
        '[[result]]\nmodel = "nobody"\nsource = "S"\ndate = 2026-12-01\ntier = 1\n'
        "challenges_passed = 1\nchallenges = 9\nsamples_per_challenge = 1\n"
        "attempts_per_sample = 3\n")
    with pytest.raises(roster.CurriculumError, match="not in the roster"):
        roster.load(d)


def test_policy_rejects_a_missing_key(tmp_path):
    d = _copy(tmp_path)
    p = d / "policy.toml"
    p.write_text(p.read_text().replace("min_share = 0.667", ""))
    with pytest.raises(roster.CurriculumError, match="min_share"):
        roster.load(d)


# ---------------------------------------------------------------- challenges

@pytest.mark.parametrize("task, variant, expected", [
    ("tier1", "blue", (1, "blue")),
    ("t1", "blue", (1, "blue")),            # archived id, same prompt
    ("t2", "canonical", (1, "sweep")),      # renamed when the tiers came in
    ("design1", "canonical", None),         # art, not a technical tier
    ("nope", "canonical", None),
])
def test_challenge_map(task, variant, expected):
    assert standings.ChallengeMap()(task, variant) == expected


def test_archived_ids_with_changed_prompts_are_left_out():
    cmap = standings.ChallengeMap()
    for p in sorted(TASKS.glob("archive/*/*/*/prompt.txt")):
        target = cmap(p.parent.parent.name, p.parent.name)
        if target is not None:
            tier, v = target
            assert (TASKS / f"tier{tier}" / v / "prompt.txt").read_bytes() == p.read_bytes()


# ---------------------------------------------------------------- scoring

POLICY = {"promotion": {"canonical_required": True, "min_share": 0.667}}


def _cells(**passed):
    return {f"tier1/{v}": {"samples": 10, "passed": n, "first_passed": 0, "sources": []}
            for v, n in passed.items()}


def test_promotion_needs_the_canonical_and_two_thirds():
    names = ["canonical", "a", "b"]
    s = standings.tier_summary(_cells(canonical=1, a=3, b=0), 1, names, POLICY)
    assert (s["passed"], s["promotion_needs"], s["meets_promotion"]) == (2, 2, True)
    s = standings.tier_summary(_cells(canonical=0, a=10, b=10), 1, names, POLICY)
    assert not s["meets_promotion"]
    s = standings.tier_summary(_cells(canonical=10), 1, names, POLICY)
    assert not s["meets_promotion"]
    assert s["all_samples"] == 1


@pytest.mark.parametrize("n, need", [(3, 2), (9, 6), (12, 8), (13, 9)])
def test_two_thirds_rounds_as_written(n, need):
    names = ["canonical"] + [f"v{i}" for i in range(n - 1)]
    assert standings.tier_summary({}, 1, names, POLICY)["promotion_needs"] == need


def test_condition_labels():
    first = {"mode": "one-shot", "budget": 1, "facts": "none", "fact_snapshot": None,
             "fix_syntax": False}
    assert standings.condition_label(first) == "first try, no notes"
    retry = {**first, "mode": "tool-feedback", "budget": 4, "facts": "contributed",
             "fact_snapshot": "50aceac3e0f8", "fix_syntax": True}
    assert standings.condition_label(retry) == \
        "retries (4 attempts), contributed notes 50aceac3e0f8, syntax fixer"


class StubGrader(standings.Grader):
    """Passes a program when it contains PASS; no tools needed."""

    def __init__(self):
        super().__init__(None)
        self.toolchain = {"dasm": "test", "racer_check": "test"}

    def grade(self, challenge, program):
        return b"PASS" in program


def _job(exp: Path, name: str, cfg: dict, samples: list[list[str | None]]):
    """samples: per sample, per attempt, the program (None: the request timed out)."""
    d = exp / "jobs" / name
    d.mkdir(parents=True)
    (d / "config.json").write_text(json.dumps(cfg))
    lines = []
    for s, attempts in enumerate(samples):
        for n, prog in enumerate(attempts, 1):
            folder = d / f"sample-{s:02d}" / f"attempt-{n}"
            folder.mkdir(parents=True)
            cat = "timeout" if prog is None else "output_mismatch"
            if prog is not None:
                (folder / "prog.asm").write_text(prog)
            lines.append(json.dumps({"sample": s, "attempt_no": n,
                                     "grade": {"ok": False, "category": cat}}))
    (d / "attempts.jsonl").write_text("\n".join(lines) + "\n")


CFG = {"model": "qwen3.6:27b", "task": "t1", "variant": "blue", "mode": "tool-feedback",
       "retries": 2, "facts": "contributed", "fact_snapshot": "50aceac3e0f8aaaa", "samples": 3}


def test_collect_regrades_and_pools(tmp_path):
    exps = tmp_path / "experiments"
    # Two experiments of the same condition pool; the dry run is excluded.
    _job(exps / "run-a", "j1", CFG, [["x", "PASS"], [None, "x", "x"]])
    _job(exps / "run-b", "j2", {**CFG, "num_ctx": 9999}, [["PASS"]])
    _job(exps / "run-a-dry", "j3", CFG, [["PASS"]])
    _job(exps / "run-c", "j4", {**CFG, "task": "design1", "variant": "crab"}, [["PASS"]])
    data = standings.build(exps, roster.load(), StubGrader())
    conds = data["models"]["qwen3.6-27b"]["conditions"]
    assert len(conds) == 1
    cell = conds[0]["challenges"]["tier1/blue"]
    assert (cell["samples"], cell["passed"], cell["first_passed"]) == (3, 2, 1)
    assert cell["sources"] == ["run-a", "run-b"]
    assert conds[0]["tiers"]["1"]["passed"] == 1
    assert data["skipped_tasks"] == {"design1/crab": 1}


def test_collect_keeps_conditions_apart(tmp_path):
    exps = tmp_path / "experiments"
    _job(exps / "a", "j1", CFG, [["PASS"]])
    _job(exps / "b", "j2", {**CFG, "fact_snapshot": "ffffffffffffffff"}, [["PASS"]])
    _job(exps / "c", "j3", {**CFG, "mode": "one-shot", "facts": "none"}, [["PASS"]])
    data = standings.build(exps, roster.load(), StubGrader())
    assert len(data["models"]["qwen3.6-27b"]["conditions"]) == 3


def test_collect_rejects_a_model_missing_from_the_roster(tmp_path):
    exps = tmp_path / "experiments"
    _job(exps / "a", "j1", {**CFG, "model": "mystery:7b"}, [["PASS"]])
    with pytest.raises(roster.CurriculumError, match="mystery:7b"):
        standings.build(exps, roster.load(), StubGrader())


# ---------------------------------------------------------------- page

def test_page_renders_from_committed_files(tmp_path):
    assert site.main(["--out", str(tmp_path)]) == 0
    page = (tmp_path / "index.html").read_text()
    for m in roster.load().models:
        assert m.name.split(",")[0] in page
    assert "Credits" in page
    for secret in ("api_key", "endpoint", "Authorization", "prompt.txt"):
        assert secret not in page


def test_page_tolerates_a_model_without_standings(tmp_path):
    d = _copy(tmp_path)
    (d / "standings.json").write_text(json.dumps(
        {"generated": "2026-12-07", "toolchain": {"dasm": "x", "racer_check": "x"},
         "tiers": {"1": ["canonical"]}, "models": {}, "skipped_tasks": {}}))
    _append(d / "models.toml", MODEL.format(id="brand-new", run="brand-new", status="candidate"))
    out = tmp_path / "site"
    assert site.main(["--curriculum", str(d), "--out", str(out)]) == 0
    assert "not run" in (out / "index.html").read_text()
