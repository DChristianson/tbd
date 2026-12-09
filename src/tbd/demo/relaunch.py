"""Relaunch: run a debugging agent's recommendation against the coding model
that failed (tbd-ugo.13.7).

A recommendation is worth something only if the model that failed then
succeeds with it. So a done request (tbd.demo.debug) whose recommendation
has facts with a fix that passed the server's own check, or a revised
prompt, can be launched: a new demo run of one game, by the same model, for
the same idea, with the same seed as the game it repeats, given

    facts    the recommended facts, as reference notes before the prompt the
             model was first sent (inputs/prompt.txt, so any notes it had
             then are still there)
    prompt   the revised prompt in place of that one
    both     the recommended facts before the revised prompt

What the model is sent, and how the facts reach it. The facts are not
written into the repository's facts/, because a person accepts each fact
into the store first (tbd-ugo.13.4), and store facts reach every later run.
Instead the relaunch's run folder holds its own store, facts/agent.toml,
with the recommended facts as agent_discovered facts, and the run's agents
are sent that folder as facts/ in place of the checkout's
(podagent.make_bundle). The run uses the "agent" condition, so the model
gets exactly those facts as its "Reference notes" block, and the job records
their ids and snapshot as any run records its facts. They are numbered from
F9001 (FIRST_ID) so they never look like the store's ids. Without facts the
condition is "none": the prompt is sent as it is, because inputs/prompt.txt
and a revised prompt already hold the notes the model was given.

Keeping it apart from the eval's results. A relaunch is a run of its own,
experiments/relaunch-<time>-<hex>/, and never a demo-* run, so the tools that
read the demo runs (experiments/demo-*) never pool it with the models' own
games. Its run.json says what it is ("relaunch": the request, its run, what
was used), and the pages label it as debugger-assisted.

Linked both ways. The relaunch's run.json names its request, and the
request's folder gets relaunches.json, a list of the runs launched from it
(outcomes reads each one's result back from its run folder).

A relaunch is an ordinary demo run in every other way: it follows the
one-run-at-a-time rule (runs.Runs.relaunch), and the original run's retries,
syntax fixing and time limit.
"""

from __future__ import annotations

import json
import secrets
from datetime import datetime, timezone
from pathlib import Path

from tbd.demo import debug
from tbd.demo import runs
from tbd.eval import facts

LOG = "relaunches.json"
FIRST_ID = 9001
# A relaunch's facts are proposals no one has reviewed: they get the licence
# and confidence that say so. They are never written into the store; the
# review step (tbd-ugo.13.4) gives an accepted fact its own.
LICENSE = "not reviewed: proposed by the debugging agent"
CONFIDENCE = 0.5
# A fact's cites may not be empty; a fact the agent cited nothing for is
# still backed by the server's check of its fix.
CHECKED_FIX = "the demo server's check of the fix (verify/verification.json)"


def new_run_id(now: datetime | None = None) -> str:
    now = now or datetime.now(timezone.utc)
    return f"relaunch-{now:%Y%m%dT%H%M%SZ}-{secrets.token_hex(2)}"


def _read(path: Path, default=None):
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return default


def options(request_dir: Path) -> dict:
    """What a request can be relaunched with: "facts" when its recommendation
    has facts and the server's check of their fix passed, "prompt" when it
    has a revised prompt. Both false until the request is done."""
    if (_read(request_dir / "status.json", {}) or {}).get("state") != debug.DONE:
        return {"facts": False, "prompt": False}
    rec = _read(request_dir / "out" / "recommendation.json", {}) or {}
    verified = (_read(request_dir / "verify" / "verification.json", {}) or {}).get("passed")
    return {"facts": bool(rec.get("facts")) and verified is True,
            "prompt": bool((rec.get("prompt") or {}).get("text"))}


def proposed_facts(request_dir: Path, recommendation: dict) -> list[facts.Fact]:
    """The recommendation's facts as agent_discovered facts, numbered from
    FIRST_ID, with the request as where they were found."""
    request = _read(request_dir / "request.json", {})
    status = _read(request_dir / "status.json", {}) or {}
    found_in = f"{request['run']}/{request['id']}"
    found_by = " ".join(str(x) for x in (status.get("backend"), status.get("model")) if x) \
        or "unknown"
    return [facts.Fact(fact_id=f"F{FIRST_ID + n}", text=" ".join(f["text"].split()),
                       source_type=facts.AGENT, source_ref=f"{request['run']}/debug/{request['id']}",
                       license=LICENSE, confidence=CONFIDENCE, found_by=found_by,
                       cites=tuple(c for c in f.get("citations") or [] if str(c).strip())
                       or (CHECKED_FIX,), found_in=found_in)
            for n, f in enumerate(recommendation["facts"])]


