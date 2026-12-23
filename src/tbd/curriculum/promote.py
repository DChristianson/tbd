"""Change one model's status or tier in curriculum/models.toml, by fixed rules.

    python -m tbd.curriculum.promote promote <roster-id> --decided-by <bead or PR> [--pr]
    python -m tbd.curriculum.promote admit   <roster-id> --decided-by <bead or PR> [--pr]
    python -m tbd.curriculum.promote recommend [--json]

A person decides; this command makes the change. It exists so that every
roster change is made the same way, from the committed standings, rather than
by hand or by an agent (curriculum/README.md, "Changing a model's status").

- **promote** moves a student up past every consecutive tier, starting at its
  current one, whose promotion bar some condition meets in standings.json. A
  model that meets the bar on the last tier graduates. It refuses, and changes
  nothing, when the bar isn't met on the current tier.
- **admit** makes a candidate a student on its current tier. Admission has no
  numeric rule: the person's approval is the rule.
- **recommend** runs promote's check over every student and candidate and
  lists who would move, to which tier, with the numbers and the commands to
  run. It changes nothing. A candidate is checked as if admitted and listed as
  needing admission first.

Either way exactly one entry changes, and only its status, tier, since and
decided_by lines. The edited file is reloaded and compared with the original
before it is written, so a change to anything else is refused. The bar is
recomputed from standings.json's per-challenge results under today's
policy.toml, so a changed bar applies without regenerating the standings.

With --pr the command works on origin/main's files in a temporary worktree:
it makes the change there, commits only models.toml on a new branch, pushes
it and opens a PR whose body gives the numbers behind the change. The
checkout it was run from is never touched.

The stop decision (status stopped) is not here yet: its rule counts training
cycles without a gain, and no saved record of cycles exists until the training
planner and review loop do (tbd-kip.9, tbd-kip.10).
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import re
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from tbd.curriculum import roster, standings
from tbd.paths import CURRICULUM, ROOT, TASKS

# A bead id (tbd-kip.16) or a pull request (PR #128).
DECIDED_BY = re.compile(r"^([a-z0-9]+-[a-z0-9.]+|PR #\d+)$")
FIELDS = ("status", "tier", "since", "decided_by")


class PromoteError(roster.CurriculumError):
    """The change isn't allowed, or the files it depends on aren't current."""


@dataclass
class Change:
    model: roster.Model          # the entry as it is now
    action: str                  # promote | graduate | admit
    status: str
    tier: int
    evidence: list[dict]         # per tier passed: {"tier", "label", summary...}

    def title(self) -> str:
        name = self.model.name
        return {"promote": f"Roster: promote {name} to tier {self.tier}",
                "graduate": f"Roster: {name} graduates",
                "admit": f"Roster: admit {name} as a student on tier {self.tier}"}[self.action]


# ---------------------------------------------------------------- rules

def check_standings(data: dict, model: roster.Model, root: Path = TASKS) -> None:
    """Refuse standings that don't describe today's tiers and roster."""
    now = {str(t): v for t, v in sorted(standings.tier_challenges(root).items())}
    if data.get("tiers") != now:
        raise PromoteError("standings.json was computed for other tier challenges than "
                           "tasks/ holds now; regenerate it (python -m tbd.curriculum.standings)")
    if model.id not in data.get("models", {}):
        raise PromoteError(f"standings.json has no entry for {model.id}; regenerate it")


def summaries(conds: list[dict], tier: int, data: dict, policy: dict) -> list[dict]:
    """Each condition with its tier summary recomputed from its per-challenge
    results under today's policy, so a changed bar applies at once."""
    names = data["tiers"][str(tier)]
    out = []
    for c in conds:
        if any(k.startswith(f"tier{tier}/") for k in c["challenges"]):
            out.append({**c, "tiers": {str(tier): standings.tier_summary(
                c["challenges"], tier, names, policy)}})
    return out


