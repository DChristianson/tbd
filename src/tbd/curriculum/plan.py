"""Write the experiment definitions for one roster model on one tier.

    python -m tbd.curriculum.plan <roster-id> --tier N [--via NAME] [--unpassed]
                                  [--budget-usd X] [--out DIR]

Writes two files to experiments.d/: curriculum-<id>-tier<N>-<date>.yaml, the
run, and the same name ending -dry.yaml, which sends one request (one sample
of the tier's canonical challenge, with no retries) to inspect before the
run's samples are spent. Dry runs are left out of the standings (policy.toml [standings]).

Every setting comes from the roster and the policy, never from the caller, so
two definitions for the same model and tier are the same wherever they were
made: the training planner (tbd-kip.9) and the ladder (tbd-kip.13) both write
their definitions here. From models.toml: the model's run table, or a `via`
route. From policy.toml: [training]'s samples and retries; [plan]'s fact
condition, mode, seed and temperature; [plan.provider.<provider>]'s settings
for how the model is served, with [plan.model.<id>]'s laid over them; and
[budget]'s per_run_usd as the spending cap (--budget-usd overrides the cap,
and nothing else).

With --unpassed, the run holds only the tier's challenges that the model has
not passed in every sample under this same condition, according to the
committed standings.json. A new fact changes the condition (its snapshot), so
after a fact changes every challenge runs again, which is what measures
whether the fact helped.

Each definition is expanded with tbd.eval.experiment before it is written, so
a definition the runner would reject is never written. An existing file is
never overwritten.
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import date
from pathlib import Path

import yaml

from tbd.curriculum import roster, standings
from tbd.eval import experiment, facts
from tbd.paths import CURRICULUM, FACTS, ROOT, TASKS

DEFINITIONS = ROOT / "experiments.d"


class PlanError(roster.CurriculumError):
    """No definition can be written for this model and tier."""


def condition(policy: dict, facts_root: Path = FACTS) -> dict:
    """The standings condition a curriculum run records (standings.condition)."""
    plan, training = policy["plan"], policy["training"]
    snap = facts.snapshot(facts.select(facts.load(facts_root), plan["facts"]))
    return {"mode": plan["mode"], "budget": training["retries"] + 1, "facts": plan["facts"],
            "fact_snapshot": snap[:12] if snap and plan["facts"] != "none" else None,
            "fix_syntax": False}


def unpassed(data: dict, model_id: str, tier: int, policy: dict,
             facts_root: Path = FACTS, root: Path = TASKS) -> list[str]:
    """The tier's challenges the model hasn't passed in every one of a full
    run's samples under the curriculum condition, in tasks/ order."""
    names = standings.tier_challenges(root).get(tier, [])
    if data.get("tiers", {}).get(str(tier)) != names:
        raise PlanError("standings.json was computed for other tier challenges than tasks/ "
                        "holds now; regenerate it (python -m tbd.curriculum.standings)")
    want = condition(policy, facts_root)
    keys = tuple(want)
    cells = {}
    for c in data.get("models", {}).get(model_id, {}).get("conditions", []):
        if all(c.get(k) == want[k] for k in keys):
            cells = c["challenges"]
    full = policy["training"]["samples"]
    done = {v for v in names
            if (cell := cells.get(standings.challenge_id(tier, v)))
            and cell["samples"] >= full and cell["passed"] == cell["samples"]}
    return [v for v in names if v not in done]


