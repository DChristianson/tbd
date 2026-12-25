"""The ladder (tbd.curriculum.ladder): a restartable workflow with a gate for
every paid run. The runner, the standings, the gate store and the PRs are
fakes: nothing is sent, graded or pushed."""

import json
import shutil
from pathlib import Path

import pytest
import yaml

from tbd.curriculum import ladder, promote, roster, standings
from tbd.paths import TASKS

FIXTURE = Path(__file__).parent / "fixtures" / "curriculum"   # frozen: see its README

TIERS = {str(t): v for t, v in sorted(standings.tier_challenges(TASKS).items())}


class FakeBeads:
    def __init__(self):
        self.created, self.decided = [], []

    def create(self, title, description):
        gid = f"g-{len(self.created) + 1}"
        self.created.append((gid, title, description))
        return gid

    def describe(self, gate, description):
        i = next(i for i, c in enumerate(self.created) if c[0] == gate)
        self.created[i] = (gate, self.created[i][1], description)

    def decide(self, gate, text):
        self.decided.append((gate, text))


class Fake:
    """A world whose runs finish at once and whose results we choose."""

    def __init__(self, tmp: Path, passes: dict[str, set[int]]):
        self.root = tmp / "repo"
        shutil.copytree(FIXTURE, self.root / "curriculum")
        (self.root / "tasks").symlink_to(TASKS)
        (self.root / "experiments.d").mkdir()
        self.experiments = tmp / "experiments"
        self.experiments.mkdir()
        self.passes = passes           # {model: tiers its tier runs pass}
        self.met = {m: set() for m in passes}   # tiers met in the standings so far
        self.runs, self.prs, self.said = [], [], []
        self.fail_runs = False
        self.no_reply = False      # the next runs save no reply (a server error)
        self.stuck = False         # the next runs leave a job failed
        self.budgets = []
        self.beads = FakeBeads()
        self.world = ladder.World(root=self.root, experiments=self.experiments, beads=self.beads,
                                  run_experiment=self.run, build_standings=self.build,
                                  standings_pr=self.standings_pr, roster_pr=self.roster_pr,
                                  say=self.said.append)

    def run(self, definition: Path, budget=None) -> int:
        self.runs.append(definition.name)
        self.budgets.append(budget)
        if self.fail_runs:
            return 1
        d = yaml.safe_load(definition.read_text())
        exp = self.experiments / d["experiment"]
        job = "job-0"
        att = exp / "jobs" / job / "sample-00" / "attempt-1"
        att.mkdir(parents=True, exist_ok=True)
        if not self.no_reply:
            (att / "response.md").write_text("ORG $F000\n  sei\n")
        (exp / "jobs" / job / "attempts.jsonl").write_text(
            json.dumps({"sample": 0, "attempt_no": 1, "grade": {"category": "pass"},
                        "cost_usd": 0.5}) + "\n")
        status = "failed" if self.stuck else "completed"
        (exp / "jobs" / job / "metrics.json").write_text(json.dumps({"status": status}))
        (exp / "jobs.json").write_text(json.dumps([{"job_id": job}]))
        if "-dry" not in definition.name:
            model = d["models"][0]["roster"]
            tier = int(d["tasks"][0]["id"].removeprefix("tier"))
            if tier in self.passes[model]:
                self.met[model].add(tier)
        return 0

    def build(self) -> dict:
        models = {}
        for m, tiers in self.met.items():
            cells = {}
            for t in tiers:
                cells.update({f"tier{t}/{v}": {"samples": 10, "passed": 10} for v in TIERS[str(t)]})
            models[m] = {"conditions": [{"label": "retries (4 attempts), contributed notes x",
                                         "challenges": cells}]}
        return {"tiers": TIERS, "models": models}

    def standings_pr(self):
        self.prs.append(("standings",))
        return "https://example/pr/1"

    def roster_pr(self, action, mid):
        if getattr(self, "main_behind", False):
            raise promote.PromoteError(f"{mid} doesn't meet the promotion bar on tier 1")
        self.prs.append((action, mid))
        m = roster.load(self.root / "curriculum").by_id()[mid]
        return promote.Change(m, action, "student", m.tier + (action == "promote"), [])

    def main(self, *argv, ask=lambda _: ""):
        return ladder.main(list(argv), world=self.world, ask=ask)

    def ladder(self):
        return ladder.Ladder(self.world)

    def log(self, kind=None):
        return [e for e in ladder.Log(self.experiments).events()
                if kind is None or e["event"] == kind]