def _shortfall(conds: list[dict], tier: int) -> str:
    best = standings.best_condition(conds, tier)
    if best is None:
        return f"it has no runs on tier {tier}"
    s = best["tiers"][str(tier)]
    canon = "" if s["canonical_passed"] else ", and not the canonical challenge"
    return (f"its best condition ({best['label']}) passed {s['passed']} of {s['challenges']} "
            f"tier {tier} challenges, the bar needs {s['promotion_needs']}{canon}")


def plan_promotion(model: roster.Model, data: dict, policy: dict) -> Change:
    if model.status != "student":
        hint = " (admit it first)" if model.status == "candidate" else ""
        raise PromoteError(f"{model.id} is a {model.status}; only a student can be promoted{hint}")
    conds = data["models"][model.id]["conditions"]
    last = max(int(t) for t in data["tiers"])
    evidence, tier = [], model.tier
    while tier <= last:
        meeting = [c for c in summaries(conds, tier, data, policy)
                   if c["tiers"][str(tier)]["meets_promotion"]]
        best = standings.best_condition(meeting, tier)
        if best is None:
            break
        evidence.append({"tier": tier, "label": best["label"], **best["tiers"][str(tier)]})
        tier += 1
    if not evidence:
        raise PromoteError(f"{model.id} doesn't meet the promotion bar on tier {model.tier}: "
                           + _shortfall(summaries(conds, model.tier, data, policy), model.tier))
    if tier > last:
        return Change(model, "graduate", "graduated", last, evidence)
    return Change(model, "promote", "student", tier, evidence)


def plan_admission(model: roster.Model) -> Change:
    if model.status != "candidate":
        raise PromoteError(f"{model.id} is a {model.status}; only a candidate can be admitted")
    return Change(model, "admit", "student", model.tier, [])


# ---------------------------------------------------------------- the edit

def _value(v) -> str:
    return str(v) if isinstance(v, int) or re.fullmatch(r"\d{4}-\d\d-\d\d", str(v)) else f'"{v}"'


def edit_text(text: str, model_id: str, values: dict) -> str:
    """models.toml with one entry's FIELDS lines set to `values`, keeping
    everything else, including any comment at the end of those lines."""
    lines = text.splitlines(keepends=True)
    starts = [i for i, ln in enumerate(lines) if ln.strip() == "[[model]]"] + [len(lines)]
    for a, b in zip(starts, starts[1:]):
        if any(re.fullmatch(rf'id\s*=\s*"{re.escape(model_id)}"\s*(#.*)?', ln.strip())
               for ln in lines[a:b]):
            break
    else:
        raise PromoteError(f"models.toml: no entry with id {model_id!r}")
    done = set()
    for i in range(a, b):
        m = re.match(r'^(\s*)(\w+)(\s*=\s*)("[^"]*"|[^\s#]+)(.*)$', lines[i].rstrip("\n"))
        if m and m.group(2) in values:
            if m.group(2) in done:
                raise PromoteError(f"models.toml {model_id}: {m.group(2)} is set twice")
            lines[i] = (f"{m.group(1)}{m.group(2)}{m.group(3)}{_value(values[m.group(2)])}"
                        f"{m.group(5)}\n")
            done.add(m.group(2))
    if done != set(values):
        raise PromoteError(f"models.toml {model_id}: missing {sorted(set(values) - done)} "
                           "as plain key = value lines")
    return "".join(lines)


def apply(change: Change, decided_by: str, root: Path = CURRICULUM,
          today: str | None = None) -> str:
    """Write the change to root/models.toml after checking it; return the new text."""
    if not DECIDED_BY.match(decided_by):
        raise PromoteError(f"--decided-by {decided_by!r} must be a bead id (tbd-kip.16) "
                           "or a pull request (PR #128)")
    values = {"status": change.status, "tier": change.tier,
              "since": today or date.today().isoformat(), "decided_by": decided_by}
    path = root / "models.toml"
    old_text = path.read_text()
    new_text = edit_text(old_text, change.model.id, values)
    with tempfile.TemporaryDirectory() as tmp:
        for f in root.glob("*.toml"):
            shutil.copy(f, tmp)
        Path(tmp, "models.toml").write_text(new_text)
        new = roster.load(Path(tmp))
    old = roster.load(root)
    want = [dataclasses.replace(m, **values) if m.id == change.model.id else m
            for m in old.models]
    if new.models != want:
        raise PromoteError("the edit changed more than the four fields; models.toml not written")
    path.write_text(new_text)
    return new_text


