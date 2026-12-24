"""The ladder: take models up the technical tiers, stopping at a gate for you.

    python -m tbd.curriculum.ladder status
    python -m tbd.curriculum.ladder next [<roster-id> ... --cap <dollars>] [--wait]
    python -m tbd.curriculum.ladder approve <gate>
    python -m tbd.curriculum.ladder reject <gate> --reason "..."

The ladder holds no state of its own. Each time it's invoked, it reads the
roster, the saved runs, the standings computed from them and its own log of
gates and decisions. It works out each model's next step, does the steps a
machine can do, files a gate for each step that needs a person, and exits.
Stopping it at any point, even mid-run, loses nothing: every run is an
ordinary experiment folder, which the runner resumes.

A model's ladder starts at the lowest tier it hasn't met in the standings,
not at its roster tier. For that tier:

    no definition         write the run and dry-run definitions (tbd.curriculum.plan)
    dry run not sent      send the one dry request
    dry run back          file a spending gate, and wait for you
    gate approved         run the tier, or resume it (only with --wait)
    run finished          regenerate the standings, open or update the standings
                          PR, and check the bar
    bar met               open the promotion or admission PR (tbd.curriculum.promote),
                          and go on to the next tier
    bar not met, last tier, cap reached, gate rejected: the model's ladder stops

Gates (curriculum/README.md, "The ladder"):

1. A spending gate approves one paid run: run tier N for model X, up to $C. It
   is a bead with the human label, so `bd human list` shows it. Closing the
   bead does not approve it: `ladder approve <gate>` prints the whole gate and
   asks you to type its confirmation phrase. The approval is recorded on the
   bead and in experiments/_ladder/log.jsonl, bound to a fingerprint of the
   run's definition. If the definition changes, the approval no longer counts
   and a new gate is filed.
2. Roster and standings changes are pull requests; merging one is the
   approval. The ladder never edits the roster on main.

Every event the ladder records goes to experiments/_ladder/log.jsonl, which is
only ever appended to. The folder's name starts with "_", so the standings
leave it out.
"""

from __future__ import annotations

import argparse
import fcntl
import hashlib
import json
import subprocess
import sys
import tempfile
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

import yaml

from tbd.curriculum import plan, promote, roster, standings
from tbd.eval import spend
from tbd.paths import EXPERIMENTS, ROOT

# The bead that records the ladder's rule; a promotion PR names it as
# decided_by, and merging the PR is the person's decision.
LADDER_BEAD = "tbd-kip.13"
STANDINGS_BRANCH = "ladder/standings"
FINISHED = ("completed", "stopped")


def now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# ---------------------------------------------------------------- the log

class Log:
    """experiments/_ladder/log.jsonl: every enrolment, gate, decision and PR."""

    def __init__(self, experiments: Path):
        self.dir = experiments / "_ladder"
        self.path = self.dir / "log.jsonl"

    def events(self) -> list[dict]:
        if not self.path.exists():
            return []
        out = []
        for line in self.path.read_text().splitlines():
            try:
                out.append(json.loads(line))
            except json.JSONDecodeError:
                continue
        return out

    def add(self, **event) -> dict:
        self.dir.mkdir(parents=True, exist_ok=True)
        event = {"at": now(), **event}
        with open(self.path, "a") as f:
            f.write(json.dumps(event, sort_keys=True) + "\n")
        return event

    @contextmanager
    def locked(self):
        """One ladder at a time, so two never start the same run."""
        self.dir.mkdir(parents=True, exist_ok=True)
        with open(self.dir / ".lock", "w") as f:
            try:
                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise LadderError("another ladder is running (experiments/_ladder/.lock)") from None
            yield

    def enrolled(self) -> dict[str, float]:
        """{model: cap} for every model on the ladder, the latest cap winning."""
        out = {}
        for e in self.events():
            if e.get("event") == "enrol":
                out[e["model"]] = float(e["cap"])
        return out


class LadderError(roster.CurriculumError):
    """The ladder can't do what was asked."""


