"""Standings: every roster model's scores on the technical tiers, from saved runs.

    python -m tbd.curriculum.standings [--experiments DIR] [--out DIR]

Reads every job under the experiments folder (tbd.eval.report.job_dirs), keeps
the ones whose task is a technical tier challenge, and writes
curriculum/standings.json and curriculum/standings.md. It never writes into
an experiment folder.

How a score is made, and why:

- **Every attempt is regraded under today's checks.** A check file can change
  after a run (for example, when the checks started to accept black outside
  the picture), and standings must compare models under one set of rules. The
  regrade grades the program the attempt graded, its prog.asm (with the
  syntax fixer on, that is the fixed program). An attempt that timed out or
  hit a server error stays failed, as in tbd.eval.regrade. A tool-feedback
  sample keeps the attempts it made: if a regrade fails an attempt that had
  passed, the sample has no later attempt to fall back on.
- **Old task ids count only when the prompt is unchanged.** A run of an
  archived id (t1, t2, ...) counts towards the tier challenge whose prompt.txt
  is byte for byte the same. A run whose prompt has since changed is left out.
- **Conditions are never pooled.** A condition is the mode, the attempt
  budget, the fact condition with its snapshot, and whether the syntax fixer
  was on. Runs that share these are pooled even if other settings differ
  (num_ctx, max_tokens, the machine).
- **Model strings map to roster ids** through models.toml's runs_as. A model
  string with technical runs and no roster entry is an error, so the roster
  cannot silently miss a model.

Regrades are cached in <experiments>/_curriculum/grade-cache.json, keyed by
the program, the challenge's files and the toolchain, so a rerun only grades
what is new.
"""

from __future__ import annotations

import argparse
import fnmatch
import hashlib
import json
import math
import os
import sys
import tempfile
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path

from tbd.curriculum import roster
from tbd.eval import report, tasks
from tbd.eval.checks import grade_program
from tbd.eval.jobrecords import toolchain
from tbd.paths import CURRICULUM, EXPERIMENTS, TASKS

FAILED_REQUEST = ("timeout", "server_error")


# ---------------------------------------------------------------- challenges

def tier_challenges(root: Path = TASKS) -> dict[int, list[str]]:
    """{tier: [variant, ...]} for tasks/tier<N>/<variant>/prompt.txt."""
    out: dict[int, list[str]] = {}
    for p in sorted(root.glob("tier*/*/prompt.txt")):
        tier = p.parent.parent.name.removeprefix("tier")
        if tier.isdigit():
            out.setdefault(int(tier), []).append(p.parent.name)
    return out


class ChallengeMap:
    """Maps a job's (task, variant) onto a current tier challenge, or None."""

    def __init__(self, root: Path = TASKS):
        self.root = root
        self.by_prompt: dict[bytes, tuple[int, str]] = {}
        for tier, variants in tier_challenges(root).items():
            for v in variants:
                self.by_prompt[(root / f"tier{tier}" / v / "prompt.txt").read_bytes()] = (tier, v)
        self._memo: dict[tuple, tuple[int, str] | None] = {}

    def __call__(self, task: str, variant: str) -> tuple[int, str] | None:
        key = (task, variant)
        if key not in self._memo:
            try:
                spec = tasks.load(task, variant, self.root)
            except FileNotFoundError:
                self._memo[key] = None
            else:
                self._memo[key] = (None if spec.is_design
                                   else self.by_prompt.get((spec.dir / "prompt.txt").read_bytes()))
        return self._memo[key]


def challenge_id(tier: int, variant: str) -> str:
    return f"tier{tier}/{variant}"


# ---------------------------------------------------------------- grading

def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def spec_fingerprint(spec_dir: Path) -> str:
    """sha256 over the challenge folder's files (names and bytes)."""
    h = hashlib.sha256()
    for p in sorted(spec_dir.rglob("*")):
        if p.is_file() and "__pycache__" not in p.parts:
            h.update(str(p.relative_to(spec_dir)).encode() + b"\0" + p.read_bytes() + b"\0")
    return h.hexdigest()