def phrase_of(fake: Fake, gate: str) -> str:
    g = fake.ladder().gates()[gate]
    return ladder.confirmation(g["model"], g["tier"], g["budget_usd"])


def test_a_model_climbs_with_a_gate_before_each_paid_run(tmp_path):
    f = Fake(tmp_path, {"qwen3.6-27b": {1}})
    assert f.main("next", "qwen3.6-27b", "--cap", "50") == 0
    # Definitions written, dry request sent, gate filed; nothing paid beyond the dry run.
    assert [r for r in f.runs] == [f"curriculum-qwen3.6-27b-tier1-{ladder.now()[:10]}-dry.yaml"]
    gid, title, text = f.beads.created[0]
    assert title.startswith("Ladder gate: run tier 1 for qwen3.6-27b, up to $20.00")
    assert "Closing this bead does not approve it." in text
    assert f"ladder approve {gid}" in text and "<gate>" not in text
    assert "Settings: facts ['contributed']" in text
    assert "Grader: pass" in text and "| ORG $F000" in text
    assert "waiting on you" in f.said[-1]

    # A wrong phrase leaves the gate open; the right one approves it.
    assert f.main("approve", gid, ask=lambda _: "yes") == 0
    assert not f.log("approve") and "left open" in f.said[-1]
    assert f.main("approve", gid, ask=lambda _: phrase_of(f, gid)) == 0
    assert f.beads.decided == [(gid, f"approved: {phrase_of(f, gid)}")]

    # Without --wait the approved run doesn't start; with it, it runs, the
    # standings PR and the promotion PR follow, and tier 2 waits at a new gate.
    f.main("next")
    assert len(f.runs) == 1
    f.main("next", "--wait")
    assert f.runs[1].startswith("curriculum-qwen3.6-27b-tier1-") and \
        not f.runs[1].endswith("-dry.yaml")
    assert ("standings",) in f.prs and ("promote", "qwen3.6-27b") in f.prs
    assert f.runs[2].startswith("curriculum-qwen3.6-27b-tier2-") and f.runs[2].endswith("-dry.yaml")
    assert len(f.beads.created) == 2 and "tier 2" in f.beads.created[1][1]


def test_a_model_that_already_meets_tier_1_starts_at_tier_2(tmp_path):
    f = Fake(tmp_path, {"claude-opus-5.5": set(), "claude-fable-5.2": set()})
    f.met = {"claude-opus-5.5": {1}, "claude-fable-5.2": {1}}
    f.main("next", "claude-opus-5.5", "claude-fable-5.2", "--cap", "40")
    assert ("promote", "claude-opus-5.5") in f.prs      # a student: promotion PR
    assert ("admit", "claude-fable-5.2") in f.prs       # a candidate: admission first
    assert all("-tier2-" in r for r in f.runs)
    f.main("next")
    assert f.prs.count(("promote", "claude-opus-5.5")) == 1   # never twice


def test_closing_the_bead_is_not_an_approval(tmp_path):
    f = Fake(tmp_path, {"qwen3.6-27b": {1}})
    f.main("next", "qwen3.6-27b", "--cap", "50")
    f.beads.decided.append(("g-1", "closed by hand"))   # what bd close would do
    f.main("next", "--wait")
    assert len(f.runs) == 1   # only the dry run


def test_a_changed_definition_voids_the_gate(tmp_path, capsys):
    f = Fake(tmp_path, {"qwen3.6-27b": {1}})
    f.main("next", "qwen3.6-27b", "--cap", "50")
    run = next(p for p in (f.root / "experiments.d").iterdir() if not p.name.endswith("-dry.yaml"))
    run.write_text(run.read_text().replace("samples: 10", "samples: 20"))
    assert f.main("approve", "g-1", ask=lambda _: phrase_of(f, "g-1")) == 1
    assert "has since changed" in capsys.readouterr().err
    f.main("next")
    assert len(f.beads.created) == 2   # a new gate for the new definition