# ---------------------------------------------------------------- outside the ladder

class Beads:
    """The gate store: one bead per spending gate, through the bd command."""

    def __init__(self, run=subprocess.run, cwd: Path = ROOT):
        self.run, self.cwd = run, cwd

    def _bd(self, *args) -> str:
        return self.run(["bd", *args], cwd=self.cwd, capture_output=True, text=True,
                        check=True).stdout.strip()

    def create(self, title: str, description: str) -> str:
        return self._bd("create", "--type", "task", "--priority", "1",
                        "--labels", "human,curriculum,ladder-gate", "--title", title,
                        "--description", description, "--silent")

    def decide(self, gate: str, text: str) -> None:
        self._bd("comments", "add", gate, text)
        self._bd("close", gate, "--reason", text)


@dataclass
class World:
    """Everything the ladder touches outside its log, so tests can replace it."""
    root: Path = ROOT                       # a checkout: curriculum/, tasks/, experiments.d/
    experiments: Path = EXPERIMENTS
    beads: Beads = field(default_factory=Beads)
    # Runs an experiment definition to the end (or its cap); returns the exit code.
    run_experiment: Callable[[Path], int] | None = None
    # The standings over every saved run, as tbd.curriculum.standings builds them.
    build_standings: Callable[[], dict] | None = None
    # Opens or updates the standings PR; returns its URL, or None when unchanged.
    standings_pr: Callable[[], str | None] | None = None
    # Opens a promote or admit PR; returns the Change it made.
    roster_pr: Callable[[str, str], promote.Change] | None = None
    say: Callable[[str], None] = print

    @property
    def curriculum(self) -> Path:
        return self.root / "curriculum"

    @property
    def definitions(self) -> Path:
        return self.root / "experiments.d"


def run_experiment(world: World, definition: Path) -> int:
    return subprocess.run([sys.executable, "-m", "tbd.eval.experiment", str(definition),
                           "--out", str(world.experiments)], cwd=world.root).returncode


def build_standings(world: World, root: Path | None = None) -> dict:
    root = root or world.root
    cur = roster.load(root / "curriculum")
    grader = standings.Grader(world.experiments / "_curriculum" / "grade-cache.json",
                              root / "tasks")
    data = standings.build(world.experiments, cur, grader, root / "tasks")
    if grader.errors:
        raise LadderError(f"the checker failed on {len(grader.errors)} program(s); "
                          "standings not computed (python -m tbd.curriculum.standings retries them)")
    return data


def open_standings_pr(world: World, run=subprocess.run) -> str | None:
    """Regenerate the standings on origin/main's files in a temporary worktree
    and push them to the standings branch; open its PR if none is open."""
    repo = world.root
    run(["git", "fetch", "origin", "main"], cwd=repo, check=True)
    with tempfile.TemporaryDirectory() as tmp:
        wt = Path(tmp) / "wt"
        run(["git", "worktree", "add", "--detach", str(wt), "origin/main"], cwd=repo, check=True)
        try:
            data = build_standings(world, wt)
            cur = roster.load(wt / "curriculum")
            (wt / "curriculum" / "standings.json").write_text(json.dumps(data, indent=1) + "\n")
            (wt / "curriculum" / "standings.md").write_text(standings.render_markdown(data, cur))
            files = ["curriculum/standings.json", "curriculum/standings.md"]
            changed = run(["git", "status", "--porcelain", "--", *files], cwd=wt,
                          capture_output=True, text=True, check=True).stdout.strip()
            if not changed:
                return None
            run(["git", "switch", "-C", STANDINGS_BRANCH], cwd=wt, check=True)
            run(["git", "commit", "-m", "Standings: regenerated by the ladder", "--", *files],
                cwd=wt, check=True)
            run(["git", "push", "--force", "-u", "origin", STANDINGS_BRANCH], cwd=wt, check=True)
            url = run(["gh", "pr", "list", "--head", STANDINGS_BRANCH, "--state", "open",
                       "--json", "url", "--jq", ".[0].url"], cwd=wt, capture_output=True,
                      text=True, check=True).stdout.strip()
            if not url:
                url = run(["gh", "pr", "create", "--base", "main", "--head", STANDINGS_BRANCH,
                           "--title", "Standings: new ladder results",
                           "--body", STANDINGS_BODY], cwd=wt, capture_output=True, text=True,
                          check=True).stdout.strip().splitlines()[-1]
            return url
        finally:
            run(["git", "worktree", "remove", "--force", str(wt)], cwd=repo, check=False)


