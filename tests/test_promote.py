"""The promote command (tbd.curriculum.promote): it changes one roster entry,
only when the standings and policy support it. No tools and no network."""

import difflib
import json
import shutil
from pathlib import Path

import pytest

from tbd.curriculum import promote, roster, standings
from tbd.paths import CURRICULUM, TASKS

TIERS = {str(t): v for t, v in sorted(standings.tier_challenges(TASKS).items())}
LAST = max(int(t) for t in TIERS)


def _summary(tier: int, meets: bool) -> dict:
    n = len(TIERS[str(tier)])
    passed = n if meets else 1
    return {"challenges": n, "tried": n, "passed": passed, "all_samples": passed,
            "samples": 10 * n, "samples_passed": 10 * passed, "canonical_passed": True,
            "meets_promotion": meets, "promotion_needs": n - n // 3}


def _standings(model_id: str, meets: dict[int, bool]) -> dict:
    cond = {"label": "retries (4 attempts), contributed notes abc",
            "tiers": {str(t): _summary(t, ok) for t, ok in meets.items()}}
    return {"tiers": TIERS, "models": {model_id: {"conditions": [cond]}}}


@pytest.fixture
def cur_dir(tmp_path) -> Path:
    d = tmp_path / "curriculum"
    shutil.copytree(CURRICULUM, d)
    return d


def _model(d: Path, mid: str) -> roster.Model:
    return roster.load(d).by_id()[mid]


def _changed_lines(before: str, after: str) -> list[str]:
    return [ln for ln in difflib.unified_diff(before.splitlines(), after.splitlines(), n=0,
                                              lineterm="")
            if ln[:1] in "+-" and not ln.startswith(("+++", "---"))]


def test_promotes_one_tier_and_changes_only_four_lines(cur_dir):
    before = (cur_dir / "models.toml").read_text()
    change = promote.plan_promotion(_model(cur_dir, "qwen3.6-27b"),
                                    _standings("qwen3.6-27b", {1: True, 2: False}))
    assert (change.action, change.status, change.tier) == ("promote", "student", 2)
    after = promote.apply(change, "tbd-kip.99", cur_dir, today="2027-01-02")
    assert sorted(_changed_lines(before, after)) == sorted([
        '-tier = 1', '+tier = 2', '-since = 2026-12-01', '+since = 2027-01-02',
        '-decided_by = "tbd-kip.4"', '+decided_by = "tbd-kip.99"'])
    m = _model(cur_dir, "qwen3.6-27b")
    assert (m.tier, m.status, m.decided_by) == (2, "student", "tbd-kip.99")


def test_promotes_past_every_consecutive_tier_met(cur_dir):
    change = promote.plan_promotion(_model(cur_dir, "qwen3.6-27b"),
                                    _standings("qwen3.6-27b", {1: True, 2: True, 4: True}))
    assert change.tier == 3   # tier 3 isn't met, so tier 4 doesn't count
    assert [e["tier"] for e in change.evidence] == [1, 2]


def test_graduates_on_the_last_tier(cur_dir):
    change = promote.plan_promotion(_model(cur_dir, "qwen3.6-27b"),
                                    _standings("qwen3.6-27b", {t: True for t in range(1, LAST + 1)}))
    assert (change.action, change.status, change.tier) == ("graduate", "graduated", LAST)


def test_refuses_below_the_bar_and_says_why(cur_dir):
    before = (cur_dir / "models.toml").read_text()
    with pytest.raises(promote.PromoteError, match=r"passed 1 of 9 tier 1 challenges, the bar needs 6"):
        promote.plan_promotion(_model(cur_dir, "qwen3.6-27b"),
                               _standings("qwen3.6-27b", {1: False}))
    with pytest.raises(promote.PromoteError, match="no runs on tier 1"):
        promote.plan_promotion(_model(cur_dir, "qwen3.6-27b"), _standings("qwen3.6-27b", {}))
    assert (cur_dir / "models.toml").read_text() == before


def test_a_candidate_is_admitted_not_promoted(cur_dir):
    fable = _model(cur_dir, "claude-fable-5.2")
    with pytest.raises(promote.PromoteError, match="admit it first"):
        promote.plan_promotion(fable, _standings(fable.id, {1: True}))
    change = promote.plan_admission(fable)
    promote.apply(change, "PR #200", cur_dir, today="2027-01-02")
    m = _model(cur_dir, fable.id)
    assert (m.status, m.tier, m.decided_by, m.since) == ("student", 1, "PR #200", "2027-01-02")
    with pytest.raises(promote.PromoteError, match="only a candidate"):
        promote.plan_admission(m)


def test_refuses_stale_standings(cur_dir):
    m = _model(cur_dir, "qwen3.6-27b")
    data = _standings(m.id, {1: True})
    promote.check_standings(data, m)
    with pytest.raises(promote.PromoteError, match="regenerate"):
        promote.check_standings({**data, "tiers": {"1": ["canonical"]}}, m)
    with pytest.raises(promote.PromoteError, match="no entry"):
        promote.check_standings({**data, "models": {}}, m)


@pytest.mark.parametrize("ref", ["", "kip 16", "#128", "PR 128", "tbd-kip.16; rm"])
def test_decided_by_must_name_a_bead_or_pr(cur_dir, ref):
    change = promote.plan_admission(_model(cur_dir, "claude-fable-5.2"))
    with pytest.raises(promote.PromoteError, match="decided-by"):
        promote.apply(change, ref, cur_dir)


def test_edit_keeps_comments_and_other_entries():
    text = ('[[model]]\nid = "a"\nstatus = "student"   # why\ntier = 1\nsince = 2026-01-01\n'
            'decided_by = "x-1"\n\n[[model]]\nid = "b"\nstatus = "student"\ntier = 1\n'
            'since = 2026-01-01\ndecided_by = "x-1"\n')
    out = promote.edit_text(text, "a", {"status": "graduated", "tier": 8,
                                        "since": "2027-01-01", "decided_by": "PR #5"})
    assert 'status = "graduated"   # why\n' in out
    assert out.split("[[model]]")[2] == text.split("[[model]]")[2]
    with pytest.raises(promote.PromoteError, match="no entry"):
        promote.edit_text(text, "c", {"tier": 2})


def test_apply_refuses_an_edit_that_would_change_more(cur_dir, monkeypatch):
    change = promote.plan_admission(_model(cur_dir, "claude-fable-5.2"))
    real = promote.edit_text
    monkeypatch.setattr(promote, "edit_text",
                        lambda *a: real(*a).replace('name = "Claude Fable 5.2"', 'name = "Other"'))
    before = (cur_dir / "models.toml").read_text()
    with pytest.raises(promote.PromoteError, match="more than the four fields"):
        promote.apply(change, "tbd-kip.99", cur_dir)
    assert (cur_dir / "models.toml").read_text() == before


def test_open_pr_commits_only_the_roster(cur_dir):
    change = promote.plan_promotion(_model(cur_dir, "qwen3.6-27b"),
                                    _standings("qwen3.6-27b", {1: True}))
    calls = []
    promote.open_pr(change, "tbd-kip.99", run=lambda cmd, **kw: calls.append(cmd), cwd=cur_dir)
    assert calls[0] == ["git", "switch", "-c", "roster/qwen3.6-27b-promote-tier2"]
    assert calls[1] == ["git", "add", "curriculum/models.toml"]
    assert calls[4][:2] == ["gh", "pr"]
    body = calls[4][calls[4].index("--body") + 1]
    assert "| 1 | retries (4 attempts), contributed notes abc | 9 / 9 | 6 | passed |" in body


def test_main_end_to_end(cur_dir, capsys):
    (cur_dir / "standings.json").write_text(json.dumps(_standings("qwen3.6-27b", {1: True})))
    assert promote.main(["promote", "qwen3.6-27b", "--decided-by", "tbd-kip.99",
                         "--curriculum", str(cur_dir)]) == 0
    assert "promote Qwen 3.6, 27B to tier 2" in capsys.readouterr().out
    assert _model(cur_dir, "qwen3.6-27b").tier == 2
    assert promote.main(["promote", "qwen3.6-27b", "--decided-by", "tbd-kip.99",
                         "--curriculum", str(cur_dir)]) == 1   # tier 2 has no runs
    assert "no runs on tier 2" in capsys.readouterr().err