def test_reject_stops_the_model(tmp_path):
    f = Fake(tmp_path, {"qwen3.6-27b": {1}})
    f.main("next", "qwen3.6-27b", "--cap", "50")
    assert f.main("reject", "g-1", "--reason", "reply looked wrong") == 0
    f.main("next", "--wait")
    assert len(f.runs) == 1 and "rejected (reply looked wrong)" in f.said[-1]


def test_bar_not_met_stops_the_model(tmp_path):
    f = Fake(tmp_path, {"qwen3.6-27b": set()})
    f.main("next", "qwen3.6-27b", "--cap", "50")
    f.main("approve", "g-1", ask=lambda _: phrase_of(f, "g-1"))
    f.main("next", "--wait")
    assert "run finished, and the bar isn't met" in f.said[-1]
    assert ("promote", "qwen3.6-27b") not in f.prs and ("standings",) in f.prs


def test_a_failing_run_is_tried_once_per_invocation(tmp_path):
    f = Fake(tmp_path, {"qwen3.6-27b": {1}})
    f.fail_runs = True
    f.main("next", "qwen3.6-27b", "--cap", "50")
    assert len(f.runs) == 1 and "send the dry request" in f.said[-1]


def test_cap_stops_the_model_and_limits_the_next_tier(tmp_path):
    f = Fake(tmp_path, {"qwen3.6-27b": {1}})
    f.main("next", "qwen3.6-27b", "--cap", "20.5")
    f.main("approve", "g-1", ask=lambda _: phrase_of(f, "g-1"))
    f.main("next", "--wait")
    # Spent $1.00 (dry and run); tier 2's run gets what's left, $19.50, not $20.
    tier2 = next(p for p in (f.root / "experiments.d").glob("*tier2*") if "-dry" not in p.name)
    assert yaml.safe_load(tier2.read_text())["budget_usd"] == 19.5
    f.main("next", "qwen3.6-27b", "--cap", "1")
    assert "stopped: spent $1.50 of its $1.00 cap" in f.said[-1]
    assert f.budgets[1] == 20.0


def test_a_finished_run_gets_its_standings_pr_on_the_next_invocation(tmp_path):
    f = Fake(tmp_path, {"qwen3.6-27b": {1}})
    f.main("next", "qwen3.6-27b", "--cap", "50")
    f.main("approve", "g-1", ask=lambda _: phrase_of(f, "g-1"))
    run = next(p for p in (f.root / "experiments.d").iterdir() if not p.name.endswith("-dry.yaml"))
    f.run(run)                      # finished, but the ladder was killed before the PR
    f.main("next")
    assert ("standings",) in f.prs


def test_status_lists_gates_waiting_on_you(tmp_path):
    f = Fake(tmp_path, {"qwen3.6-27b": {1}})
    assert f.main("status") == 0 and "No model is on the ladder" in f.said[-1]
    f.main("next", "qwen3.6-27b", "--cap", "50")
    f.main("status")
    assert "ladder approve g-1" in f.said[-1]


def test_enrolling_needs_a_cap_and_a_roster_model(tmp_path, capsys):
    f = Fake(tmp_path, {"qwen3.6-27b": {1}})
    assert f.main("next", "qwen3.6-27b") == 1
    assert f.main("next", "nope", "--cap", "5") == 1
    assert "needs --cap" in capsys.readouterr().err


def test_one_ladder_at_a_time(tmp_path):
    f = Fake(tmp_path, {"qwen3.6-27b": {1}})
    log = ladder.Log(f.experiments)
    with log.locked():
        with pytest.raises(ladder.LadderError, match="another ladder"):
            with ladder.Log(f.experiments).locked():
                pass