STANDINGS_BODY = """The ladder (`python -m tbd.curriculum.ladder`) finished one or more tier runs, \
so it regenerated `curriculum/standings.json` and `standings.md` from every saved run with \
`tbd.curriculum.standings`. Merging this PR publishes the new results on the leaderboard. \
The ladder pushes later results to this same branch while the PR is open.

🤖 Generated with [Claude Code](https://claude.com/claude-code)
"""


def default_world() -> World:
    w = World()
    w.run_experiment = lambda d: run_experiment(w, d)
    w.build_standings = lambda: build_standings(w)
    w.standings_pr = lambda: open_standings_pr(w)
    w.roster_pr = lambda action, mid: promote.with_pr(action, mid, LADDER_BEAD, repo=w.root)
    return w


# ---------------------------------------------------------------- a model's position

def met(data: dict, model_id: str, tier: int, policy: dict) -> bool:
    conds = data.get("models", {}).get(model_id, {}).get("conditions", [])
    return any(c["tiers"][str(tier)]["meets_promotion"]
               for c in promote.summaries(conds, tier, data, policy))


def first_unmet(data: dict, model_id: str, policy: dict) -> int | None:
    """The lowest tier the model hasn't met; None when it has met them all."""
    for t in sorted(int(k) for k in data["tiers"]):
        if not met(data, model_id, t, policy):
            return t
    return None


def experiment_status(exp_dir: Path) -> str:
    """not-started, running (unfinished), or finished: every job completed,
    or stopped at the cap."""
    jobs_file = exp_dir / "jobs.json"
    if not jobs_file.exists():
        return "not-started"
    for job in json.loads(jobs_file.read_text()):
        m = exp_dir / "jobs" / job["job_id"] / "metrics.json"
        try:
            status = json.loads(m.read_text()).get("status")
        except (OSError, json.JSONDecodeError):
            return "unfinished"
        if status not in FINISHED:
            return "unfinished"
    return "finished"


def hit_cap(exp_dir: Path) -> bool:
    for m in exp_dir.glob("jobs/*/metrics.json"):
        try:
            if json.loads(m.read_text()).get("status") == "stopped":
                return True
        except (OSError, json.JSONDecodeError):
            continue
    return False