class Grader:
    """Regrades programs under the current checks, with a cache on disk."""

    def __init__(self, cache_path: Path | None, root: Path = TASKS):
        self.root = root
        self.cache_path = cache_path
        self.cache: dict[str, bool] = {}
        if cache_path and cache_path.exists():
            self.cache = json.loads(cache_path.read_text())
        tc = toolchain()
        self.toolchain = {"dasm": tc["dasm"], "racer_check": (tc["racer_check"]["sha256"] or "")[:12]}
        self._fp: dict[str, str] = {}
        self.graded = 0
        self.errors: dict[str, str] = {}

    def key(self, challenge: str, program: bytes) -> str:
        if challenge not in self._fp:
            self._fp[challenge] = spec_fingerprint(self.root / challenge)
        return ":".join((_sha(program)[:16], self._fp[challenge][:16],
                         self.toolchain["racer_check"], str(self.toolchain["dasm"])))

    def grade(self, challenge: str, program: bytes) -> bool:
        tier, variant = challenge.split("/")
        spec = tasks.load(tier, variant, self.root)
        with tempfile.TemporaryDirectory() as tmp:
            _, grade = grade_program(spec, program.decode(errors="replace"), Path(tmp))
        return bool(grade.ok)

    def _save(self) -> None:
        if self.cache_path:
            self.cache_path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.cache_path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self.cache, sort_keys=True))
            tmp.replace(self.cache_path)

    def grade_all(self, todo: dict[str, tuple[str, bytes]], workers: int = 8,
                  save_every: int = 50) -> None:
        """Grade every (challenge, program) not cached yet, keyed as given.

        A program the checker crashes on counts as failed and is listed in
        self.errors. It isn't cached, so the next run tries it again (a crash
        is more often the toolchain's fault than the program's)."""
        missing = [k for k in todo if k not in self.cache]

        def one(k):
            try:
                return k, self.grade(*todo[k]), None
            except Exception as e:   # noqa: BLE001 - reported, never cached
                return k, False, f"{todo[k][0]}: {type(e).__name__}: {str(e)[:200]}"

        with ThreadPoolExecutor(workers) as pool:
            for i, (k, ok, err) in enumerate(pool.map(one, missing), 1):
                if err:
                    self.errors[k] = err
                else:
                    self.cache[k] = ok
                    self.graded += 1
                if i % save_every == 0:
                    self._save()
        self._save()

    def passed(self, key: str) -> bool:
        return self.cache.get(key, False)


# ---------------------------------------------------------------- collecting

def condition(cfg: dict, attempts: list[dict]) -> dict:
    mode = cfg.get("mode") or "one-shot"
    facts = cfg.get("facts") or "none"
    snap = cfg.get("fact_snapshot")
    return {"mode": mode, "budget": report.attempt_budget(cfg, attempts), "facts": facts,
            "fact_snapshot": str(snap)[:12] if snap and facts != "none" else None,
            "fix_syntax": bool(cfg.get("fix_syntax"))}


def condition_label(c: dict) -> str:
    parts = ["first try" if c["mode"] == "one-shot"
             else f"retries ({c['budget']} attempts)"]
    parts.append("no notes" if c["facts"] == "none"
                 else f"{c['facts']} notes {c['fact_snapshot'] or ''}".rstrip())
    if c["fix_syntax"]:
        parts.append("syntax fixer")
    return ", ".join(parts)


def excluded(experiment: str, patterns: list[str]) -> bool:
    return experiment.startswith("_") or any(fnmatch.fnmatch(experiment, p) for p in patterns)