def definition(cur: roster.Curriculum, model_id: str, tier: int, *, via: str | None = None,
               variants: list[str] | None = None, budget_usd: float | None = None,
               dry: bool = False, day: str | None = None) -> dict:
    """The experiment definition, as the mapping tbd.eval.experiment reads."""
    model = cur.by_id().get(model_id)
    if model is None:
        raise PlanError(f"no model {model_id!r} in models.toml")
    if tier not in roster.TIERS:
        raise PlanError(f"tier {tier} isn't one of {roster.TIERS.start}..{roster.TIERS.stop - 1}")
    provider = model.entry(via)["provider"]
    p = cur.policy
    served = p["plan"]["provider"].get(provider)
    if served is None:
        raise PlanError(f"policy.toml has no [plan.provider.{provider}] table for {model_id}'s "
                        "provider")
    served = {**served, **p["plan"]["model"].get(model_id, {})}
    name = f"curriculum-{model_id}-tier{tier}-{day or date.today().isoformat()}"
    ref = {"roster": model_id, **({"via": via} if via else {})}
    if dry:
        variants = ["canonical"]
    return {"experiment": name + ("-dry" if dry else ""),
            "models": [ref],
            "facts": [p["plan"]["facts"]],
            "tasks": [{"id": f"tier{tier}", "variants": variants or "all"}],
            "modes": [p["plan"]["mode"]],
            "samples": 1 if dry else p["training"]["samples"],
            "seed": p["plan"]["seed"],
            "temperature": p["plan"]["temperature"],
            "retries": 0 if dry else p["training"]["retries"],
            **served,
            "parallel": 1,
            "budget_usd": float(budget_usd if budget_usd is not None
                                else p["budget"]["per_run_usd"])}


def header(defn: dict, model: roster.Model, tier: int, why: str) -> str:
    lines = [f"Tier {tier} for {model.name} ({model.id}). {why}",
             "Written by python -m tbd.curriculum.plan from curriculum/models.toml and",
             "curriculum/policy.toml; change those rather than this file.",
             "",
             f"  python -m tbd.eval.experiment experiments.d/{defn['experiment']}.yaml --dry-run"]
    return "".join(f"# {ln}".rstrip() + "\n" for ln in lines)


def write(defns: list[tuple[dict, str]], out: Path, curriculum: Path = CURRICULUM) -> list[Path]:
    """Check every (definition, header) first, then write them all, so that a
    run is never written without its dry run, or the other way round."""
    paths = []
    for defn, _ in defns:
        path = out / f"{defn['experiment']}.yaml"
        if path.exists():
            raise PlanError(f"{path} exists; definitions are never overwritten")
        try:
            experiment.expand(defn, curriculum=curriculum)
        except experiment.DefinitionError as e:
            raise PlanError(f"the runner would reject {path.name}: {e}") from None
        paths.append(path)
    out.mkdir(parents=True, exist_ok=True)
    for path, (defn, text_header) in zip(paths, defns):
        path.write_text(text_header + yaml.safe_dump(defn, sort_keys=False, width=100))
    return paths


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("model", help="the roster id, as in models.toml")
    p.add_argument("--tier", type=int, required=True)
    p.add_argument("--via", help="one of the model's via routes in models.toml")
    p.add_argument("--unpassed", action="store_true",
                   help="only the challenges not yet passed in every sample")
    p.add_argument("--budget-usd", type=float,
                   help="the spending cap, instead of policy.toml's per_run_usd")
    p.add_argument("--curriculum", type=Path, default=CURRICULUM)
    p.add_argument("--out", type=Path, default=DEFINITIONS)
    args = p.parse_args(argv)
    try:
        cur = roster.load(args.curriculum)
        if args.tier not in standings.tier_challenges():
            raise PlanError(f"tier {args.tier} has no challenges in tasks/")
        variants = None
        why = "Every challenge in the tier."
        if args.unpassed:
            data = json.loads((args.curriculum / "standings.json").read_text())
            variants = unpassed(data, args.model, args.tier, cur.policy)
            if not variants:
                raise PlanError(f"{args.model} has passed every tier {args.tier} challenge in "
                                "every sample under this condition; nothing to run")
            why = "Only the challenges not yet passed in every sample."
        kw = {"via": args.via, "budget_usd": args.budget_usd}
        run = definition(cur, args.model, args.tier, variants=variants, **kw)
        dry = definition(cur, args.model, args.tier, dry=True, **kw)
        model = cur.by_id()[args.model]
        paths = write([(run, header(run, model, args.tier, why)),
                       (dry, header(dry, model, args.tier,
                                    "One request to inspect before the run."))],
                      args.out, args.curriculum)
    except roster.CurriculumError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    for path in paths:
        print(f"wrote {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
