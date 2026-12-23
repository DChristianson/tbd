"""Load and validate the curriculum's hand-edited files (curriculum/README.md).

    models.toml     [[model]]    the roster: every model we track, with its status
    findings.toml   [[finding]]  what a review learned from a training cycle
    external.toml   [[result]]   results someone else measured, never pooled with ours
    policy.toml                  the numbers people decide: promotion, stop, budget, scout

Each loader raises CurriculumError, naming the file and entry, on anything
README.md doesn't allow, so that a bad edit fails a test instead of a run.
"""

from __future__ import annotations

import re
import tomllib
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

from tbd.paths import CURRICULUM

STATUSES = ("candidate", "student", "stopped", "graduated")
KINDS = ("failure", "success")
TIERS = range(1, 9)
MODEL_ID = re.compile(r"^[a-z0-9][a-z0-9.\-]*$")
FINDING_ID = re.compile(r"^N\d{3,}$")
# A finding's outcome: still open, a fact, a bead, or dropped with a reason.
OUTCOME = re.compile(r"^(open|fact:F\d{3,}|bead:[a-z0-9]+-[a-z0-9.]+|dropped: .+)$")


class CurriculumError(ValueError):
    """A curriculum file that doesn't follow curriculum/README.md."""


@dataclass(frozen=True)
class Model:
    id: str
    name: str
    open_weights: bool
    runs_as: tuple[str, ...]
    status: str
    tier: int
    since: str
    decided_by: str
    note: str = ""
    # How to run the model: an experiment definition's model entry
    # (provider, model and settings). `run` is the default; `via` holds named
    # alternatives, such as the same model through OpenRouter.
    run: dict | None = None
    via: dict = field(default_factory=dict)
    # Dollars per million (input, output) tokens; None for a free model.
    price: tuple[float, float] | None = None

    def entry(self, via: str | None = None) -> dict:
        """The model entry to run this model with, by default or `via` a route."""
        if via is None:
            if self.run is None:
                raise CurriculumError(f"model {self.id}: has no run table in models.toml")
            return dict(self.run)
        if via not in self.via:
            raise CurriculumError(f"model {self.id}: no via.{via} table in models.toml"
                                  f" (has {sorted(self.via) or 'none'})")
        return dict(self.via[via])


@dataclass(frozen=True)
class Finding:
    id: str
    models: tuple[str, ...]
    tier: int
    kind: str
    pattern: str
    evidence: tuple[str, ...]
    outcome: str


@dataclass(frozen=True)
class External:
    model: str
    source: str
    date: str
    tier: int
    challenges_passed: int
    challenges: int
    samples_per_challenge: int
    attempts_per_sample: int
    cost_usd: float | None = None
    note: str = ""


@dataclass
class Curriculum:
    models: list[Model]
    findings: list[Finding] = field(default_factory=list)
    external: list[External] = field(default_factory=list)
    policy: dict = field(default_factory=dict)

    def by_id(self) -> dict[str, Model]:
        return {m.id: m for m in self.models}

    def by_run_name(self) -> dict[str, Model]:
        """The roster entry for each model string that saved runs record."""
        return {name: m for m in self.models for name in m.runs_as}


# ---------------------------------------------------------------- checks

def _read(path: Path) -> dict:
    try:
        with open(path, "rb") as f:
            return tomllib.load(f)
    except FileNotFoundError:
        raise CurriculumError(f"{path.name}: missing") from None
    except tomllib.TOMLDecodeError as e:
        raise CurriculumError(f"{path.name}: {e}") from None


def _fields(raw: dict, required: tuple, optional: tuple, where: str) -> None:
    missing = [f for f in required if f not in raw]
    extra = sorted(set(raw) - set(required) - set(optional))
    if missing or extra:
        raise CurriculumError(f"{where}: missing {missing}, unknown {extra}")


def _text(raw: dict, key: str, where: str) -> str:
    v = raw[key]
    if not isinstance(v, str) or not v.strip():
        raise CurriculumError(f"{where}: {key} must be a non-empty string")
    return v


def _int(raw: dict, key: str, where: str, allowed=None) -> int:
    v = raw[key]
    if isinstance(v, bool) or not isinstance(v, int) or (allowed is not None and v not in allowed):
        raise CurriculumError(f"{where}: {key} must be an integer"
                              + (f" in {allowed.start}..{allowed.stop - 1}" if allowed else ""))
    return v


def _date(raw: dict, key: str, where: str) -> str:
    v = raw[key]
    if isinstance(v, date):
        return v.isoformat()
    try:
        return date.fromisoformat(v).isoformat()
    except (TypeError, ValueError):
        raise CurriculumError(f"{where}: {key} must be a date (YYYY-MM-DD)") from None


def _strings(raw: dict, key: str, where: str) -> tuple[str, ...]:
    v = raw[key]
    if not isinstance(v, list) or not v or not all(isinstance(s, str) and s.strip() for s in v):
        raise CurriculumError(f"{where}: {key} must be a non-empty list of strings")
    return tuple(v)


