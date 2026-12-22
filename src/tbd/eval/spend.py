"""Spend: what an experiment's attempts cost, and the cap on it.

    python -m tbd.eval.spend estimate experiments.d/<file>.yaml

Every attempt record (attempts.jsonl) carries `cost_usd`: the Anthropic API's
token counts priced by claude_client.PRICES, or the cost OpenRouter reports.
A run with a spending cap (budget_usd) is kept under it one request at a
time. Before each request, case0 works out the most that request can cost:
its prompt at the model's input price, plus its whole max_tokens at the
output price. It sends the request only if what the experiment has spent,
plus what other jobs' requests in flight can cost, plus this one, fits in the
cap. Otherwise the job stops (tbd.eval.case0). Nothing here estimates from
history during a run.

The price comes from the model's roster entry (curriculum/models.toml), or
for an Anthropic model not on the roster, from claude_client.PRICES. A paid
model with no price can't be guarded, so a capped run of it doesn't start.

`estimate` is separate, for choosing a cap: from earlier runs of the same
models on the same tasks, it reports what a definition's jobs are likely to
cost, and the most they can cost. It is never applied to a run.

Only some providers are metered, meaning each attempt's cost is recorded:

- anthropic, priced from the token counts;
- openai-compat on OpenRouter, which reports each request's cost.

Ollama runs on our own machine and is free per request. A RunPod endpoint or
a self-hosted server bills for GPU time, which an attempt can't see, so the
cap doesn't cover it. A metered attempt with no recorded cost is counted as
unknown, and a capped job stops on it, because the cap can't be enforced
without it.
"""

from __future__ import annotations

import argparse
import fcntl
import json
import os
import socket
import sys
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path

OPENROUTER = "openrouter.ai"
# Each job's request in flight, while it is (tbd.eval.case0): its most
# possible cost, so that other jobs running side by side count it.
INFLIGHT = "inflight.json"
# Requests whose job ended before their attempt was logged (interrupted mid-
# request): each is counted at its most possible cost, since it may be billed.
UNLOGGED = "unlogged.jsonl"
# Prompt characters per token, low on purpose so that the input estimate errs
# high: English runs about 4 characters a token, assembly somewhat fewer.
CHARS_PER_TOKEN = 3
# Tokens a request adds beyond its messages' text (roles, formatting, the
# tokenizer's own markers).
OVERHEAD_TOKENS = 500


def metered(provider: str, base_url: str | None = None) -> bool:
    """Whether each attempt with this provider records what it cost."""
    return provider == "anthropic" or (provider == "openai-compat"
                                       and OPENROUTER in (base_url or ""))


# ---------------------------------------------------------------- prices

@lru_cache(maxsize=None)
def _roster_prices(curriculum: Path | None) -> dict[str, tuple[float, float]]:
    from tbd.curriculum import roster
    cur = roster.load(curriculum) if curriculum else roster.load()
    return {name: m.price for m in cur.models if m.price for name in m.runs_as}


def price_for(provider: str, model: str,
              curriculum: Path | None = None) -> tuple[float, float] | None:
    """Dollars per million (input, output) tokens for a model string, from its
    roster entry or, for an Anthropic model, claude_client.PRICES; else None."""
    price = _roster_prices(curriculum).get(model)
    if price is None and provider == "anthropic":
        from tbd.eval.claude_client import PRICES
        price = PRICES.get(model)
    return price


def request_ceiling(price: tuple[float, float], messages: list[dict], max_tokens: int) -> float:
    """The most one request can cost: its messages as input, erring high, and
    every token of max_tokens as output (thinking counts as output)."""
    chars = sum(len(m["content"]) if isinstance(m.get("content"), str)
                else len(json.dumps(m.get("content"))) for m in messages)
    input_tokens = chars // CHARS_PER_TOKEN + OVERHEAD_TOKENS
    return (input_tokens * price[0] + max_tokens * price[1]) / 1e6


# ---------------------------------------------------------------- what was spent

@dataclass
class Spent:
    usd: float = 0.0
    attempts: int = 0
    # Metered attempts that recorded no cost: the cap can't account for them.
    unknown: int = 0
    # The most other jobs' requests in flight can cost (Ledger.spent).
    in_flight: float = 0.0

    def add(self, record: dict) -> None:
        self.attempts += 1
        cost = record.get("cost_usd")
        ceiling = record.get("cost_ceiling_usd")
        if isinstance(cost, (int, float)) and not isinstance(cost, bool):
            self.usd += cost
        elif isinstance(ceiling, (int, float)) and not isinstance(ceiling, bool):
            # A paid request with no recorded cost (a timeout, say) may still be
            # billed: count it at the most it could cost.
            self.usd += ceiling
        elif record.get("metered", record.get("provider") == "anthropic"):
            # case0 writes `metered` on each attempt; older records lack it, and
            # of those only the Anthropic API's were metered.
            self.unknown += 1