def collect(experiments: Path, cur: roster.Curriculum, grader: Grader,
            root: Path = TASKS, workers: int = 8) -> dict:
    """Every technical sample, regraded, grouped by model, condition and challenge."""
    patterns = cur.policy["standings"]["exclude_experiments"]
    cmap = ChallengeMap(root)
    run_names = cur.by_run_name()
    jobs, unknown, skipped = [], defaultdict(list), defaultdict(int)
    for exp in sorted(p for p in experiments.iterdir() if p.is_dir()):
        if excluded(exp.name, patterns):
            continue
        for jd in report.job_dirs(exp):
            job = report.load_job(jd)
            cfg = job["config"]
            target = cmap(cfg.get("task") or "t1", cfg.get("variant") or "canonical")
            if target is None:
                skipped[f"{cfg.get('task')}/{cfg.get('variant')}"] += 1
                continue
            model = report.cell_key(job)[0]
            if model not in run_names:
                unknown[model].append(job["name"])
                continue
            jobs.append((job, run_names[model].id, challenge_id(*target)))

    # Grade every saved program once (most come from the cache).
    todo, plan = {}, []
    for job, mid, chal in jobs:
        for a in job["attempts"]:
            folder = (job["dir"] / f"sample-{a.get('sample', 0):02d}"
                      / f"attempt-{a.get('attempt_no', 1)}")
            prog = folder / "prog.asm"
            cat = (a.get("grade") or {}).get("category")
            if cat in FAILED_REQUEST or not prog.exists():
                plan.append((a, None))
                continue
            data = prog.read_bytes()
            k = grader.key(chal, data)
            todo[k] = (chal, data)
            plan.append((a, k))
    grader.grade_all(todo, workers)
    passed = {id(a): (k is not None and grader.passed(k)) for a, k in plan}

    models: dict = defaultdict(dict)
    for job, mid, chal in jobs:
        cond = condition(job["config"], job["attempts"])
        ckey = json.dumps(cond, sort_keys=True)
        entry = models[mid].setdefault(ckey, {**cond, "label": condition_label(cond),
                                               "challenges": {}})
        cell = entry["challenges"].setdefault(
            chal, {"samples": 0, "passed": 0, "first_passed": 0, "sources": []})
        by_sample = defaultdict(list)
        for a in job["attempts"]:
            by_sample[a.get("sample", 0)].append(a)
        for rows in by_sample.values():
            rows.sort(key=lambda a: a.get("attempt_no", 1))
            cell["samples"] += 1
            cell["passed"] += any(passed[id(a)] for a in rows)
            cell["first_passed"] += passed[id(rows[0])]
        src = "/".join(p for p in (job["experiment"], job["run"]) if p)
        if src not in cell["sources"]:
            cell["sources"].append(src)
    if unknown:
        lines = "\n".join(f"  {m}: {len(j)} job(s), e.g. {j[0]}" for m, j in sorted(unknown.items()))
        raise roster.CurriculumError(
            "technical runs of models that are not in curriculum/models.toml (add each "
            f"model string to an entry's runs_as):\n{lines}")
    return {"models": models, "skipped": dict(skipped)}


# ---------------------------------------------------------------- scoring

def tier_summary(challenges: dict, tier: int, names: list[str], policy: dict) -> dict:
    """How one condition did on one tier, and whether it meets the promotion bar."""
    cells = {v: challenges.get(challenge_id(tier, v)) for v in names}
    tried = [v for v, c in cells.items() if c]
    passed = [v for v in tried if cells[v]["passed"]]
    clean = [v for v in tried if cells[v]["passed"] == cells[v]["samples"]]
    promo = policy["promotion"]
    # min_share is written to three decimals (0.667 for two thirds), so allow
    # for the rounding: 0.667 of 9 challenges must need 6, not 7.
    need = math.ceil(promo["min_share"] * len(names) - 0.005)
    canonical_ok = "canonical" in passed or not promo["canonical_required"]
    return {"challenges": len(names), "tried": len(tried), "passed": len(passed),
            "all_samples": len(clean),
            "samples": sum(cells[v]["samples"] for v in tried),
            "samples_passed": sum(cells[v]["passed"] for v in tried),
            "canonical_passed": "canonical" in passed,
            "meets_promotion": canonical_ok and len(passed) >= need,
            "promotion_needs": need}