def launch(request_dir: Path, pool: dict, out: Path, use_facts: bool, use_prompt: bool,
           run_id: str | None = None) -> dict:
    """Write the relaunch's run folder (runs.create_run) and record it in the
    request's relaunches.json. Nothing is sent: the caller collects the run
    (runs.Runs.relaunch). Returns run.json's content; raises
    runs.ConfigError when the request can't be launched that way."""
    request_dir = Path(request_dir)
    request = _read(request_dir / "request.json")
    if not request:
        raise runs.ConfigError("no such request")
    if not (use_facts or use_prompt):
        raise runs.ConfigError("choose the facts, the prompt or both")
    offered = options(request_dir)
    if use_facts and not offered["facts"]:
        raise runs.ConfigError("this request has no facts whose fix passed the server's check")
    if use_prompt and not offered["prompt"]:
        raise runs.ConfigError("this request has no revised prompt")
    try:
        rec = debug.check_recommendation(request_dir / "out")
    except debug.RequestError as e:
        raise runs.ConfigError(str(e)) from None
    game = request["game"]
    source = _read(request_dir.parent.parent / "run.json", {}) or {}
    entry = next((m for m in pool["models"] if m["name"] == game["model"]), None)
    if entry is None or str(entry["entry"]["model"]) != game["model_id"]:
        raise runs.ConfigError(f"the pool has no {game['model']} running {game['model_id']}, "
                               "the model that failed")
    if use_prompt:
        prompt = rec["prompt"]["text"]
    else:
        first = request_dir / "inputs" / "prompt.txt"
        if not first.is_file():
            raise runs.ConfigError("the request has no inputs/prompt.txt to send again")
        prompt = first.read_text()
    chosen = proposed_facts(request_dir, rec) if use_facts else []
    old = source.get("config") or {}
    config = {"ideas": [game["idea_text"]], "models": [game["model"]], "samples": 1,
              "retries": old.get("retries", 0), "fix_syntax": old.get("fix_syntax", False),
              "time_limit_s": old.get("time_limit_s", runs.TIME_LIMIT[1]),
              "facts": "agent" if chosen else "none"}
    uses = [u for u, on in (("facts", use_facts), ("prompt", use_prompt)) if on]
    label = {"run": request["run"], "request": request["id"], "kind": request["kind"],
             "uses": uses, "game": game, "grade": request.get("grade"),
             "facts": [{"fact_id": f.fact_id, "text": f.text} for f in chosen],
             "prompt_changes": (rec["prompt"].get("changes") or []) if use_prompt else []}
    run = runs.create_run(config, pool, Path(out), run_id or new_run_id(), prompt=prompt,
                          facts_toml="\n".join(facts.to_toml(f) for f in chosen) or None,
                          seed=runs.BASE_SEED + int(game["sample"]), relaunch=label)
    log = _read(request_dir / LOG, []) or []
    log.append({"run": run["id"], "uses": uses, "created": run["created"]})
    debug.write_json(request_dir / LOG, log)
    return run


def outcomes(request_dir: Path) -> list[dict]:
    """The runs launched from a request, oldest first, each with its game's
    result as it stands: {"run", "uses", "created", "run_state", "state",
    "name", "reason", "screenshot"}; state is a cell's (runs.run_state)."""
    out = Path(request_dir).parent.parent.parent
    found = []
    for entry in _read(Path(request_dir) / LOG, []) or []:
        item = {**entry, "run_state": None, "state": None, "name": None, "reason": None,
                "screenshot": None}
        try:
            s = runs.run_state(out / entry["run"])
            cell = s["cells"][0]
            item.update(run_state=s["state"], state=cell["state"], name=cell["name"],
                        reason=cell["reason"], screenshot=cell["screenshot"])
        except (OSError, ValueError, KeyError, IndexError):
            pass
        found.append(item)
    return found