def _run(raw, runs_as: tuple[str, ...], where: str) -> dict:
    """A run table: an experiment model entry whose model is one of runs_as, so
    that its saved runs are counted for this roster entry."""
    if not isinstance(raw, dict):
        raise CurriculumError(f"{where}: must be a table")
    for key in ("provider", "model"):
        if not isinstance(raw.get(key), str) or not raw[key].strip():
            raise CurriculumError(f"{where}: {key} must be a non-empty string")
    if raw["model"] not in runs_as:
        raise CurriculumError(f"{where}: model {raw['model']!r} must be one of runs_as {list(runs_as)}")
    return dict(raw)


def _price(raw, where: str) -> tuple[float, float]:
    """A price table: dollars per million input and output tokens."""
    if not isinstance(raw, dict) or set(raw) != {"input", "output"}:
        raise CurriculumError(f"{where}: must be {{ input = <dollars>, output = <dollars> }}")
    vals = []
    for key in ("input", "output"):
        v = raw[key]
        if isinstance(v, bool) or not isinstance(v, (int, float)) or v < 0:
            raise CurriculumError(f"{where}: {key} must be a number >= 0")
        vals.append(float(v))
    return vals[0], vals[1]


def _model(raw: dict, where: str) -> Model:
    _fields(raw, ("id", "name", "open_weights", "runs_as", "status", "tier", "since",
                  "decided_by"), ("note", "run", "via", "price"), where)
    mid = _text(raw, "id", where)
    if not MODEL_ID.match(mid):
        raise CurriculumError(f"{where}: id {mid!r} must be lower case letters, digits, '.' and '-'")
    if raw["status"] not in STATUSES:
        raise CurriculumError(f"{where}: status {raw['status']!r} not in {STATUSES}")
    if not isinstance(raw["open_weights"], bool):
        raise CurriculumError(f"{where}: open_weights must be true or false")
    runs_as = _strings(raw, "runs_as", where)
    run = _run(raw["run"], runs_as, f"{where}: run") if "run" in raw else None
    via = raw.get("via", {})
    if not isinstance(via, dict):
        raise CurriculumError(f"{where}: via must be a table of run tables")
    via = {name: _run(v, runs_as, f"{where}: via.{name}") for name, v in via.items()}
    price = _price(raw["price"], f"{where}: price") if "price" in raw else None
    return Model(id=mid, name=_text(raw, "name", where), open_weights=raw["open_weights"],
                 runs_as=runs_as, status=raw["status"], price=price,
                 tier=_int(raw, "tier", where, TIERS), since=_date(raw, "since", where),
                 decided_by=_text(raw, "decided_by", where), note=raw.get("note", ""),
                 run=run, via=via)


def _finding(raw: dict, where: str) -> Finding:
    _fields(raw, ("id", "models", "tier", "kind", "pattern", "evidence", "outcome"), (), where)
    fid = _text(raw, "id", where)
    if not FINDING_ID.match(fid):
        raise CurriculumError(f"{where}: id {fid!r} isn't N followed by digits")
    if raw["kind"] not in KINDS:
        raise CurriculumError(f"{where}: kind {raw['kind']!r} not in {KINDS}")
    if not isinstance(raw["outcome"], str) or not OUTCOME.match(raw["outcome"]):
        raise CurriculumError(f"{where}: outcome must be 'open', 'fact:F...', 'bead:<id>' "
                              "or 'dropped: <reason>'")
    return Finding(id=fid, models=_strings(raw, "models", where),
                   tier=_int(raw, "tier", where, TIERS), kind=raw["kind"],
                   pattern=_text(raw, "pattern", where),
                   evidence=_strings(raw, "evidence", where), outcome=raw["outcome"])


def _external(raw: dict, where: str) -> External:
    _fields(raw, ("model", "source", "date", "tier", "challenges_passed", "challenges",
                  "samples_per_challenge", "attempts_per_sample"), ("cost_usd", "note"), where)
    cost = raw.get("cost_usd")
    if cost is not None and (isinstance(cost, bool) or not isinstance(cost, (int, float))
                             or cost < 0):
        raise CurriculumError(f"{where}: cost_usd must be a number >= 0")
    ext = External(model=_text(raw, "model", where), source=_text(raw, "source", where),
                   date=_date(raw, "date", where), tier=_int(raw, "tier", where, TIERS),
                   challenges_passed=_int(raw, "challenges_passed", where),
                   challenges=_int(raw, "challenges", where),
                   samples_per_challenge=_int(raw, "samples_per_challenge", where),
                   attempts_per_sample=_int(raw, "attempts_per_sample", where),
                   cost_usd=None if cost is None else float(cost), note=raw.get("note", ""))
    if not 0 <= ext.challenges_passed <= ext.challenges:
        raise CurriculumError(f"{where}: challenges_passed must be between 0 and challenges")
    return ext