def test_experiment_status_follows_the_runner(tmp_path):
    exp = tmp_path / "e"
    assert ladder.experiment_status(exp) == "not-started"
    (exp / "jobs" / "a").mkdir(parents=True)
    (exp / "jobs.json").write_text(json.dumps([{"job_id": "a"}, {"job_id": "b"}]))

    def status(s):
        (exp / "jobs" / "a" / "metrics.json").write_text(json.dumps({"status": s}))

    status("completed")
    assert ladder.experiment_status(exp, 5.0) == "resumable"     # b never started
    import os
    import socket
    (exp / "jobs" / "a" / "metrics.json").write_text(json.dumps(
        {"status": "running", "pid": os.getpid(), "host": socket.gethostname(),
         "updated_at": ladder.now()}))
    assert ladder.experiment_status(exp, 5.0) == "running"
    status("running")            # no heartbeat or pid: its process is gone
    assert ladder.experiment_status(exp, 5.0) == "resumable"
    status("stopped")
    assert ladder.experiment_status(exp, 5.0) == "capped"        # b won't start now
    (exp / "jobs" / "b").mkdir()
    (exp / "jobs" / "b" / "metrics.json").write_text(json.dumps({"status": "completed"}))
    status("interrupted")
    assert ladder.experiment_status(exp, 5.0) == "ended"         # never rerun
    status("completed")
    assert ladder.experiment_status(exp, 5.0) == "finished"


def test_a_run_with_a_failed_job_ends_and_still_counts(tmp_path):
    f = Fake(tmp_path, {"qwen3.6-27b": set()})
    f.main("next", "qwen3.6-27b", "--cap", "50")
    f.main("approve", "g-1", ask=lambda _: phrase_of(f, "g-1"))
    f.stuck = True
    f.main("next", "--wait")
    assert "ended with jobs that failed" in f.said[-1]
    assert ("standings",) in f.prs
    f.main("next", "--wait")
    assert len(f.runs) == 2          # never started again


def test_a_dry_request_without_a_reply_waits_for_a_retry(tmp_path):
    f = Fake(tmp_path, {"qwen3.6-27b": {1}})
    f.no_reply = True
    f.main("next", "qwen3.6-27b", "--cap", "50")
    assert not f.beads.created and "got no reply" in f.said[-1]
    f.main("next")
    assert len(f.runs) == 1          # not resent on its own
    f.no_reply = False
    assert f.main("retry", "qwen3.6-27b") == 0
    f.main("next")
    assert f.runs[-1].endswith("-dry-2.yaml") and len(f.beads.created) == 1


def test_lowering_the_cap_lowers_an_approved_run(tmp_path):
    f = Fake(tmp_path, {"qwen3.6-27b": {1}})
    f.main("next", "qwen3.6-27b", "--cap", "50")
    f.main("approve", "g-1", ask=lambda _: phrase_of(f, "g-1"))
    f.main("next", "qwen3.6-27b", "--cap", "5", "--wait")
    assert f.budgets[1] == 4.5       # $5 less the $0.50 dry request, not $20


def test_a_gate_can_be_approved_while_a_ladder_runs(tmp_path):
    f = Fake(tmp_path, {"qwen3.6-27b": {1}})
    f.main("next", "qwen3.6-27b", "--cap", "50")
    with ladder.Log(f.experiments).locked():
        assert f.main("approve", "g-1", ask=lambda _: phrase_of(f, "g-1")) == 0
    assert f.log("approve")


def test_a_promotion_pr_waits_for_mains_standings(tmp_path):
    f = Fake(tmp_path, {"claude-opus-5.5": set()})
    f.met = {"claude-opus-5.5": {1}}
    f.main_behind = True
    f.main("next", "claude-opus-5.5", "--cap", "40")
    assert any("waits until main's standings support it" in m for m in f.said)
    f.main_behind = False
    f.main("next")
    assert ("promote", "claude-opus-5.5") in f.prs