# ---------------------------------------------------------------- the PR

def pr_body(change: Change, decided_by: str) -> str:
    m = change.model
    why = {"promote": f"{m.name} meets the promotion bar in `curriculum/standings.json`, and "
                      f"the decision to promote it is recorded in {decided_by}.",
           "graduate": f"{m.name} meets the promotion bar on the last tier in "
                       f"`curriculum/standings.json`, and the decision is recorded in {decided_by}.",
           "admit": f"{m.name} is approved for training; the decision is recorded in {decided_by}."}
    out = [why[change.action], "",
           f"This PR changes only {m.id}'s entry in `curriculum/models.toml`: "
           + ", ".join(f"{k} {a} → {b}" for k, a, b in (("status", m.status, change.status),
                                                         ("tier", m.tier, change.tier)) if a != b)
           + ", with `since` and `decided_by` updated. It was made by `python -m tbd.curriculum.promote`"
           + (", which checked the bar against today's `policy.toml` and the per-challenge results "
              "in `standings.json`." if change.evidence else ".")]
    if change.evidence:
        out += ["", "| Tier | Condition | Challenges passed | Bar needs | Canonical | Samples passed |",
                "|---|---|---|---|---|---|"]
        out += [f"| {e['tier']} | {e['label']} | {e['passed']} / {e['challenges']} | "
                f"{e['promotion_needs']} | {'passed' if e['canonical_passed'] else 'not passed'} | "
                f"{e['samples_passed']} / {e['samples']} |" for e in change.evidence]
    return "\n".join(out) + "\n\n🤖 Generated with [Claude Code](https://claude.com/claude-code)\n"


def branch_name(change: Change) -> str:
    return f"roster/{change.model.id}-{change.action}-tier{change.tier}"


def publish(change: Change, decided_by: str, wt: Path, run=subprocess.run) -> None:
    """Commit models.toml in the worktree, push the branch and open a PR."""
    title = change.title()
    for cmd in (["git", "commit", "-m", f"{title}\n\nDecided by {decided_by}.",
                 "--", "curriculum/models.toml"],
                ["git", "push", "-u", "origin", branch_name(change)],
                ["gh", "pr", "create", "--base", "main", "--head", branch_name(change),
                 "--title", title, "--body", pr_body(change, decided_by)]):
        run(cmd, cwd=wt, check=True)


def decide(action: str, model_id: str, curriculum: Path, tasks_root: Path) -> Change:
    cur = roster.load(curriculum)
    model = cur.by_id().get(model_id)
    if model is None:
        raise PromoteError(f"no model {model_id!r} in models.toml")
    if action == "admit":
        return plan_admission(model)
    data = json.loads((curriculum / "standings.json").read_text())
    check_standings(data, model, tasks_root)
    return plan_promotion(model, data, cur.policy)


def with_pr(action: str, model_id: str, decided_by: str, repo: Path = ROOT,
            run=subprocess.run) -> Change:
    """The change made on origin/main's files in a temporary worktree, then
    committed, pushed and opened as a PR. The checkout the command was run
    from is never touched, so a failure at any step leaves nothing to undo
    there."""
    run(["git", "fetch", "origin", "main"], cwd=repo, check=True)
    with tempfile.TemporaryDirectory() as tmp:
        wt = Path(tmp) / "wt"
        run(["git", "worktree", "add", "--detach", str(wt), "origin/main"], cwd=repo, check=True)
        try:
            change = decide(action, model_id, wt / "curriculum", wt / "tasks")
            run(["git", "switch", "-c", branch_name(change)], cwd=wt, check=True)
            apply(change, decided_by, wt / "curriculum")
            publish(change, decided_by, wt, run)
        finally:
            run(["git", "worktree", "remove", "--force", str(wt)], cwd=repo, check=False)
    return change


# ---------------------------------------------------------------- recommending