def build(experiments: Path, cur: roster.Curriculum, grader: Grader,
          root: Path = TASKS, workers: int = 8) -> dict:
    tiers = tier_challenges(root)
    found = collect(experiments, cur, grader, root, workers)
    out_models = {}
    for m in cur.models:
        conds = []
        for c in found["models"].get(m.id, {}).values():
            touched = sorted({int(k.split("/")[0].removeprefix("tier")) for k in c["challenges"]})
            c["tiers"] = {str(t): tier_summary(c["challenges"], t, tiers[t], cur.policy)
                          for t in touched}
            c["challenges"] = dict(sorted(c["challenges"].items()))
            conds.append(c)
        conds.sort(key=lambda c: c["label"])
        out_models[m.id] = {"conditions": conds, "highest_tier_met": highest_met(conds)}
    return {"generated": date.today().isoformat(), "toolchain": grader.toolchain,
            "tiers": {str(t): v for t, v in sorted(tiers.items())},
            "models": out_models, "skipped_tasks": dict(sorted(found["skipped"].items()))}


def highest_met(conds: list[dict]) -> int:
    """The highest tier whose promotion bar some condition meets; 0 for none."""
    return max((int(t) for c in conds for t, s in c["tiers"].items() if s["meets_promotion"]),
               default=0)


def best_condition(conds: list[dict], tier: int) -> dict | None:
    """The condition that did best on a tier: challenges passed, then samples passed."""
    on = [c for c in conds if str(tier) in c["tiers"]]
    return max(on, key=lambda c: (c["tiers"][str(tier)]["passed"],
                                  c["tiers"][str(tier)]["samples_passed"]), default=None)


# ---------------------------------------------------------------- writing

def render_markdown(data: dict, cur: roster.Curriculum) -> str:
    lines = ["# Standings", "",
             f"Generated {data['generated']} by `python -m tbd.curriculum.standings`; do not "
             "edit by hand. Every attempt is regraded under the checks in tasks/ today "
             f"(racer-check {data['toolchain']['racer_check']}). A challenge counts as passed "
             "when any of its samples passed. See curriculum/README.md.", "",
             "| Model | Status | Tier | Best condition on its tier | Challenges passed | "
             "Samples passed | Meets promotion bar |",
             "|---|---|---|---|---|---|---|"]
    for m in cur.models:
        conds = data["models"][m.id]["conditions"]
        best = best_condition(conds, m.tier)
        if best is None:
            lines.append(f"| {m.name} | {m.status} | {m.tier} | no runs yet | | | |")
            continue
        s = best["tiers"][str(m.tier)]
        lines.append(f"| {m.name} | {m.status} | {m.tier} | {best['label']} | "
                     f"{s['passed']} / {s['challenges']} | {s['samples_passed']} / {s['samples']} | "
                     f"{'yes' if s['meets_promotion'] else 'no'} |")
    for m in cur.models:
        conds = data["models"][m.id]["conditions"]
        if not conds:
            continue
        lines += ["", f"## {m.name}", ""]
        for c in conds:
            lines += [f"**{c['label']}**", "", "| Challenge | Samples passed | First attempt passed |",
                      "|---|---|---|"]
            for chal, cell in c["challenges"].items():
                lines.append(f"| {chal} | {cell['passed']} / {cell['samples']} | "
                             f"{cell['first_passed']} / {cell['samples']} |")
            lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--experiments", type=Path, default=EXPERIMENTS)
    p.add_argument("--out", type=Path, default=CURRICULUM)
    p.add_argument("--workers", type=int, default=os.cpu_count() or 4,
                   help="programs graded at once (each racer-check call uses one core)")
    args = p.parse_args(argv)
    cur = roster.load(args.out)
    grader = Grader(args.experiments / "_curriculum" / "grade-cache.json")
    try:
        data = build(args.experiments, cur, grader, workers=args.workers)
    except roster.CurriculumError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    if grader.errors:
        # Standings with a crash counted as a failure would understate a model.
        print(f"error: the checker failed on {len(grader.errors)} program(s); standings "
              "not written. Graded programs are cached, so a rerun only retries these:",
              file=sys.stderr)
        for err in sorted(grader.errors.values())[:20]:
            print(f"  {err}", file=sys.stderr)
        return 1
    (args.out / "standings.json").write_text(json.dumps(data, indent=1) + "\n")
    (args.out / "standings.md").write_text(render_markdown(data, cur))
    print(f"graded {grader.graded} program(s); wrote {args.out}/standings.json and standings.md")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