def test_standings_pr_is_made_from_main_and_reuses_an_open_pr(tmp_path, monkeypatch):
    f = Fake(tmp_path, {"qwen3.6-27b": {1}})
    data = f.build()
    monkeypatch.setattr(ladder, "build_standings", lambda world, root=None: data)
    monkeypatch.setattr(standings, "render_markdown", lambda d, cur: "# Standings\n")
    calls, open_url = [], {"value": ""}

    class Out:
        def __init__(self, stdout=""):
            self.stdout = stdout

    def run(cmd, cwd=None, check=False, capture_output=False, text=False):
        calls.append(cmd)
        if cmd[:3] == ["git", "worktree", "add"]:
            shutil.copytree(FIXTURE, Path(cmd[4]) / "curriculum")
        if cmd[:3] == ["git", "status", "--porcelain"]:
            return Out(" M curriculum/standings.json")
        if cmd[:3] == ["gh", "pr", "list"]:
            return Out(open_url["value"])
        if cmd[:3] == ["gh", "pr", "create"]:
            return Out("https://example/pr/9")
        return Out()

    assert ladder.open_standings_pr(f.world, run=run) == "https://example/pr/9"
    assert calls[1][-1] == "origin/main"
    commit = next(c for c in calls if c[:2] == ["git", "commit"])
    assert commit[-3:] == ["--", "curriculum/standings.json", "curriculum/standings.md"]
    assert calls[-1][:3] == ["git", "worktree", "remove"]
    calls.clear()
    open_url["value"] = "https://example/pr/9"
    assert ladder.open_standings_pr(f.world, run=run) == "https://example/pr/9"
    assert not any(c[:3] == ["gh", "pr", "create"] for c in calls)   # pushed to the open PR


def test_a_route_change_voids_an_approval(tmp_path):
    f = Fake(tmp_path, {"qwen3.6-27b": {1}})
    f.main("next", "qwen3.6-27b", "--cap", "50")
    f.main("approve", "g-1", ask=lambda _: phrase_of(f, "g-1"))
    toml = f.root / "curriculum" / "models.toml"
    toml.write_text(toml.read_text().replace(
        'run = { provider = "ollama", model = "qwen3.6:27b" }',
        'run = { provider = "runpod", model = "qwen3.6:27b" }'))
    f.main("next", "--wait")
    assert len(f.runs) == 1 and len(f.beads.created) == 2   # a new gate, no run


def test_a_resumed_run_keeps_what_it_already_spent(tmp_path):
    f = Fake(tmp_path, {"qwen3.6-27b": {1}})
    f.main("next", "qwen3.6-27b", "--cap", "30")
    lad = f.ladder()
    pos = lad.position("qwen3.6-27b", 30)
    run = pos.run_file
    exp = lad.exp_dir(run)
    (exp / "jobs" / "j").mkdir(parents=True)
    (exp / "jobs" / "j" / "attempts.jsonl").write_text(json.dumps({"cost_usd": 16.0}) + "\n")
    pos = lad.position("qwen3.6-27b", 30)
    # $16.50 spent of $30 ($0.50 dry); the run may still reach its $20, not $13.50.
    assert lad.run_budget(pos, run) == 20.0


def test_dry_requests_respect_the_cap(tmp_path):
    f = Fake(tmp_path, {"qwen3.6-27b": {1}})
    f.fail_runs = True
    f.main("next", "qwen3.6-27b", "--cap", "40")
    f.fail_runs = False
    f.main("next", "qwen3.6-27b", "--cap", "0.25")
    assert f.budgets[-1] == 0.25


def test_cap_without_models_is_an_error(tmp_path, capsys):
    f = Fake(tmp_path, {"qwen3.6-27b": {1}})
    assert f.main("next", "--cap", "5") == 1
    assert "applies to the models named" in capsys.readouterr().err


def test_a_torn_log_line_doesnt_swallow_the_next_event(tmp_path):
    log = ladder.Log(tmp_path)
    log.add(event="enrol", model="a", cap=1)
    with open(log.path, "a") as fh:
        fh.write('{"event": "enr')          # a crash mid-write
    log.add(event="enrol", model="b", cap=2)
    assert log.enrolled() == {"a": 1.0, "b": 2.0}


def test_the_first_decision_stands(tmp_path, capsys):
    f = Fake(tmp_path, {"qwen3.6-27b": {1}})
    f.main("next", "qwen3.6-27b", "--cap", "50")
    phrase = phrase_of(f, "g-1")

    def ask(_):
        f.main("reject", "g-1", "--reason", "decided elsewhere")   # while you read it
        return phrase

    assert f.main("approve", "g-1", ask=ask) == 1
    assert "decided while you were reading it" in capsys.readouterr().err
    assert not f.log("approve")
