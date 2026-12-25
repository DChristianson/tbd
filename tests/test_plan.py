"""The run-definition generator (tbd.curriculum.plan): every setting comes
from the roster and policy, and the runner accepts what it writes. No tools
and no network."""

import json
import shutil
from pathlib import Path

import pytest
import yaml

from tbd.curriculum import plan, roster, standings
from tbd.eval import experiment
from tbd.paths import TASKS

FIXTURE = Path(__file__).parent / "fixtures" / "curriculum"   # frozen: see its README

TIER1 = standings.tier_challenges(TASKS)[1]
DAY = "2027-01-02"


@pytest.fixture
def cur():
    return roster.load(FIXTURE)


def _standings(model_id: str, cells: dict[str, tuple[int, int]], cond: dict) -> dict:
    return {"tiers": {str(t): v for t, v in sorted(standings.tier_challenges(TASKS).items())},
            "models": {model_id: {"conditions": [{
                **cond, "challenges": {f"tier1/{v}": {"samples": n, "passed": p}
                                       for v, (n, p) in cells.items()}}]}}}


def test_settings_come_from_policy_and_roster(cur):
    d = plan.definition(cur, "claude-opus-5.5", 2, day=DAY)
    p = cur.policy
    assert d["experiment"] == f"curriculum-claude-opus-5.5-tier2-{DAY}"
    assert d["models"] == [{"roster": "claude-opus-5.5"}]
    assert d["tasks"] == [{"id": "tier2", "variants": "all"}]
    assert (d["samples"], d["retries"]) == (p["training"]["samples"], p["training"]["retries"])
    assert (d["facts"], d["modes"]) == ([p["plan"]["facts"]], [p["plan"]["mode"]])
    assert d["max_tokens"] == p["plan"]["provider"]["anthropic"]["max_tokens"]
    assert d["budget_usd"] == p["budget"]["per_run_usd"]
    jobs = experiment.expand(d)
    assert len(jobs) == len(standings.tier_challenges(TASKS)[2])


def test_model_settings_are_laid_over_the_provider(cur):
    qwen = plan.definition(cur, "qwen3.6-27b", 1, day=DAY)
    small = plan.definition(cur, "qwen2.5-coder-7b", 1, day=DAY)
    assert (qwen["num_ctx"], qwen["max_tokens"]) == (20480, 16384)
    assert (small["num_ctx"], small["max_tokens"]) == (8192, 4096)


def test_same_model_and_tier_give_the_same_definition(cur):
    assert plan.definition(cur, "claude-haiku-5.5", 1, day=DAY) == \
        plan.definition(roster.load(FIXTURE), "claude-haiku-5.5", 1, day=DAY)


def test_dry_run_is_one_canonical_sample(cur):
    d = plan.definition(cur, "claude-haiku-5.5", 1, dry=True, day=DAY,
                        variants=["split-lr"])
    assert d["experiment"].endswith("-dry")
    assert d["samples"] == 1 and d["tasks"] == [{"id": "tier1", "variants": ["canonical"]}]
    assert d["retries"] == 0   # exactly one request
    assert len(experiment.expand(d)) == 1
    assert standings.excluded(d["experiment"], cur.policy["standings"]["exclude_experiments"])


def test_via_and_budget_override(cur):
    d = plan.definition(cur, "claude-haiku-5.5", 1, via="openrouter", budget_usd=5, day=DAY)
    assert d["models"] == [{"roster": "claude-haiku-5.5", "via": "openrouter"}]
    assert d["budget_usd"] == 5.0
    assert "effort" not in d   # openai-compat's settings, not anthropic's


def test_rejects_unknown_model_and_tier(cur):
    with pytest.raises(plan.PlanError, match="no model"):
        plan.definition(cur, "nope", 1)
    with pytest.raises(plan.PlanError, match="tier 9"):
        plan.definition(cur, "claude-haiku-5.5", 9)


def test_unpassed_keeps_challenges_short_of_every_sample(cur):
    cond = plan.condition(cur.policy)
    cells = {v: (10, 10) for v in TIER1}
    cells["split-lr"] = (10, 2)
    cells["blue"] = (5, 5)        # every sample, but fewer than a full run
    data = _standings("m", cells, cond)
    assert plan.unpassed(data, "m", 1, cur.policy) == ["blue", "split-lr"]


def test_unpassed_ignores_other_conditions(cur):
    other = {**plan.condition(cur.policy), "fact_snapshot": "000000000000"}
    data = _standings("m", {v: (10, 10) for v in TIER1}, other)
    assert plan.unpassed(data, "m", 1, cur.policy) == TIER1


def test_unpassed_refuses_stale_standings(cur):
    data = _standings("m", {}, plan.condition(cur.policy))
    data["tiers"]["1"] = ["canonical"]
    with pytest.raises(plan.PlanError, match="regenerate"):
        plan.unpassed(data, "m", 1, cur.policy)


def test_main_writes_both_files_and_never_overwrites(tmp_path, capsys):
    out = tmp_path / "defs"
    args = ["claude-haiku-5.5", "--tier", "1", "--out", str(out)]
    assert plan.main(args) == 0
    run_file, dry_file = sorted(out.iterdir(), key=lambda p: p.name.endswith("-dry.yaml"))
    assert dry_file.name == run_file.name.replace(".yaml", "-dry.yaml")
    assert yaml.safe_load(run_file.read_text())["samples"] == 10
    assert yaml.safe_load(dry_file.read_text())["samples"] == 1
    assert plan.main(args) == 1
    assert "never overwritten" in capsys.readouterr().err


def test_main_unpassed_with_nothing_left(tmp_path, capsys):
    d = tmp_path / "curriculum"
    shutil.copytree(FIXTURE, d)
    cur = roster.load(d)
    data = _standings("claude-haiku-5.5", {v: (10, 10) for v in TIER1}, plan.condition(cur.policy))
    (d / "standings.json").write_text(json.dumps(data))
    assert plan.main(["claude-haiku-5.5", "--tier", "1", "--unpassed", "--curriculum", str(d),
                      "--out", str(tmp_path / "defs")]) == 1
    assert "nothing to run" in capsys.readouterr().err
    assert not (tmp_path / "defs").exists()


def test_policy_rejects_plan_settings_for_an_unknown_model(tmp_path):
    d = tmp_path / "curriculum"
    shutil.copytree(FIXTURE, d)
    (d / "policy.toml").write_text((d / "policy.toml").read_text()
                                   + '\n[plan.model."not-a-model"]\nmax_tokens = 1\n')
    with pytest.raises(roster.CurriculumError, match="not in the roster"):
        roster.load(d)


def test_main_rejects_a_tier_without_challenges(capsys):
    assert plan.main(["claude-haiku-5.5", "--tier", "9", "--unpassed"]) == 1
    assert "no challenges" in capsys.readouterr().err