def fingerprint(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()[:16]


@dataclass
class Position:
    model: roster.Model
    cap: float
    spent: float
    tier: int | None = None
    state: str = ""           # what's next, or why the ladder stopped
    waiting_on_you: bool = False
    run_file: Path | None = None
    dry_file: Path | None = None
    gate: dict | None = None  # the gate event for the current run definition
    stopped: bool = False


class Ladder:
    def __init__(self, world: World):
        self.world = world
        self.log = Log(world.experiments)
        self.cur = roster.load(world.curriculum)
        self._data: dict | None = None

    # -- reading state

    @property
    def data(self) -> dict:
        if self._data is None:
            self._data = self.world.build_standings()
        return self._data

    def refresh(self) -> None:
        self._data = None

    def definitions_for(self, model_id: str, tier: int) -> tuple[Path | None, Path | None]:
        runs = sorted(p for p in self.world.definitions.glob(f"curriculum-{model_id}-tier{tier}-*.yaml")
                      if not p.name.endswith("-dry.yaml"))
        if not runs:
            return None, None
        run = runs[-1]
        dry = run.with_name(run.name.replace(".yaml", "-dry.yaml"))
        return run, dry if dry.exists() else None

    def exp_dir(self, definition: Path) -> Path:
        return self.world.experiments / yaml.safe_load(definition.read_text())["experiment"]

    def spent(self, model_id: str) -> float:
        total = 0.0
        for d in self.world.definitions.glob(f"curriculum-{model_id}-tier*.yaml"):
            exp = self.exp_dir(d)
            if exp.exists():
                total += spend.Ledger(exp).spent().usd
        return total

    def gates(self) -> dict[str, dict]:
        """{gate id: {gate event, plus 'decision' when decided}}."""
        out = {}
        for e in self.log.events():
            if e.get("event") == "gate":
                out[e["gate"]] = dict(e)
            elif e.get("event") in ("approve", "reject") and e.get("gate") in out:
                out[e["gate"]]["decision"] = e
        return out

    def gate_for(self, fp: str) -> dict | None:
        found = [g for g in self.gates().values() if g["fingerprint"] == fp]
        return found[-1] if found else None

    def position(self, model_id: str, cap: float) -> Position:
        model = self.cur.by_id().get(model_id)
        if model is None:
            raise LadderError(f"{model_id} is on the ladder but not in models.toml")
        pos = Position(model, cap, self.spent(model_id))
        pos.tier = first_unmet(self.data, model_id, self.cur.policy)
        if pos.tier is None:
            pos.state, pos.stopped = "met every tier", True
            return pos
        pos.run_file, pos.dry_file = self.definitions_for(model_id, pos.tier)
        if pos.run_file and experiment_status(self.exp_dir(pos.run_file)) == "finished":
            capped = hit_cap(self.exp_dir(pos.run_file))
            pos.state = (f"stopped: its tier {pos.tier} run reached its cap before finishing"
                         if capped else f"stopped: its tier {pos.tier} run didn't meet the bar")
            pos.stopped = True
            return pos
        if pos.spent >= cap:
            pos.state, pos.stopped = f"stopped: spent ${pos.spent:.2f} of its ${cap:.2f} cap", True
            return pos
        if pos.run_file is None or pos.dry_file is None:
            pos.state = "write the definitions"
            return pos
        if experiment_status(self.exp_dir(pos.dry_file)) != "finished":
            pos.state = "send the dry request"
            return pos
        pos.gate = self.gate_for(fingerprint(pos.run_file))
        if pos.gate is None:
            pos.state = "file the spending gate"
        elif "decision" not in pos.gate:
            pos.state, pos.waiting_on_you = f"waiting on you: gate {pos.gate['gate']}", True
        elif pos.gate["decision"]["event"] == "reject":
            pos.state, pos.stopped = (f"stopped: gate {pos.gate['gate']} rejected "
                                      f"({pos.gate['decision'].get('reason', '')})"), True
        else:
            done = experiment_status(self.exp_dir(pos.run_file))
            pos.state = ("run the tier (approved)" if done == "not-started"
                         else "resume the tier (approved)")
        return pos

    def positions(self) -> list[Position]:
        return [self.position(m, cap) for m, cap in self.log.enrolled().items()]

    # -- the gate's text

    def gate_text(self, pos: Position, gate_id: str = "<gate>") -> str:
        defn = yaml.safe_load(pos.run_file.read_text())
        entry = roster.resolve_entry(defn["models"][0], self.cur)
        price = spend.price_for(entry["provider"], entry["model"], self.world.curriculum)
        reply_max = (price[1] * int(defn.get("max_tokens") or 0) / 1e6) if price else None
        n = len(standings.tier_challenges(self.world.root / "tasks")[pos.tier])
        dry_exp = self.exp_dir(pos.dry_file)
        lines = [f"Spending gate: run tier {pos.tier} for {pos.model.name} ({pos.model.id}), "
                 f"up to ${defn['budget_usd']:.2f}", "",
                 "What you are approving:",
                 f"  The full tier {pos.tier} run: {n} challenges x {defn['samples']} samples, "
                 f"up to {defn['retries'] + 1} attempts each, through {entry['provider']} "
                 f"as {entry['model']}.",
                 f"  It stops at ${defn['budget_usd']:.2f}: each request is checked against "
                 "what is left before it is sent.",
                 f"  Most one reply can cost: "
                 + (f"about ${reply_max:.2f} ({defn['max_tokens']} output tokens)" if reply_max
                    else "unknown (no price in models.toml)"),
                 f"  Definition: experiments.d/{pos.run_file.name} "
                 f"(fingerprint {fingerprint(pos.run_file)})",
                 f"  This model has spent ${pos.spent:.2f} of its ${pos.cap:.2f} ladder cap so far.",
                 "", "The dry request:"]
        lines += dry_summary(dry_exp)
        phrase = confirmation(pos.model.id, pos.tier, defn["budget_usd"])
        lines += ["", f"To approve: python -m tbd.curriculum.ladder approve {gate_id}",
                  f"  You will be asked to type: {phrase}",
                  f"To reject:  python -m tbd.curriculum.ladder reject {gate_id} --reason \"...\"",
                  "Closing this bead does not approve it."]
        return "\n".join(lines)

    # -- doing the next steps

    def step(self, pos: Position, wait: bool) -> bool:
        """Do the model's next machine step; True if something was done."""
        w, mid = self.world, pos.model.id
        if pos.state == "write the definitions":
            budget = min(self.cur.policy["budget"]["per_run_usd"], pos.cap - pos.spent)
            run = plan.definition(self.cur, mid, pos.tier, budget_usd=round(budget, 2))
            dry = plan.definition(self.cur, mid, pos.tier, budget_usd=round(budget, 2), dry=True)
            paths = plan.write([(run, plan.header(run, pos.model, pos.tier,
                                                  "Written by the ladder.")),
                                (dry, plan.header(dry, pos.model, pos.tier,
                                                  "One request to inspect before the run."))],
                               w.definitions, w.curriculum)
            w.say(f"{mid}: wrote {', '.join(p.name for p in paths)}")
            return True
        if pos.state == "send the dry request":
            w.say(f"{mid}: sending the dry request for tier {pos.tier}")
            w.run_experiment(pos.dry_file)
            return True
        if pos.state == "file the spending gate":
            fp = fingerprint(pos.run_file)
            budget = yaml.safe_load(pos.run_file.read_text())["budget_usd"]
            title = f"Ladder gate: run tier {pos.tier} for {pos.model.id}, up to ${budget:.2f}"
            gate_id = w.beads.create(title, self.gate_text(pos))
            self.log.add(event="gate", gate=gate_id, model=mid, tier=pos.tier, fingerprint=fp,
                         definition=pos.run_file.name, budget_usd=budget)
            w.say(f"{mid}: filed gate {gate_id} ({title}); see it with "
                  f"python -m tbd.curriculum.ladder approve {gate_id}")
            return True
        if pos.state.endswith("(approved)") and wait:
            w.say(f"{mid}: running tier {pos.tier} ({pos.run_file.name})")
            code = w.run_experiment(pos.run_file)
            self.log.add(event="run", model=mid, tier=pos.tier, definition=pos.run_file.name,
                         exit=code)
            if experiment_status(self.exp_dir(pos.run_file)) == "finished":
                self.after_runs()
            else:
                w.say(f"{mid}: tier {pos.tier} run ended unfinished (exit {code}); "
                      "ladder next --wait resumes it")
            return True
        return False

    def finished_runs(self) -> set[str]:
        """The ladder's tier runs (definition names) that have finished."""
        out = set()
        for e in self.log.events():
            if e.get("event") == "gate":
                d = self.world.definitions / e["definition"]
                if d.exists() and experiment_status(self.exp_dir(d)) == "finished":
                    out.add(e["definition"])
        return out

    def standings_due(self) -> set[str]:
        covered = set()
        for e in self.log.events():
            if e.get("event") == "standings":
                covered.update(e.get("covers", []))
        return self.finished_runs() - covered

    def after_runs(self) -> None:
        """The standings PR and roster PRs for whatever has finished."""
        w = self.world
        self.refresh()
        due = self.standings_due()
        if due:
            try:
                url = w.standings_pr()
            except (subprocess.CalledProcessError, roster.CurriculumError) as e:
                w.say(f"standings PR not updated: {e}")
            else:
                self.log.add(event="standings", url=url, covers=sorted(self.finished_runs()))
                w.say(f"standings PR: {url}" if url else "standings unchanged; no PR needed")
        self.roster_prs()

    def roster_prs(self) -> None:
        """An admission or promotion PR for each enrolled model the standings
        support, once per model, action and tier."""
        w = self.world
        opened = {(e["model"], e["kind"], e.get("tier")) for e in self.log.events()
                  if e.get("event") == "pr" and e.get("kind") in ("admit", "promote")}
        for mid in self.log.enrolled():
            m = self.cur.by_id()[mid]
            if m.status == "candidate":
                if not met(self.data, mid, m.tier, self.cur.policy) or \
                        (mid, "admit", m.tier) in opened:
                    continue
                action = "admit"
            elif m.status == "student":
                try:
                    change = promote.plan_promotion(m, self.data, self.cur.policy)
                except promote.PromoteError:
                    continue
                if (mid, "promote", change.tier) in opened:
                    continue
                action = "promote"
            else:
                continue
            try:
                change = w.roster_pr(action, mid)
            except (subprocess.CalledProcessError, roster.CurriculumError) as e:
                w.say(f"{mid}: {action} PR not opened: {e}")
                continue
            self.log.add(event="pr", kind=action, model=mid, tier=change.tier)
            w.say(f"{mid}: opened the {action} PR ({change.title()})")

    def next(self, wait: bool) -> list[Position]:
        """Machine steps until every model waits on a person (or, without
        --wait, on an approved run); returns the final positions."""
        self.after_runs()
        tried: set[tuple] = set()   # each step at most once per invocation
        while True:
            did = False
            for pos in self.positions():
                key = (pos.model.id, pos.tier, pos.state)
                if pos.stopped or pos.waiting_on_you or key in tried:
                    continue
                if self.step(pos, wait):
                    tried.add(key)
                    did = True
            if not did:
                return self.positions()
            self.refresh()


def confirmation(model_id: str, tier: int, budget: float) -> str:
    return f"run {model_id} tier {tier} ${budget:g}"


def dry_summary(exp_dir: Path) -> list[str]:
    """Where the dry request is, what came back and what the grader said."""
    lines = []
    for att in sorted(exp_dir.glob("jobs/*/sample-*/attempt-*")):
        rec = {}
        log = att.parent.parent / "attempts.jsonl"
        if log.exists():
            for line in log.read_text().splitlines():
                try:
                    rec = json.loads(line)
                except json.JSONDecodeError:
                    pass
        grade = (rec.get("grade") or {}).get("category", "unknown")
        lines.append(f"  Folder: {att}")
        lines.append(f"  Request: {att / 'request.json'}   Reply: {att / 'response.md'}")
        lines.append(f"  Grader: {grade}; cost ${rec.get('cost_usd') or 0:.4f}")
        reply = att / "response.md"
        if reply.exists():
            text = reply.read_text().splitlines()
            lines.append(f"  Reply, first {min(15, len(text))} of {len(text)} lines:")
            lines += [f"    | {ln}" for ln in text[:15]]
    return lines or ["  (no saved attempt)"]


# ---------------------------------------------------------------- deciding a gate

def decide(ladder: Ladder, gate_id: str, approve: bool, reason: str = "",
           ask: Callable[[str], str] = input) -> str:
    gate = ladder.gates().get(gate_id)
    if gate is None:
        raise LadderError(f"{gate_id} isn't a ladder gate (see python -m tbd.curriculum.ladder status)")
    if "decision" in gate:
        raise LadderError(f"{gate_id} was already decided: {gate['decision']['event']}")
    cap = ladder.log.enrolled().get(gate["model"], 0.0)
    pos = ladder.position(gate["model"], cap)
    if pos.run_file is None or fingerprint(pos.run_file) != gate["fingerprint"]:
        raise LadderError(f"{gate_id} was filed for a definition that has since changed; "
                          "run python -m tbd.curriculum.ladder next to file a new gate")
    if not approve:
        ladder.log.add(event="reject", gate=gate_id, model=gate["model"], tier=gate["tier"],
                       reason=reason)
        ladder.world.beads.decide(gate_id, f"rejected: {reason}")
        return f"rejected {gate_id}"
    ladder.world.say(ladder.gate_text(pos, gate_id))
    phrase = confirmation(gate["model"], gate["tier"], gate["budget_usd"])
    typed = ask(f"\nType '{phrase}' to approve, anything else to leave it open: ").strip()
    if typed != phrase:
        return f"{gate_id} left open"
    ladder.log.add(event="approve", gate=gate_id, model=gate["model"], tier=gate["tier"],
                   fingerprint=gate["fingerprint"], phrase=phrase)
    ladder.world.beads.decide(gate_id, f"approved: {phrase}")
    return f"approved {gate_id}: python -m tbd.curriculum.ladder next --wait runs it"


# ---------------------------------------------------------------- status

def render_status(ladder: Ladder, positions: list[Position]) -> str:
    if not positions:
        return "No model is on the ladder. Add some: ladder next <roster-id> ... --cap <dollars>"
    rows = [f"{'model':22} {'tier':>4}  {'spent / cap':>16}  state"]
    for p in positions:
        rows.append(f"{p.model.id:22} {p.tier or '-':>4}  "
                    f"{f'${p.spent:.2f} / ${p.cap:.2f}':>16}  {p.state}")
    waiting = [p for p in positions if p.waiting_on_you]
    if waiting:
        rows += ["", "Waiting on you:"]
        rows += [f"  gate {p.gate['gate']}: run tier {p.tier} for {p.model.id}: "
                 f"python -m tbd.curriculum.ladder approve {p.gate['gate']}" for p in waiting]
    prs = [e for e in ladder.log.events()
           if e.get("event") == "pr" or (e.get("event") == "standings" and e.get("url"))]
    if prs:
        rows += ["", "PRs the ladder opened (merging one is your decision):"]
        rows += [f"  {e.get('kind', 'standings')}: {e.get('model', '')} tier "
                 f"{e.get('tier', '')} {e.get('url', '')}".replace(" tier  ", " ").rstrip()
                 for e in prs]
    return "\n".join(rows)


# ---------------------------------------------------------------- command

def main(argv: list[str] | None = None, world: World | None = None,
         ask: Callable[[str], str] = input) -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("status", help="every model's tier, spend and state, and what waits on you")
    n = sub.add_parser("next", help="do the machine steps until each model waits on you")
    n.add_argument("models", nargs="*", help="roster ids to put on the ladder (with --cap)")
    n.add_argument("--cap", type=float, help="the most each named model may spend, all tiers")
    n.add_argument("--wait", action="store_true", help="also run the approved tiers")
    a = sub.add_parser("approve", help="read a spending gate and approve it")
    a.add_argument("gate")
    r = sub.add_parser("reject", help="turn down a spending gate")
    r.add_argument("gate")
    r.add_argument("--reason", required=True)
    args = p.parse_args(argv)
    world = world or default_world()
    try:
        ladder = Ladder(world)
        if args.cmd == "status":
            world.say(render_status(ladder, ladder.positions()))
            return 0
        with ladder.log.locked():
            if args.cmd == "next":
                if args.models and args.cap is None:
                    raise LadderError("putting a model on the ladder needs --cap <dollars>")
                for mid in args.models:
                    if mid not in ladder.cur.by_id():
                        raise LadderError(f"no model {mid!r} in models.toml")
                    ladder.log.add(event="enrol", model=mid, cap=args.cap)
                world.say(render_status(ladder, ladder.next(args.wait)))
            else:
                world.say(decide(ladder, args.gate, args.cmd == "approve",
                                 getattr(args, "reason", ""), ask))
    except roster.CurriculumError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
