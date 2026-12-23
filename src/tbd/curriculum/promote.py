"""Change one model's status or tier in curriculum/models.toml, by fixed rules.

    python -m tbd.curriculum.promote promote <roster-id> --decided-by <bead or PR> [--pr]
    python -m tbd.curriculum.promote admit   <roster-id> --decided-by <bead or PR> [--pr]

A person decides; this command makes the change. It exists so that every
roster change is made the same way, from the committed standings, rather than
by hand or by an agent (curriculum/README.md, "Changing a model's status").

- **promote** moves a student up past every consecutive tier, starting at its
  current one, whose promotion bar some condition meets in standings.json. A
  model that meets the bar on the last tier graduates. It refuses, and changes
  nothing, when the bar isn't met on the current tier.
- **admit** makes a candidate a student on its current tier. Admission has no
  numeric rule: the person's approval is the rule.

Either way exactly one entry changes, and only its status, tier, since and
decided_by lines. The edited file is reloaded and compared with the original
before it is written, so a change to anything else is refused. With --pr the
command also commits the file on a new branch, pushes it and opens a PR whose
body gives the numbers behind the change.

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


def _shortfall(conds: list[dict], tier: int) -> str:
    best = standings.best_condition(conds, tier)
    if best is None:
        return f"it has no runs on tier {tier}"
    s = best["tiers"][str(tier)]
    canon = "" if s["canonical_passed"] else ", and not the canonical challenge"
    return (f"its best condition ({best['label']}) passed {s['passed']} of {s['challenges']} "
            f"tier {tier} challenges, the bar needs {s['promotion_needs']}{canon}")


def plan_promotion(model: roster.Model, data: dict) -> Change:
    if model.status != "student":
        hint = " (admit it first)" if model.status == "candidate" else ""
        raise PromoteError(f"{model.id} is a {model.status}; only a student can be promoted{hint}")
    conds = data["models"][model.id]["conditions"]
    last = max(int(t) for t in data["tiers"])
    evidence, tier = [], model.tier
    while tier <= last:
        meeting = [c for c in conds if c["tiers"].get(str(tier), {}).get("meets_promotion")]
        best = standings.best_condition(meeting, tier)
        if best is None:
            break
        evidence.append({"tier": tier, "label": best["label"], **best["tiers"][str(tier)]})
        tier += 1
    if not evidence:
        raise PromoteError(f"{model.id} doesn't meet the promotion bar on tier {model.tier}: "
                           + _shortfall(conds, model.tier))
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
           + ", with `since` and `decided_by` updated. It was made by `python -m tbd.curriculum.promote`, which "
           "refuses any change the policy and standings don't support."]
    if change.evidence:
        out += ["", "| Tier | Condition | Challenges passed | Bar needs | Canonical | Samples passed |",
                "|---|---|---|---|---|---|"]
        out += [f"| {e['tier']} | {e['label']} | {e['passed']} / {e['challenges']} | "
                f"{e['promotion_needs']} | {'passed' if e['canonical_passed'] else 'not passed'} | "
                f"{e['samples_passed']} / {e['samples']} |" for e in change.evidence]
    return "\n".join(out) + "\n\n🤖 Generated with [Claude Code](https://claude.com/claude-code)\n"


def open_pr(change: Change, decided_by: str, run=subprocess.run, cwd: Path = ROOT) -> None:
    """Commit models.toml on a new branch, push it and open a PR."""
    branch = f"roster/{change.model.id}-{change.action}-tier{change.tier}"
    title = change.title()
    body = pr_body(change, decided_by)
    for cmd in (["git", "switch", "-c", branch],
                ["git", "add", "curriculum/models.toml"],
                ["git", "commit", "-m", f"{title}\n\nDecided by {decided_by}."],
                ["git", "push", "-u", "origin", branch],
                ["gh", "pr", "create", "--base", "main", "--head", branch,
                 "--title", title, "--body", body]):
        run(cmd, cwd=cwd, check=True)


def _dirty(path: Path, run=subprocess.run) -> bool:
    out = run(["git", "status", "--porcelain", "--", str(path)], cwd=path.parent,
              capture_output=True, text=True, check=True)
    return bool(out.stdout.strip())


# ---------------------------------------------------------------- command

def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("action", choices=("promote", "admit"))
    p.add_argument("model", help="the roster id, as in models.toml")
    p.add_argument("--decided-by", required=True,
                   help="the bead or PR that records the person's decision")
    p.add_argument("--curriculum", type=Path, default=CURRICULUM)
    p.add_argument("--pr", action="store_true",
                   help="commit on a new branch, push and open a PR")
    args = p.parse_args(argv)
    try:
        cur = roster.load(args.curriculum)
        model = cur.by_id().get(args.model)
        if model is None:
            raise PromoteError(f"no model {args.model!r} in models.toml")
        if args.action == "admit":
            change = plan_admission(model)
        else:
            data = json.loads((args.curriculum / "standings.json").read_text())
            check_standings(data, model)
            change = plan_promotion(model, data)
        if args.pr and _dirty(args.curriculum / "models.toml"):
            raise PromoteError("models.toml has uncommitted changes; the PR must hold only this one")
        apply(change, args.decided_by, args.curriculum)
    except roster.CurriculumError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    print(change.title())
    print(pr_body(change, args.decided_by))
    if args.pr:
        open_pr(change, args.decided_by, cwd=args.curriculum.parent)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
