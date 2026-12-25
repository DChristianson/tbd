"""The promote command (tbd.curriculum.promote): it changes one roster entry,
only when the standings and policy support it. No tools and no network."""

import difflib
import json
import shutil
import subprocess
from pathlib import Path

import pytest

from tbd.curriculum import promote, roster, standings
from tbd.paths import CURRICULUM, TASKS

FIXTURE = Path(__file__).parent / "fixtures" / "curriculum"   # frozen: see its README

TIERS = {str(t): v for t, v in sorted(standings.tier_challenges(TASKS).items())}
LAST = max(int(t) for t in TIERS)


def _cells(tier: int, meets: bool) -> dict:
    """Per-challenge results: all passed, or only the canonical one."""
    return {f"tier{tier}/{v}": {"samples": 10, "passed": 10 if meets or v == "canonical" else 0,
                                "first_passed": 0, "sources": []}
            for v in TIERS[str(tier)]}


def _standings(model_id: str, meets: dict[int, bool]) -> dict:
    cond = {"label": "retries (4 attempts), contributed notes abc", "challenges": {}}
    for t, ok in meets.items():
        cond["challenges"].update(_cells(t, ok))
    return {"tiers": TIERS, "models": {model_id: {"conditions": [cond]}}}


POLICY = roster.load(FIXTURE).policy


@pytest.fixture
def cur_dir(tmp_path) -> Path:
    d = tmp_path / "curriculum"
    shutil.copytree(FIXTURE, d)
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
                                    _standings("qwen3.6-27b", {1: True, 2: False}), POLICY)
    assert (change.action, change.status, change.tier) == ("promote", "student", 2)
    after = promote.apply(change, "tbd-kip.99", cur_dir, today="2027-01-02")
    assert sorted(_changed_lines(before, after)) == sorted([
        '-tier = 1', '+tier = 2', '-since = 2026-12-01', '+since = 2027-01-02',
        '-decided_by = "tbd-kip.4"', '+decided_by = "tbd-kip.99"'])
    m = _model(cur_dir, "qwen3.6-27b")
    assert (m.tier, m.status, m.decided_by) == (2, "student", "tbd-kip.99")


def test_promotes_past_every_consecutive_tier_met(cur_dir):
    change = promote.plan_promotion(_model(cur_dir, "qwen3.6-27b"),
                                    _standings("qwen3.6-27b", {1: True, 2: True, 4: True}), POLICY)
    assert change.tier == 3   # tier 3 isn't met, so tier 4 doesn't count
    assert [e["tier"] for e in change.evidence] == [1, 2]


def test_graduates_on_the_last_tier(cur_dir):
    change = promote.plan_promotion(_model(cur_dir, "qwen3.6-27b"),
                                    _standings("qwen3.6-27b", {t: True for t in range(1, LAST + 1)}), POLICY)
    assert (change.action, change.status, change.tier) == ("graduate", "graduated", LAST)


def test_refuses_below_the_bar_and_says_why(cur_dir):
    before = (cur_dir / "models.toml").read_text()
    with pytest.raises(promote.PromoteError, match=r"passed 1 of 9 tier 1 challenges, the bar needs 6"):
        promote.plan_promotion(_model(cur_dir, "qwen3.6-27b"),
                               _standings("qwen3.6-27b", {1: False}), POLICY)
    with pytest.raises(promote.PromoteError, match="no runs on tier 1"):
        promote.plan_promotion(_model(cur_dir, "qwen3.6-27b"), _standings("qwen3.6-27b", {}), POLICY)
    assert (cur_dir / "models.toml").read_text() == before


def test_a_candidate_is_admitted_not_promoted(cur_dir):
    fable = _model(cur_dir, "claude-fable-5.2")
    with pytest.raises(promote.PromoteError, match="admit it first"):
        promote.plan_promotion(fable, _standings(fable.id, {1: True}), POLICY)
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
def test_decided_by_must_name_a_bead_or_pr(cur_dir, ref, capsys):
    change = promote.plan_admission(_model(cur_dir, "claude-fable-5.2"))
    with pytest.raises(promote.PromoteError, match="decided-by"):
        promote.apply(change, ref, cur_dir)
    assert promote.main(["admit", "claude-fable-5.2", "--decided-by", ref,
                         "--curriculum", str(cur_dir)]) == 1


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


def test_bar_follows_todays_policy(cur_dir):
    data = _standings("qwen3.6-27b", {1: True})
    strict = {**POLICY, "promotion": {**POLICY["promotion"], "min_share": 1.0}}
    data["models"]["qwen3.6-27b"]["conditions"][0]["challenges"]["tier1/blue"]["passed"] = 0
    promote.plan_promotion(_model(cur_dir, "qwen3.6-27b"), data, POLICY)
    with pytest.raises(promote.PromoteError, match="the bar needs 9"):
        promote.plan_promotion(_model(cur_dir, "qwen3.6-27b"), data, strict)