POLICY = {
    "promotion": {"canonical_required": bool, "min_share": float},
    "training": {"samples": int, "retries": int},
    "stop": {"cycles_without_gain": int},
    "budget": {"per_run_usd": float, "per_month_usd": float},
    "scout": {"max_output_usd_per_mtok": float, "min_context": int,
              "families_passed_tier1": bool},
    "standings": {"exclude_experiments": list},
    "plan": {"facts": str, "mode": str, "seed": int, "temperature": float, "provider": dict,
             "model": dict},
}


def _policy(raw: dict) -> dict:
    where = "policy.toml"
    _fields(raw, tuple(POLICY), (), where)
    for section, keys in POLICY.items():
        _fields(raw[section], tuple(keys), (), f"{where} [{section}]")
        for key, kind in keys.items():
            v = raw[section][key]
            ok = (isinstance(v, kind) and not (kind is int and isinstance(v, bool))
                  or kind is float and isinstance(v, int) and not isinstance(v, bool))
            if not ok:
                raise CurriculumError(f"{where} [{section}] {key} must be {kind.__name__}")
    if not 0 < raw["promotion"]["min_share"] <= 1:
        raise CurriculumError(f"{where} [promotion] min_share must be in (0, 1]")
    for kind in ("provider", "model"):
        for name, settings in raw["plan"][kind].items():
            if not isinstance(settings, dict) or not all(
                    isinstance(v, (str, int, float, bool)) for v in settings.values()):
                raise CurriculumError(f"{where} [plan.{kind}.{name}] must be a table of "
                                      "single values (experiment settings)")
    if raw["budget"]["per_run_usd"] > raw["budget"]["per_month_usd"]:
        raise CurriculumError(f"{where} [budget] per_run_usd can't exceed per_month_usd")
    return raw


def _entries(path: Path, table: str, check) -> list:
    data = _read(path)
    if set(data) - {table}:
        raise CurriculumError(f"{path.name}: only [[{table}]] tables are allowed")
    return [check(raw, f"{path.name} {table} #{i + 1}") for i, raw in enumerate(data.get(table, []))]


def load(root: Path = CURRICULUM) -> Curriculum:
    """All four files, validated against each other."""
    models = _entries(root / "models.toml", "model", _model)
    findings = _entries(root / "findings.toml", "finding", _finding)
    external = _entries(root / "external.toml", "result", _external)
    policy = _policy(_read(root / "policy.toml"))

    ids, names = set(), {}
    for m in models:
        if m.id in ids:
            raise CurriculumError(f"models.toml: duplicate id {m.id}")
        ids.add(m.id)
        for n in m.runs_as:
            if n in names:
                raise CurriculumError(f"models.toml: {n!r} is in runs_as of both "
                                      f"{names[n]} and {m.id}")
            names[n] = m.id
    seen = set()
    for f in findings:
        if f.id in seen:
            raise CurriculumError(f"findings.toml: duplicate id {f.id}")
        seen.add(f.id)
        unknown = [m for m in f.models if m not in ids]
        if unknown:
            raise CurriculumError(f"findings.toml {f.id}: models not in the roster: {unknown}")
    unknown = sorted(set(policy["plan"]["model"]) - ids)
    if unknown:
        raise CurriculumError(f"policy.toml [plan.model]: not in the roster: {unknown}")
    for e in external:
        if e.model not in ids:
            raise CurriculumError(f"external.toml: model {e.model!r} is not in the roster")
    return Curriculum(models, findings, external, policy)


# ---------------------------------------------------------------- model entries

# Keys of a roster reference that are not settings of the model entry.
REFERENCE_KEYS = ("roster", "via")


def resolve_entry(entry, cur: Curriculum | None = None, root: Path = CURRICULUM):
    """A model entry, with a roster reference replaced by the roster's entry.

    A reference is {roster: <id>}, with an optional `via: <name>` for one of
    the model's alternative routes, and any settings that override the
    roster's for this use (max_tokens, say). It can't override provider or
    model, which would make it a different model: name a `via` instead.
    Anything without a `roster` key is returned as it is. `cur` is the loaded
    curriculum, read from `root` when not given."""
    if not isinstance(entry, dict) or "roster" not in entry:
        return entry
    ref = str(entry["roster"])
    clash = sorted({"provider", "model"} & set(entry))
    if clash:
        raise CurriculumError(f"roster reference {ref}: can't set {clash}; "
                              "add a via table to models.toml instead")
    cur = cur or load(root)
    model = cur.by_id().get(ref)
    if model is None:
        raise CurriculumError(f"roster reference {ref!r}: no such id in models.toml")
    resolved = model.entry(entry.get("via"))
    resolved.update({k: v for k, v in entry.items() if k not in REFERENCE_KEYS})
    return resolved