@contextmanager
def locked(exp_dir: Path):
    """Hold the experiment's budget lock, so that checking the cap and
    reserving a request happen as one step: two jobs side by side can't both
    see room for one request and both send."""
    exp_dir.mkdir(parents=True, exist_ok=True)
    with open(exp_dir / ".budget.lock", "a") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(f, fcntl.LOCK_UN)


def reserve(job_dir: Path, usd: float, timeout_s: float) -> None:
    """Record the job's request in flight, its most possible cost, and how
    long it may take (the request timeout)."""
    tmp = job_dir / (INFLIGHT + ".tmp")
    tmp.write_text(json.dumps({"usd": usd, "pid": os.getpid(), "host": socket.gethostname(),
                               "since": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                               "timeout_s": timeout_s}))
    os.replace(tmp, job_dir / INFLIGHT)


def release(job_dir: Path) -> None:
    """The job's request is over and its cost is in the attempt log."""
    (job_dir / INFLIGHT).unlink(missing_ok=True)


def abandon(job_dir: Path) -> None:
    """The job is ending with a request whose attempt was never logged (it was
    interrupted mid-request). The request may still be billed, so its most
    possible cost moves from the reservation to unlogged.jsonl, where it
    counts for good. Does nothing if no request is in flight."""
    try:
        r = json.loads((job_dir / INFLIGHT).read_text())
    except (OSError, json.JSONDecodeError):
        return
    with open(job_dir / UNLOGGED, "a") as f:
        f.write(json.dumps({"cost_ceiling_usd": r.get("usd"), "since": r.get("since"),
                            "reason": "the job ended before this request's attempt was logged"})
                + "\n")
    release(job_dir)


# A reservation older than its request timeout times this (plus a minute) is
# from a job that is gone, wherever it ran.
STALE_FACTOR = 2


def _live(reservation: dict) -> bool:
    """False for a reservation from a job that is gone: older than its request
    could take, or left by a process on this host that has ended."""
    try:
        since = datetime.fromisoformat(reservation["since"])
        limit = float(reservation.get("timeout_s") or 0) * STALE_FACTOR + 60
        if reservation.get("timeout_s") and (datetime.now(timezone.utc) - since).total_seconds() > limit:
            return False
    except (KeyError, TypeError, ValueError):
        pass
    if reservation.get("host") != socket.gethostname():
        return True
    try:
        os.kill(int(reservation.get("pid")), 0)
    except ProcessLookupError:
        return False
    except (PermissionError, TypeError, ValueError):
        return True
    return True


@dataclass
class Ledger:
    """The spending recorded in an experiment folder, read incrementally:
    each call reads only what jobs have appended since the last one."""
    exp_dir: Path
    _seen: dict = field(default_factory=dict)   # attempts.jsonl -> (offset, Spent)

    def spent(self, own: Path | None = None) -> Spent:
        """What the folder's attempts cost, and in `in_flight` what the
        requests other jobs (not `own`) have out can cost at most."""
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
        for f in (self.exp_dir / "jobs").glob(f"*/{UNLOGGED}"):
            try:
                lines = f.read_text().splitlines()
            except OSError:
                continue
            for line in lines:
                try:
                    total.usd += float(json.loads(line).get("cost_ceiling_usd") or 0.0)
                except (json.JSONDecodeError, TypeError, ValueError):
                    continue
        for f in (self.exp_dir / "jobs").glob(f"*/{INFLIGHT}"):
            if own is not None and f.parent == own:
                continue
            try:
                r = json.loads(f.read_text())
            except (OSError, json.JSONDecodeError):
                continue
            if _live(r):
                total.in_flight += float(r.get("usd") or 0.0)
        return total


class BudgetReached(Exception):
    """The next request could take the experiment past its cap, or spending
    can't be counted."""


def check(ledger: Ledger, cap_usd: float, next_usd: float = 0.0, own: Path | None = None) -> None:
    """Raise BudgetReached unless a request that costs at most `next_usd` fits
    in the cap, beside what is spent and what other jobs have in flight. With
    next_usd 0 (the runner, before starting a job), only whether anything is
    left."""
    s = ledger.spent(own)
    if s.unknown:
        raise BudgetReached(f"budget: {s.unknown} paid attempt(s) recorded no cost, so the "
                            f"cap of ${cap_usd:.2f} can't be enforced (${s.usd:.2f} counted)")
    committed = s.usd + s.in_flight
    flight = f" and ${s.in_flight:.2f} in flight" if s.in_flight else ""
    if next_usd == 0.0 and committed >= cap_usd:
        raise BudgetReached(f"budget: spent ${s.usd:.2f}{flight} of the ${cap_usd:.2f} cap")
    if next_usd and committed + next_usd > cap_usd:
        raise BudgetReached(f"budget: the next request could cost up to ${next_usd:.2f}, and "
                            f"${s.usd:.2f} is spent{flight}, against the ${cap_usd:.2f} cap")


# ---------------------------------------------------------------- estimate (not used in a run)