def recommend(cur: roster.Curriculum, data: dict) -> list[dict]:
    """Every student and candidate the rule would move, with what to run.

    The same check as `promote`, over the whole roster, changing nothing. A
    candidate is checked as if it were admitted, and is listed as needing
    admission first. The review loop (tbd-kip.10) turns this list into
    decision beads."""
    out = []
    for m in cur.models:
        if m.status not in ("student", "candidate") or m.id not in data.get("models", {}):
            continue
        try:
            change = plan_promotion(dataclasses.replace(m, status="student"), data, cur.policy)
        except PromoteError:
            continue
        steps = (["admit"] if m.status == "candidate" else []) + [change.action]
        out.append({"model": m.id, "name": m.name, "status": m.status, "tier": m.tier,
                    "to_tier": change.tier, "to_status": change.status, "steps": steps,
                    "evidence": change.evidence,
                    "commands": [f"python -m tbd.curriculum.promote {s} {m.id} "
                                 "--decided-by <bead or PR> --pr" for s in
                                 (["admit"] if m.status == "candidate" else []) + ["promote"]]})
    return out


def render_recommendations(recs: list[dict]) -> str:
    if not recs:
        return "No student or candidate meets the promotion bar on its current tier."
    lines = []
    for r in recs:
        move = ("graduates" if r["to_status"] == "graduated"
                else f"tier {r['tier']} → tier {r['to_tier']}")
        first = "admit first, then " if "admit" in r["steps"] else ""
        lines.append(f"{r['name']} ({r['model']}, {r['status']}): {first}{move}")
        for e in r["evidence"]:
            lines.append(f"  tier {e['tier']}: {e['label']}: {e['passed']} of "
                         f"{e['challenges']} challenges (bar {e['promotion_needs']}), "
                         f"{e['samples_passed']} of {e['samples']} samples")
        lines += [f"  {c}" for c in r["commands"]]
    return "\n".join(lines)


# ---------------------------------------------------------------- command

def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("action", choices=("promote", "admit", "recommend"))
    p.add_argument("model", nargs="?", help="the roster id, as in models.toml "
                   "(not with recommend)")
    p.add_argument("--decided-by",
                   help="the bead or PR that records the person's decision")
    p.add_argument("--curriculum", type=Path, default=CURRICULUM,
                   help="the folder to read, and to edit in place (not with --pr)")
    p.add_argument("--pr", action="store_true",
                   help="make the change on origin/main in a temporary worktree, push a "
                        "branch and open a PR; the current checkout is left as it is")
    p.add_argument("--json", action="store_true", help="recommend: print JSON")
    args = p.parse_args(argv)
    if args.action == "recommend":
        if args.model or args.decided_by is not None or args.pr:
            p.error("recommend takes no model, --decided-by or --pr: it changes nothing")
        try:
            cur = roster.load(args.curriculum)
            data = json.loads((args.curriculum / "standings.json").read_text())
            for m in cur.models:
                if m.id in data.get("models", {}):
                    check_standings(data, m)
                    break
            recs = recommend(cur, data)
        except roster.CurriculumError as e:
            print(f"error: {e}", file=sys.stderr)
            return 1
        print(json.dumps(recs, indent=1) if args.json else render_recommendations(recs))
        return 0
    if not args.model or args.decided_by is None:
        p.error(f"{args.action} needs a model and --decided-by")
    if not DECIDED_BY.match(args.decided_by):
        print(f"error: --decided-by {args.decided_by!r} must be a bead id (tbd-kip.16) "
              "or a pull request (PR #128)", file=sys.stderr)
        return 1
    try:
        if args.pr:
            change = with_pr(args.action, args.model, args.decided_by)
        else:
            change = decide(args.action, args.model, args.curriculum, TASKS)
            apply(change, args.decided_by, args.curriculum)
    except roster.CurriculumError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    except subprocess.CalledProcessError as e:
        print(f"error: {' '.join(e.cmd[:3])} failed (exit {e.returncode}); the checkout you "
              "ran this from is unchanged", file=sys.stderr)
        return 1
    print(change.title())
    print(pr_body(change, args.decided_by))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