def test_pr_is_made_in_a_worktree_from_main(tmp_path):
    before = (CURRICULUM / "models.toml").read_text()
    calls = []

    def run(cmd, cwd=None, check=False):
        calls.append(cmd)
        if cmd[:3] == ["git", "worktree", "add"]:
            wt = Path(cmd[4])
            shutil.copytree(FIXTURE, wt / "curriculum")
            (wt / "tasks").symlink_to(TASKS)
            (wt / "curriculum" / "standings.json").write_text(
                json.dumps(_standings("qwen3.6-27b", {1: True})))
        if cmd[:2] == ["git", "push"]:
            wt = Path([c for c in calls if c[:3] == ["git", "worktree", "add"]][0][4])
            assert 'tier = 2' in (wt / "curriculum" / "models.toml").read_text()

    change = promote.with_pr("promote", "qwen3.6-27b", "tbd-kip.99", repo=tmp_path, run=run)
    assert change.tier == 2
    names = [c[:3] for c in calls]
    assert names[:2] == [["git", "fetch", "origin"], ["git", "worktree", "add"]]
    assert calls[1][-1] == "origin/main"
    assert ["git", "switch", "-c"] in names
    commit = next(c for c in calls if c[:2] == ["git", "commit"])
    assert commit[-2:] == ["--", "curriculum/models.toml"]
    body = next(c for c in calls if c[:2] == ["gh", "pr"])
    assert "| 1 | retries (4 attempts), contributed notes abc | 9 / 9 | 6 | passed |" in \
        body[body.index("--body") + 1]
    assert names[-1] == ["git", "worktree", "remove"]
    assert (CURRICULUM / "models.toml").read_text() == before


def test_a_failed_push_still_removes_the_worktree(tmp_path, capsys, monkeypatch):
    calls = []

    def run(cmd, cwd=None, check=False):
        calls.append(cmd)
        if cmd[:3] == ["git", "worktree", "add"]:
            wt = Path(cmd[4])
            shutil.copytree(FIXTURE, wt / "curriculum")
            (wt / "tasks").symlink_to(TASKS)
            (wt / "curriculum" / "standings.json").write_text(
                json.dumps(_standings("qwen3.6-27b", {1: True})))
        if cmd[:2] == ["git", "push"]:
            raise subprocess.CalledProcessError(1, cmd)

    real = promote.with_pr
    monkeypatch.setattr(promote, "with_pr", lambda *a: real(*a, repo=tmp_path, run=run))
    assert promote.main(["promote", "qwen3.6-27b", "--decided-by", "tbd-kip.99", "--pr"]) == 1
    assert "git push -u failed" in capsys.readouterr().err
    assert calls[-1][:3] == ["git", "worktree", "remove"]


def test_main_end_to_end(cur_dir, capsys):
    (cur_dir / "standings.json").write_text(json.dumps(_standings("qwen3.6-27b", {1: True})))
    assert promote.main(["promote", "qwen3.6-27b", "--decided-by", "tbd-kip.99",
                         "--curriculum", str(cur_dir)]) == 0
    assert "promote Qwen 3.6, 27B to tier 2" in capsys.readouterr().out
    assert _model(cur_dir, "qwen3.6-27b").tier == 2
    assert promote.main(["promote", "qwen3.6-27b", "--decided-by", "tbd-kip.99",
                         "--curriculum", str(cur_dir)]) == 1   # tier 2 has no runs
    assert "no runs on tier 2" in capsys.readouterr().err


def test_recommend_lists_who_would_move_and_changes_nothing(cur_dir, capsys):
    data = _standings("qwen3.6-27b", {1: True})
    data["models"]["claude-fable-5.2"] = _standings("claude-fable-5.2", {1: True})["models"][
        "claude-fable-5.2"]
    data["models"]["claude-sonnet-5.5"] = _standings("claude-sonnet-5.5", {1: False})["models"][
        "claude-sonnet-5.5"]
    (cur_dir / "standings.json").write_text(json.dumps(data))
    before = (cur_dir / "models.toml").read_text()
    recs = promote.recommend(roster.load(cur_dir), data)
    by = {r["model"]: r for r in recs}
    assert set(by) == {"qwen3.6-27b", "claude-fable-5.2"}   # sonnet is below the bar
    assert by["qwen3.6-27b"]["steps"] == ["promote"] and by["qwen3.6-27b"]["to_tier"] == 2
    assert by["claude-fable-5.2"]["steps"] == ["admit", "promote"]
    assert promote.main(["recommend", "--curriculum", str(cur_dir), "--json"]) == 0
    assert {r["model"] for r in json.loads(capsys.readouterr().out)} == set(by)
    assert (cur_dir / "models.toml").read_text() == before


def test_recommend_takes_no_model_or_decision(cur_dir):
    with pytest.raises(SystemExit):
        promote.main(["recommend", "qwen3.6-27b"])
    with pytest.raises(SystemExit):
        promote.main(["promote", "qwen3.6-27b"])   # needs --decided-by