def attempts_upper(samples: int, mode: str, retries: int) -> int:
    """The most attempts a job can make: every sample uses every retry."""
    return samples * (1 if mode == "one-shot" else 1 + retries)


# A (task, mode) needs this many samples in a model's history before an
# estimate for another task leans on it.
MIN_SAMPLES = 5


def history(experiments: Path, models: set[str]) -> dict[str, dict[tuple, tuple[float, int]]]:
    """Mean recorded cost per sample, and the samples it is from, for each of
    `models` (requested model strings) by (task, mode), over every saved
    experiment: {model: {(task, mode): (mean, samples)}}. A sample's cost is
    the sum of its attempts, so it reflects how many retries samples took.
    A job is read only if its config.json names one of the models."""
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
        per_sample: dict[int, float] = {}
        for line in lines:
            try:
                rec = json.loads(line)
            except json.JSONDecodeError:
                continue
            cost = rec.get("cost_usd")
            if isinstance(cost, (int, float)) and not isinstance(cost, bool):
                per_sample[rec.get("sample")] = per_sample.get(rec.get("sample"), 0.0) + cost
        acc = sums.setdefault(model, {}).setdefault((cfg.get("task"), cfg.get("mode")), [0.0, 0])
        acc[0] += sum(per_sample.values())
        acc[1] += len(per_sample)
    return {model: {k: (a[0] / a[1], a[1]) for k, a in by.items() if a[1]}
            for model, by in sums.items()}


def estimate(defn_path: Path, experiments: Path) -> str:
    """For choosing a cap: each model's likely cost from history, and its
    most possible cost from its price, for the definition's jobs."""
    from tbd.eval import case0, experiment, facts, tasks
    defn, jobs = experiment.load(defn_path)
    rows: dict[str, dict] = {}
    for job in jobs:
        ns = case0.build_parser().parse_args(job.argv("x", Path(".")))
        paid = metered(job.provider, ns.base_url)
        r = rows.setdefault(job.model, {"paid": paid, "price": price_for(job.provider, job.model),
                                        "jobs": [], "likely": 0.0, "basis": [], "unknown": 0,
                                        "most": 0.0})
        r["jobs"].append((job, ns))
    hist = history(experiments, {m for m, r in rows.items() if r["paid"]})
    lines = [f"Estimate for {defn_path} (from earlier runs; not applied to any run)"]
    total_likely = total_most = 0.0
    for model, r in rows.items():
        if not r["paid"]:
            lines.append(f"  {model}: not metered (free, or billed by GPU time)")
            continue
        h = hist.get(model, {})
        for job, ns in r["jobs"]:
            n = attempts_upper(ns.samples, job.mode, ns.retries)
            if r["price"]:
                # The first message; a retry also carries earlier replies, so
                # its prompt is longer: count each retry's prompt as the first
                # message plus one whole earlier reply per attempt before it.
                first = facts.with_facts(tasks.load(job.task, job.variant).prompt,
                                         facts.select(facts.load(), job.facts))
                out_tokens = case0.effective_max_tokens(ns)
                per_sample = n // ns.samples
                for k in range(per_sample):
                    prompt = [{"content": first}, {"content": "x" * (k * out_tokens
                                                                    * CHARS_PER_TOKEN)}]
                    r["most"] += ns.samples * request_ceiling(r["price"], prompt, out_tokens)
            key = (job.task, job.mode)
            if key not in h:
                same_mode = {k: v for k, v in h.items() if k[1] == job.mode and v[1] >= MIN_SAMPLES}
                key = max(same_mode, key=lambda k: same_mode[k][0]) if same_mode else None
            if key is None:
                r["unknown"] += ns.samples
                continue
            per, seen = h[key]
            r["likely"] += per * ns.samples
            note = f"{key[0]}: ${per:.4f} a sample, from {seen}"
            if note not in r["basis"]:
                r["basis"].append(note)
        likely = f"likely ${r['likely']:.2f}" + (f" ({'; '.join(r['basis'])})" if r["basis"] else "")
        if r["unknown"]:
            likely += f", plus {r['unknown']} sample(s) with no history"
        most = f"at most ${r['most']:.2f}" if r["price"] else "no price: a capped run won't start"
        lines.append(f"  {model}: {likely}; {most}")
        total_likely += r["likely"]
        total_most += r["most"]
    lines.append(f"  total: likely ${total_likely:.2f}, at most ${total_most:.2f}"
                 " (every sample using every retry, every reply as long as max_tokens)")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = p.add_subparsers(dest="command", required=True)
    e = sub.add_parser("estimate", help="what a definition's jobs are likely to cost, and at most")
    e.add_argument("definition", type=Path)
    e.add_argument("--experiments", type=Path, default=None,
                   help="where earlier runs are (default: experiments/)")
    args = p.parse_args(argv)
    from tbd.paths import ROOT
    try:
        print(estimate(args.definition, args.experiments or ROOT / "experiments"))
    except (OSError, ValueError) as err:
        print(f"spend estimate: {err}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
