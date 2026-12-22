"""Spend: what an experiment's attempts have cost, and the cap on it.

Every attempt record (attempts.jsonl) carries `cost_usd`: the Anthropic API's
token counts priced by claude_client.PRICES, or the cost OpenRouter reports.
This module adds those up and estimates what a run will cost before it
starts, so that the experiment runner can refuse a run over its cap and case0
can stop a job once the experiment's spending reaches it (bead tbd-kip.6).

Only some providers are metered, meaning each attempt's cost is recorded:

- anthropic, priced from the token counts;
- openai-compat on OpenRouter, which reports each request's cost.

Ollama runs on our own machine and is free per request. A RunPod endpoint or
a self-hosted server bills for GPU time, which an attempt can't see, so the
cap doesn't cover it. A metered attempt with no recorded cost (a model missing
from the price table, say) is counted as unknown, and a capped job stops on
it, because the cap can't be enforced without it.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

OPENROUTER = "openrouter.ai"


def metered(provider: str, base_url: str | None = None) -> bool:
    """Whether each attempt with this provider records what it cost."""
    return provider == "anthropic" or (provider == "openai-compat"
                                       and OPENROUTER in (base_url or ""))


@dataclass
class Spent:
    usd: float = 0.0
    attempts: int = 0
    # Metered attempts that recorded no cost: the cap can't account for them.
    unknown: int = 0

    def add(self, record: dict) -> None:
        self.attempts += 1
        cost = record.get("cost_usd")
        if isinstance(cost, (int, float)) and not isinstance(cost, bool):
            self.usd += cost
        elif record.get("metered", record.get("provider") == "anthropic"):
            # case0 writes `metered` on each attempt; older records lack it, and
            # of those only the Anthropic API's were metered.
            self.unknown += 1


@dataclass
class Ledger:
    """The spending recorded in an experiment folder, read incrementally:
    each call reads only what jobs have appended since the last one."""
    exp_dir: Path
    _seen: dict = field(default_factory=dict)   # attempts.jsonl -> (offset, Spent)

    def spent(self) -> Spent:
        total = Spent()
        for log in sorted((self.exp_dir / "jobs").glob("*/attempts.jsonl")):
            offset, sub = self._seen.get(log, (0, Spent()))
            try:
                with open(log, "rb") as f:
                    f.seek(offset)
                    data = f.read()
            except OSError:
                continue
            # Only whole lines: a job may be writing the last one right now.
            end = data.rfind(b"\n") + 1
            for line in data[:end].splitlines():
                if line.strip():
                    try:
                        sub.add(json.loads(line))
                    except json.JSONDecodeError:
                        continue
            self._seen[log] = (offset + end, sub)
            total.usd += sub.usd
            total.attempts += sub.attempts
            total.unknown += sub.unknown
        return total


class BudgetReached(Exception):
    """The experiment's spending reached its cap, or can't be counted."""


def check(ledger: Ledger, cap_usd: float) -> None:
    """Raise BudgetReached if the experiment may not make another attempt."""
    s = ledger.spent()
    if s.unknown:
        raise BudgetReached(f"budget: {s.unknown} paid attempt(s) recorded no cost, so the "
                            f"cap of ${cap_usd:.2f} can't be enforced (${s.usd:.2f} counted)")
    if s.usd >= cap_usd:
        raise BudgetReached(f"budget: spent ${s.usd:.2f} of the ${cap_usd:.2f} cap")


# ---------------------------------------------------------------- estimates

def attempts_upper(samples: int, mode: str, retries: int) -> int:
    """The most attempts a job can make: every sample uses every retry."""
    return samples * (1 if mode == "one-shot" else 1 + retries)


def history(experiments: Path, models: set[str]) -> dict[str, dict]:
    """Recorded cost per attempt for each of `models` (requested model strings)
    over every saved experiment: {model: {"all": (mean, n), "tasks": {task:
    (mean, n)}}}. Costs differ a lot between tasks (a sprite is a short reply,
    a program a long one), so an estimate should use the same task's figure
    where there is one. A job is read only if its config.json names a model."""
    sums: dict[str, dict] = {}
    for config in experiments.glob("*/jobs/*/config.json"):
        try:
            cfg = json.loads(config.read_text())
        except (OSError, json.JSONDecodeError):
            continue
        model = cfg.get("model")
        if model not in models:
            continue
        try:
            lines = (config.parent / "attempts.jsonl").read_text().splitlines()
        except OSError:
            continue
        for line in lines:
            try:
                cost = json.loads(line).get("cost_usd")
            except json.JSONDecodeError:
                continue
            if isinstance(cost, (int, float)) and not isinstance(cost, bool):
                m = sums.setdefault(model, {"all": [0.0, 0], "tasks": {}})
                for acc in (m["all"], m["tasks"].setdefault(cfg.get("task"), [0.0, 0])):
                    acc[0] += cost
                    acc[1] += 1
    mean = lambda acc: (acc[0] / acc[1], acc[1])   # noqa: E731
    return {model: {"all": mean(m["all"]), "tasks": {t: mean(a) for t, a in m["tasks"].items()}}
            for model, m in sums.items()}
