"""The debugging queue: games that went wrong become requests to a debugging
agent, and its answers become recommendations the demo shows (tbd-ugo.13).

The demo and the agent meet at a folder of files and one small protocol, so
any agent can stand behind it: Claude Code run headless, a Messages API loop,
or another provider's model. Each is a backend, chosen by configuration
(load_backend). The demo never trusts a backend's account of its own fix: it
assembles and checks the fixed program itself (verify).

A request lives in its run's folder, experiments/<run>/debug/<request id>/:

    request.json       the request (below)
    instructions.md    what the agent is asked to do: debugger_instructions.md,
                       copied, so each request keeps what it was told
    inputs/            what the agent reads: prompt.txt, conversation.json,
                       response.md, program.asm, assemble.json, check.toml,
                       check.result.json, game.rom, design-report.json, and for
                       a playthrough inputs.json and transcript.json; only the
                       ones that exist
    status.json        queued, running, done or failed; the backend, its
                       model, times, cost, and the error when it failed
    out/               what the backend wrote: recommendation.json, fixed.asm,
                       and its transcript
    verify/            the server's check of out/fixed.asm: verification.json,
                       and the fixed program's ROM at build/prog.bin
    relaunches.json    the runs launched from the recommendation, when there
                       are any (tbd.demo.relaunch)

request.json:

    {"id", "kind": "no_rom" | "playthrough", "run", "created",
     "game": {"idea", "idea_text", "model", "model_id", "sample", "job",
              "folder", "attempt"},     folder: the sample's, under the run
     "grade": {"category", "detail"}, "truncated": bool,
     "facts": {"condition", "ids"},     the reference notes the model was given
     "inputs": [file names under inputs/]}

out/recommendation.json is described to the agent in debugger_instructions.md
and checked by check_recommendation: a diagnosis; facts for compile errors
and visual bugs, backed by out/fixed.asm; prompt changes for design problems;
or the reason it can't be fixed.

A game with no ROM is posted once (post_no_rom), when its sample folder
arrives. Failures that were not the model's (a provider error, the run's time
limit, a refusal) are left out: there is nothing in them to debug.
"""

from __future__ import annotations

import difflib
import json
import os
import re
import shutil
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Protocol

import yaml

from tbd.eval import checks, grading, tasks

INSTRUCTIONS = Path(__file__).with_name("debugger_instructions.md")
KINDS = ("no_rom", "playthrough")
QUEUED, RUNNING, DONE, FAILED = "queued", "running", "done", "failed"
# The grade categories of an attempt with no ROM that a debugger can work on.
# server_error, timeout and refusal are left out: the provider failed, the
# run's time ran out, or the model declined, and there is no program to read.
DEBUGGABLE = ("assemble_error", "no_code", "truncated")
DEFAULT_TIME_LIMIT_S = 900
# How many requests a worker runs at once: one by default, and never more
# than MAX_PARALLEL, because each is a container and a Claude Code session.
MAX_PARALLEL = 4
POLL_S = 2.0
# A fix that keeps less than this share of the model's program is flagged as
# replacing it: its facts may come from a program the model never wrote.
REPLACED_BELOW = 0.5
CLAIM = ".claim"
# The only files a fix may include. verify() assembles the fix on this machine,
# outside the agent's container, so any other include, incbin or incdir could
# reach a file the agent never saw (the task's reference game, another model's
# program) and pass the check with it.
ALLOWED_INCLUDES = ("vcs.h", "macro.h")
_INCLUDE = re.compile(r'^[ \t]*(?:[^\s;]+[ \t]+)?\.?(include|incbin|incdir)\b[ \t]*"?([^"\s;]*)',
                      re.IGNORECASE | re.MULTILINE)


class RequestError(ValueError):
    """A request or a recommendation that doesn't follow the interface."""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def write_json(path: Path, obj) -> None:
    tmp = path.with_name(f".{path.name}.tmp")
    tmp.write_text(json.dumps(obj, indent=2) + "\n")
    os.replace(tmp, path)


def _read_json(path: Path, default=None):
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return default


# ---------------------------------------------------------------- making requests

def no_rom_id(idea: int, model: int, sample: int) -> str:
    """One no_rom request per game, so posting it twice changes nothing."""
    return f"norom-i{idea}-m{model}-s{sample}"


def _attempt_dirs(sample_dir: Path) -> list[Path]:
    return sorted((d for d in sample_dir.glob("attempt-*") if d.is_dir()),
                  key=lambda d: int(d.name.split("-")[1]))


def debuggable_attempt(sample_dir: Path) -> tuple[Path, dict] | None:
    """The last attempt whose failure a debugger can work on, with its grade."""
    for d in reversed(_attempt_dirs(sample_dir)):
        grade = (_read_json(d / "attempt.json", {}) or {}).get("grade") or {}
        if grade.get("category") in DEBUGGABLE:
            return d, grade
    return None


def _copy_inputs(attempt: Path, spec_dir: Path, inputs: Path) -> None:
    """The attempt's files the agent reads, under the names the instructions use."""
    inputs.mkdir(parents=True)
    body = _read_json(attempt / "request.json", {}) or {}
    messages = body.get("messages") or []
    first = next((m for m in messages if m.get("role") == "user"), None)
    if first:
        content = first.get("content")
        if isinstance(content, list):   # content blocks: keep the text
            content = "\n".join(b.get("text", "") for b in content if isinstance(b, dict))
        (inputs / "prompt.txt").write_text(str(content))
    if messages:
        (inputs / "conversation.json").write_text(json.dumps(messages, indent=2) + "\n")
    for src, name in (("response.md", "response.md"), ("prog.asm", "program.asm"),
                      ("assemble.json", "assemble.json"),
                      ("check.result.json", "check.result.json"),
                      (grading.PROG_ROM, "game.rom")):
        if (attempt / src).is_file():
            shutil.copy(attempt / src, inputs / name)
    for d in (attempt, attempt.parent):   # the design report, when the game has one
        if (d / "design-report.json").is_file():
            shutil.copy(d / "design-report.json", inputs / "design-report.json")
            break
    # The check, pointed at the ROM where `dasm ... -obuild/prog.bin` puts it.
    check = (spec_dir / "check.toml").read_text()
    (inputs / "check.toml").write_text(grading.with_rom(check, grading.PROG_ROM))


def create_request(run_dir: Path, request_id: str, kind: str, game: dict, attempt: Path,
                   grade: dict, spec_dir: Path, extra: dict[str, bytes] | None = None) -> Path:
    """Write a request folder and queue it. `extra` adds files under inputs/
    (a playthrough's inputs.json and transcript.json). Returns the folder;
    raises FileExistsError if the request exists: requests are never rewritten."""
    if kind not in KINDS:
        raise RequestError(f"kind: one of {', '.join(KINDS)}")
    final = run_dir / "debug" / request_id
    if final.exists():
        raise FileExistsError(final)
    final.parent.mkdir(parents=True, exist_ok=True)
    tmp = final.parent / f".{request_id}.tmp"
    if tmp.exists():
        shutil.rmtree(tmp)
    tmp.mkdir()
    _copy_inputs(attempt, spec_dir, tmp / "inputs")
    for name, data in (extra or {}).items():
        (tmp / "inputs" / name).write_bytes(data)
    config = _read_json(attempt.parent.parent / "config.json", {}) or {}
    shutil.copy(INSTRUCTIONS, tmp / "instructions.md")
    request = {"id": request_id, "kind": kind, "run": run_dir.name, "created": _now(),
               "game": game, "grade": {"category": grade.get("category"),
                                       "detail": grade.get("detail")},
               "truncated": grade.get("category") == "truncated",
               "facts": {"condition": config.get("facts"), "ids": config.get("fact_ids") or []},
               "inputs": sorted(p.name for p in (tmp / "inputs").iterdir())}
    write_json(tmp / "request.json", request)
    write_json(tmp / "status.json", {"state": QUEUED, "queued": request["created"]})
    tmp.rename(final)   # the request appears whole
    return final


def post_no_rom(run_dir: Path, state: dict) -> list[str]:
    """Queue a request for each game in the run's state (runs.run_state) that
    ended with no ROM for a reason a debugger can work on, unless it is
    queued already. Returns the new requests' ids."""
    run_dir = Path(run_dir)
    run = _read_json(run_dir / "run.json", {}) or {}
    posted = []
    for cell in state["cells"]:
        if cell["state"] != "no_rom" or not cell["folder"]:
            continue
        rid = no_rom_id(cell["idea"], cell["model"], cell["sample"])
        if (run_dir / "debug" / rid).exists():
            continue
        found = debuggable_attempt(run_dir / cell["folder"])
        if found is None:
            continue
        attempt, grade = found
        model = state["models"][cell["model"]]
        variant = f"idea{cell['idea']}-s{cell['sample']}"
        game = {"idea": cell["idea"], "idea_text": state["ideas"][cell["idea"]],
                "model": model["name"], "model_id": model["model"], "sample": cell["sample"],
                "job": cell["job"], "folder": cell["folder"],
                "attempt": int(attempt.name.split("-")[1]),
                "task": "design3", "variant": variant}
        try:
            create_request(run_dir, rid, "no_rom", game, attempt, grade,
                           run_dir / "tasks" / "design3" / variant)
        except FileExistsError:
            continue
        posted.append(rid)
    return posted


# What a playthrough may hold: the inputs the page records, and limits that
# keep a request small.
PLAY_INPUTS = ("up", "down", "left", "right", "fire", "reset", "select", "pause", "hard_reset")
# 15,000 events and 500 phrases of 300 characters stay inside the server's
# 1 MB body limit.
PLAY_LIMITS = {"events": 15_000, "phrases": 500, "phrase_chars": 300,
               "duration_ms": 60 * 60 * 1000}
FRAMES_PER_SECOND = 60


def playthrough_id(idea: int, model: int, sample: int, now: datetime | None = None) -> str:
    now = now or datetime.now(timezone.utc)
    return f"play-i{idea}-m{model}-s{sample}-{now:%Y%m%dT%H%M%S%fZ}"


def check_playthrough(body: dict) -> tuple[dict, dict]:
    """The page's playthrough, checked: (inputs.json, transcript.json).

    body: {"duration_ms", "events": [{"t": ms since power-on, "input": one of
    PLAY_INPUTS, "down": bool}], "phrases": [{"t": ms, "text": str}]}. Each
    event and phrase gets its frame, counted from power-on at 60 a second;
    the page records wall time, so the frame is approximate."""
    def number(v, what, high):
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not 0 <= v <= high:
            raise RequestError(f"{what}: a number from 0 to {high}")
        return v
    if not isinstance(body, dict):
        raise RequestError("the playthrough must be an object")
    duration = number(body.get("duration_ms"), "duration_ms", PLAY_LIMITS["duration_ms"])
    events, phrases = body.get("events"), body.get("phrases")
    if not isinstance(events, list) or len(events) > PLAY_LIMITS["events"]:
        raise RequestError(f"events: a list of at most {PLAY_LIMITS['events']}")
    if not isinstance(phrases, list) or len(phrases) > PLAY_LIMITS["phrases"]:
        raise RequestError(f"phrases: a list of at most {PLAY_LIMITS['phrases']}")
    if not events and not phrases:
        raise RequestError("the playthrough has no inputs and nothing said")
    frame = lambda t: int(t * FRAMES_PER_SECOND / 1000)
    out_events = []
    for e in events:
        if not isinstance(e, dict) or e.get("input") not in PLAY_INPUTS \
                or not isinstance(e.get("down"), bool):
            raise RequestError(f"events: each is {{t, input: one of {', '.join(PLAY_INPUTS)}, down}}")
        t = number(e.get("t"), "event t", duration)
        out_events.append({"t": round(t), "frame": frame(t), "input": e["input"], "down": e["down"]})
    out_phrases = []
    for ph in phrases:
        text = ph.get("text") if isinstance(ph, dict) else None
        if not isinstance(text, str) or not text.strip() or len(text) > PLAY_LIMITS["phrase_chars"]:
            raise RequestError(f"phrases: each is {{t, text}} with up to "
                               f"{PLAY_LIMITS['phrase_chars']} characters")
        t = number(ph.get("t"), "phrase t", duration)
        out_phrases.append({"t": round(t), "frame": frame(t), "text": text.strip()})
    inputs = {"duration_ms": round(duration), "frames_per_second": FRAMES_PER_SECOND,
              "frames_are_approximate": True,
              "note": "Key presses and releases from power-on; an input is held from its "
                      "down event to its up event. Frames are counted from wall time, so "
                      "after a pause or a hard_reset they no longer line up with the game.",
              "events": sorted(out_events, key=lambda e: e["t"])}
    return inputs, {"phrases": sorted(out_phrases, key=lambda p: p["t"])}


def post_playthrough(run_dir: Path, state: dict, idea: int, model: int, sample: int,
                     body: dict) -> str:
    """Queue a playthrough of one game (runs.run_state's cell for idea, model
    and sample), with the inputs and commentary the page recorded. The game
    must have a ROM. Returns the request's id."""
    from tbd.eval import games

    cell = next((c for c in state["cells"]
                 if (c["idea"], c["model"], c["sample"]) == (idea, model, sample)), None)
    if cell is None:
        raise RequestError("no such game in this run")
    if not cell["rom"] or not cell["folder"]:
        raise RequestError("this game has no ROM to play")
    inputs, transcript = check_playthrough(body)
    attempt = games.sample_view(run_dir / cell["folder"])["attempt"]
    grade = (_read_json(attempt / "attempt.json", {}) or {}).get("grade") or {}
    m = state["models"][model]
    variant = f"idea{idea}-s{sample}"
    game = {"idea": idea, "idea_text": state["ideas"][idea], "model": m["name"],
            "model_id": m["model"], "sample": sample, "job": cell["job"],
            "folder": cell["folder"], "attempt": int(attempt.name.split("-")[1]),
            "task": "design3", "variant": variant}
    rid = playthrough_id(idea, model, sample)
    create_request(run_dir, rid, "playthrough", game, attempt,
                   {"category": "pass" if grade.get("ok") else grade.get("category"),
                    "detail": grade.get("detail")},
                   run_dir / "tasks" / "design3" / variant,
                   extra={"inputs.json": (json.dumps(inputs, indent=2) + "\n").encode(),
                          "transcript.json": (json.dumps(transcript, indent=2) + "\n").encode()})
    return rid


# ---------------------------------------------------------------- recommendations

def check_recommendation(out_dir: Path) -> dict:
    """out/recommendation.json, checked against the interface; raises
    RequestError saying what is wrong."""
    rec = _read_json(out_dir / "recommendation.json")
    if not isinstance(rec, dict):
        raise RequestError("out/recommendation.json is missing or not a JSON object")
    if not isinstance(rec.get("diagnosis"), str) or not rec["diagnosis"].strip():
        raise RequestError("diagnosis: a non-empty string")
    facts = rec.get("facts") or []
    if not isinstance(facts, list) or not all(
            isinstance(f, dict) and isinstance(f.get("text"), str) and f["text"].strip()
            and f.get("problem") in ("compile", "visual")
            and isinstance(f.get("citations", []), list) for f in facts):
        raise RequestError("facts: a list of {text, problem: compile or visual, citations: [...]}")
    prompt = rec.get("prompt")
    if prompt is not None and not (isinstance(prompt, dict) and isinstance(prompt.get("text"), str)
                                   and prompt["text"].strip()
                                   and isinstance(prompt.get("changes", []), list)):
        raise RequestError("prompt: null, or {changes: [...], text: the whole revised prompt}")
    unfixable = rec.get("unfixable")
    if unfixable is not None and (not isinstance(unfixable, str) or not unfixable.strip()):
        raise RequestError("unfixable: null, or the reason as a string")
    if unfixable and (facts or prompt):
        raise RequestError("unfixable is set, so facts must be empty and prompt null")
    if not (facts or prompt or unfixable):
        raise RequestError("the recommendation has no facts, no prompt and no reason it can't be fixed")
    fixed = rec.get("fixed_program")
    if facts:
        if fixed != "fixed.asm" or not (out_dir / "fixed.asm").is_file():
            raise RequestError("facts need their fix: fixed_program \"fixed.asm\" and out/fixed.asm")
    elif fixed is not None:
        raise RequestError("fixed_program: null when there are no facts")
    return {"diagnosis": rec["diagnosis"], "facts": facts,
            "fixed_program": fixed, "prompt": prompt, "unfixable": unfixable}


def change(original: Path, fixed: Path) -> dict:
    """How much of the model's program a fix keeps: the share of lines the
    two have in common ("similarity", difflib's ratio), the lines changed,
    and "replaced" when it keeps less than REPLACED_BELOW. With no program
    from the model (no code, a reply cut off) the fix is "from_scratch"."""
    if not original.is_file():
        return {"from_scratch": True, "similarity": None, "lines_changed": None, "replaced": True}
    a, b = original.read_text().splitlines(), fixed.read_text().splitlines()
    matcher = difflib.SequenceMatcher(None, a, b, autojunk=False)
    changed = sum(max(i2 - i1, j2 - j1) for op, i1, i2, j1, j2 in matcher.get_opcodes()
                  if op != "equal")
    similarity = round(matcher.ratio(), 3)
    return {"from_scratch": False, "similarity": similarity, "lines_changed": changed,
            "replaced": similarity < REPLACED_BELOW}


def forbidden_includes(program: str) -> list[str]:
    """The include, incbin and incdir lines of a program that name anything
    but the standard headers (ALLOWED_INCLUDES)."""
    return [m.group(0).strip() for m in _INCLUDE.finditer(program)
            if m.group(1).lower() == "incdir" or m.group(2) not in ALLOWED_INCLUDES]


def verify(request_dir: Path, run_dir: Path) -> dict | None:
    """Assemble out/fixed.asm and run the game's check on it, in verify/, as
    the eval grades a program (checks.grade_program), and measure how much of
    the model's program it keeps (change). Writes and returns
    verification.json; None when there is no fixed program."""
    fixed = request_dir / "out" / "fixed.asm"
    if not fixed.is_file():
        return None
    request = _read_json(request_dir / "request.json", {})
    game = request["game"]
    spec = tasks.load(game.get("task", "design3"), game["variant"], root=run_dir / "tasks")
    workdir = request_dir / "verify"
    if workdir.exists():
        shutil.rmtree(workdir)
    program = fixed.read_text()
    bad = forbidden_includes(program)
    if bad:   # not assembled at all
        workdir.mkdir()
        result = {"assembled": False, "passed": False, "category": "forbidden_include",
                  "detail": "the fix includes a file other than the standard headers: "
                            + "; ".join(bad[:3]),
                  "rom": None, "change": change(request_dir / "inputs" / "program.asm", fixed),
                  "checked": _now()}
        write_json(workdir / "verification.json", result)
        return result
    asm, grade = checks.grade_program(spec, program, workdir)
    result = {"assembled": bool(asm.get("ok")), "passed": bool(grade.ok),
              "category": "pass" if grade.ok else grade.category, "detail": grade.detail,
              "rom": f"verify/{grading.PROG_ROM}" if (workdir / grading.PROG_ROM).is_file() else None,
              "change": change(request_dir / "inputs" / "program.asm", fixed),
              "checked": _now()}
    write_json(workdir / "verification.json", result)
    return result


# ---------------------------------------------------------------- backends

class Backend(Protocol):
    """A debugging agent. `run` reads the request folder (request.json,
    instructions.md, inputs/), writes its answer into out_dir
    (recommendation.json, fixed.asm, a transcript), stops by time_limit_s,
    and returns what it knows about itself: {"model", "cost_usd",
    "transcript"}, each optional. It raises to fail the request; the
    message is shown."""

    name: str

    def run(self, request_dir: Path, out_dir: Path, time_limit_s: float) -> dict: ...


@dataclass
class FakeBackend:
    """For tests and for trying the page: writes a fixed recommendation, or
    with `recommendation` set, that one (and `fixed_program` as out/fixed.asm)."""

    name: str = "fake"
    recommendation: dict | None = None
    fixed_program: str | None = None
    calls: list[str] = field(default_factory=list)

    def run(self, request_dir: Path, out_dir: Path, time_limit_s: float) -> dict:
        self.calls.append(request_dir.name)
        rec = self.recommendation or {
            "diagnosis": "The fake debugger doesn't read the game.", "facts": [],
            "fixed_program": None, "prompt": None,
            "unfixable": "This is the fake backend; configure a real one."}
        if self.fixed_program is not None:
            (out_dir / "fixed.asm").write_text(self.fixed_program)
        write_json(out_dir / "recommendation.json", rec)
        return {"model": "none"}


def _claude_code(options: dict) -> Backend:
    from tbd.demo.claude_debugger import ClaudeCodeBackend
    return ClaudeCodeBackend(**options)


BACKENDS = {"fake": lambda options: FakeBackend(**options), "claude-code": _claude_code}


def load_backend(path: Path) -> tuple[Backend, float]:
    """The debugger config file: {"backend": a name in BACKENDS,
    "time_limit_s": per request, "options": {...} for the backend}."""
    try:
        conf = yaml.safe_load(Path(path).read_text()) or {}
        make = BACKENDS[conf["backend"]]
        limit = float(conf.get("time_limit_s", DEFAULT_TIME_LIMIT_S))
        return make(conf.get("options") or {}), limit
    except (OSError, yaml.YAMLError, KeyError, TypeError, ValueError) as e:
        raise RequestError(f"{path}: not a debugger config ({type(e).__name__}: {e}); "
                           f"backend is one of {', '.join(BACKENDS)}") from None


def load_parallel(path: Path) -> int:
    """The config's "parallel": how many requests a worker runs at once (1 if
    unset), checked against MAX_PARALLEL."""
    conf = yaml.safe_load(Path(path).read_text()) or {}
    return check_parallel(conf.get("parallel", 1))


def check_parallel(n) -> int:
    if isinstance(n, bool) or not isinstance(n, int) or not 1 <= n <= MAX_PARALLEL:
        raise RequestError(f"parallel: a whole number from 1 to {MAX_PARALLEL}")
    return n


# ---------------------------------------------------------------- the queue

def request_dirs(out: Path) -> list[Path]:
    return [p.parent for p in Path(out).glob("*/debug/*/request.json")]


def request_view(request_dir: Path) -> dict:
    """One request for the page: the request, its status, and when done its
    recommendation and the server's verification; what it can be relaunched
    with ("launch") and the runs launched from it ("relaunches"), from
    tbd.demo.relaunch."""
    from tbd.demo import relaunch

    view = {"request": _read_json(request_dir / "request.json", {}),
            "status": _read_json(request_dir / "status.json", {}),
            "recommendation": None, "verification": None,
            "launch": relaunch.options(request_dir), "relaunches": relaunch.outcomes(request_dir)}
    if view["status"].get("state") == DONE:
        view["recommendation"] = _read_json(request_dir / "out" / "recommendation.json")
        view["verification"] = _read_json(request_dir / "verify" / "verification.json")
    return view


def list_requests(out: Path) -> list[dict]:
    """Every request under `out`, newest first, in brief for the sidebar."""
    found = []
    for d in request_dirs(out):
        v = request_view(d)
        r, s, rec = v["request"], v["status"], v["recommendation"] or {}
        if not r:
            continue
        found.append({"id": r["id"], "run": r["run"], "kind": r["kind"], "created": r["created"],
                      "game": r["game"], "grade": r["grade"], "truncated": r.get("truncated"),
                      "state": s.get("state"), "error": s.get("error"),
                      "backend": s.get("backend"),
                      "facts": len(rec.get("facts") or []), "prompt": bool(rec.get("prompt")),
                      "unfixable": rec.get("unfixable"),
                      "verified": (v["verification"] or {}).get("passed"),
                      "replaced": ((v["verification"] or {}).get("change") or {}).get("replaced"),
                      "launch": v["launch"],
                      "relaunches": [{k: x[k] for k in ("run", "uses", "run_state", "state", "name")}
                                     for x in v["relaunches"]]})
    return sorted(found, key=lambda r: (r["created"], r["run"], r["id"]), reverse=True)


def _abandoned(request_dir: Path) -> bool:
    """The request's claim was made on this host by a process that is gone,
    or a running request has no claim at all."""
    claim = request_dir / CLAIM
    if not claim.exists():
        return (_read_json(request_dir / "status.json", {}) or {}).get("state") == RUNNING
    info = _read_json(claim, {}) or {}
    if info.get("host") != os.uname().nodename:
        return False
    try:
        os.kill(int(info.get("pid", 0)), 0)
    except (ProcessLookupError, ValueError):
        return True
    except PermissionError:
        return False
    return int(info.get("pid", 0)) <= 0


class Queue:
    """Runs queued requests one at a time with the configured backend, on its
    own thread, in the demo server or in a worker of its own (main's "work").
    A request is claimed (a .claim file made with O_EXCL, naming the host
    and process) before it runs and released when it ends, so two queues
    never run the same one. When a queue with a backend starts, it recovers
    the requests whose claim names this host and a process that is gone: one
    left running is marked failed, not run again, so a request's cost is
    never paid twice unasked; one left queued (claimed, then interrupted
    before it started) is released. A live claim, or one from another host,
    is left alone. With no backend, requests are listed and stay queued, and
    nothing is touched."""

    def __init__(self, out: Path, backend: Backend | None = None,
                 time_limit_s: float = DEFAULT_TIME_LIMIT_S, poll_s: float = POLL_S):
        self.out, self.backend, self.time_limit_s, self.poll_s = Path(out), backend, time_limit_s, poll_s
        self.wake = threading.Event()
        self.stopping = False
        for d in request_dirs(self.out) if backend is not None else []:
            status = _read_json(d / "status.json", {})
            if status.get("state") not in (QUEUED, RUNNING) or not _abandoned(d):
                continue
            if status.get("state") == RUNNING:
                write_json(d / "status.json", {**status, "state": FAILED, "ended": _now(),
                                                "error": "the debugger stopped while it ran"})
            (d / CLAIM).unlink(missing_ok=True)
        self.thread = threading.Thread(target=self._work, daemon=True, name="debug-queue")

    def start(self) -> None:
        if self.backend is not None:
            self.thread.start()

    def stop(self) -> None:
        self.stopping = True
        self.wake.set()

    def next_request(self, exclude: set[Path] = frozenset()) -> Path | None:
        """The oldest queued request that isn't claimed or in `exclude`."""
        queued = [d for d in request_dirs(self.out) if d not in exclude and not (d / CLAIM).exists()
                  and (_read_json(d / "status.json", {}) or {}).get("state") == QUEUED]
        return min(queued, key=lambda d: (_read_json(d / "request.json", {}).get("created", ""),
                                          str(d)), default=None)

    def _work(self) -> None:
        while not self.stopping:
            d = self.next_request()
            if d is None:
                self.wake.wait(self.poll_s)
                self.wake.clear()
                continue
            self.run_one(d)

    def run_one(self, request_dir: Path) -> dict | None:
        """Claim one request, run the backend on it, check its answer, verify
        its fix, and record the outcome in status.json, which is returned.
        None when another queue claimed it first."""
        try:
            fd = os.open(request_dir / CLAIM, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            return None
        with os.fdopen(fd, "w") as f:
            f.write(json.dumps({"pid": os.getpid(), "host": os.uname().nodename,
                                "backend": self.backend.name, "claimed": _now()}) + "\n")
        status = {**_read_json(request_dir / "status.json", {}), "state": RUNNING,
                  "backend": self.backend.name, "started": _now(), "error": None}
        write_json(request_dir / "status.json", status)
        out_dir = request_dir / "out"
        if out_dir.exists():
            shutil.rmtree(out_dir)
        out_dir.mkdir()
        t0 = time.monotonic()
        try:
            about = self.backend.run(request_dir, out_dir, self.time_limit_s) or {}
            status.update({k: about.get(k) for k in ("model", "cost_usd", "transcript")})
            rec = check_recommendation(out_dir)
            # Only facts need a fix; a fixed.asm left beside an answer without
            # facts is not checked.
            verified = verify(request_dir, request_dir.parent.parent) if rec["facts"] else None
            status.update(state=DONE, verified=None if verified is None else verified["passed"])
        except Exception as e:   # noqa: BLE001 -- any backend failure fails this request only
            status.update(state=FAILED, error=f"{type(e).__name__}: {e}")
        status.update(ended=_now(), seconds=round(time.monotonic() - t0, 1))
        write_json(request_dir / "status.json", status)
        (request_dir / CLAIM).unlink(missing_ok=True)
        return status

    def notify(self) -> None:
        """A request was posted: look now rather than at the next poll."""
        self.wake.set()


def _run_and_log(queue: Queue, d: Path, log) -> None:
    log(f"[debug] {d.parent.parent.name}/{d.name}: running")
    status = queue.run_one(d)
    if status:
        log(f"[debug] {d.parent.parent.name}/{d.name}: {status['state']}"
            + (f" ({status['error']})" if status.get("error") else ""))


# A worker running elsewhere (the Mac) says it is alive by rewriting this file
# under the runs folder every few seconds; the demo server reports it to the
# page (worker_status), so the page can say whether failures are being taken.
HEARTBEAT = ".debug-worker.json"
HEARTBEAT_EVERY_S = 5
HEARTBEAT_FRESH_S = 30


def write_heartbeat(out: Path, backend: str, parallel: int, running: int,
                    stopped: bool = False) -> None:
    write_json(Path(out) / HEARTBEAT,
               {"backend": backend, "host": os.uname().nodename, "pid": os.getpid(),
                "parallel": parallel, "running": running, "stopped": stopped,
                "seen": time.time(), "seen_at": _now()})


def worker_status(out: Path) -> dict | None:
    """The last heartbeat of a debugging worker on these runs, with "age_s"
    and "alive" (it wrote one in the last HEARTBEAT_FRESH_S seconds and
    hasn't stopped); None if no worker ever ran here."""
    beat = _read_json(Path(out) / HEARTBEAT)
    if not isinstance(beat, dict) or not isinstance(beat.get("seen"), (int, float)):
        return worker_from_requests(out)
    age = max(0.0, time.time() - beat["seen"])
    return {**beat, "age_s": round(age), "alive": age < HEARTBEAT_FRESH_S and not beat.get("stopped")}


def worker_from_requests(out: Path) -> dict | None:
    """With no heartbeat (a worker started before heartbeats existed, say),
    what the requests show: the backend that last worked on one, how many
    are running, and how long ago it last started or ended one. "inferred"
    marks it; None if no request was ever worked on."""
    latest, backend, running, running_backend = None, None, 0, None
    for d in request_dirs(out):
        status = _read_json(d / "status.json", {}) or {}
        if not status.get("backend"):
            continue
        if status.get("state") == RUNNING:
            running += 1
            running_backend = status["backend"]   # who is working now, if anyone
        for key in ("ended", "started"):
            try:
                t = datetime.fromisoformat(status[key]).timestamp()
            except (KeyError, TypeError, ValueError):
                continue
            if latest is None or t > latest:
                latest, backend = t, status["backend"]
    if latest is None:
        return None
    return {"inferred": True, "backend": running_backend or backend, "running": running,
            "age_s": round(max(0.0, time.time() - latest)), "alive": running > 0}


def work(queue: Queue, parallel: int = 1, once: bool = False, log=print,
         running: dict | None = None, stop: threading.Event | None = None,
         heartbeat: bool = True) -> None:
    """Run queued requests, up to `parallel` at a time, each on its own
    thread, until `stop` is set; with `once`, run one and return when it
    ends. `running` (request folder: thread) is the caller's, so it can stop
    them."""
    running = {} if running is None else running
    started = 0
    beat = 0.0
    while stop is None or not stop.is_set():
        for d, t in list(running.items()):
            if not t.is_alive():
                del running[d]
        if heartbeat and time.monotonic() - beat >= HEARTBEAT_EVERY_S:
            write_heartbeat(queue.out, queue.backend.name, parallel, len(running))
            beat = time.monotonic()
        if once and started:
            if not running:
                return
        elif len(running) < parallel:
            d = queue.next_request(exclude=set(running))
            if d is not None:
                t = threading.Thread(target=_run_and_log, args=(queue, d, log), daemon=True,
                                     name=f"debug-{d.name}")
                running[d] = t
                t.start()
                started += 1
                continue
        time.sleep(min(queue.poll_s, 0.2) if running else queue.poll_s)


def main(argv: list[str] | None = None) -> int:
    """The debugging queue from the command line.

    python -m tbd.demo.debug post <run folder>...
        Queue the no-ROM games of saved runs.
    python -m tbd.demo.debug work --debugger demo/debugger.yaml [--out experiments]
            [--parallel N] [--once]
        Run queued requests until stopped (Ctrl-C) with the config's backend,
        one at a time unless the config's "parallel" or --parallel says more
        (at most MAX_PARALLEL). This is the worker that runs on the Mac, where
        Docker is, beside a demo server that only posts and lists requests.
    """
    import argparse

    from tbd.demo import runs as demo_runs
    from tbd.paths import ROOT

    p = argparse.ArgumentParser(description=main.__doc__.split("\n")[0],
                                formatter_class=argparse.RawDescriptionHelpFormatter,
                                epilog=main.__doc__)
    sub = p.add_subparsers(dest="command", required=True)
    post = sub.add_parser("post", help="queue the no-ROM games of saved runs")
    post.add_argument("runs", nargs="+", type=Path)
    work_p = sub.add_parser("work", help="run queued requests until stopped")
    work_p.add_argument("--debugger", type=Path, required=True, help="the debugger config")
    work_p.add_argument("--out", type=Path, default=ROOT / "experiments")
    work_p.add_argument("--once", action="store_true",
                      help="run the oldest queued request, then stop (to read its transcript "
                           "before leaving the worker running)")
    work_p.add_argument("--parallel", type=int, default=None,
                      help=f"requests to run at once, 1 to {MAX_PARALLEL}; overrides the "
                           "config's \"parallel\" (default 1)")
    args = p.parse_args(argv)
    if args.command == "work":
        try:
            backend, limit = load_backend(args.debugger)
            parallel = (check_parallel(args.parallel) if args.parallel is not None
                        else load_parallel(args.debugger))
        except RequestError as e:
            p.error(str(e))
        queue = Queue(args.out, backend, limit)
        print(f"[debug] {backend.name}: working on requests under {args.out}; "
              f"{parallel} at a time, {limit:.0f} s each; Ctrl-C stops", flush=True)
        running: dict = {}
        try:
            work(queue, parallel, args.once, lambda m: print(m, flush=True), running)
        except KeyboardInterrupt:
            # Every container still running is stopped; their requests fail
            # and release their claims.
            if hasattr(backend, "stop_all"):
                backend.stop_all()
            for t in list(running.values()):
                t.join(timeout=60)
        finally:
            write_heartbeat(args.out, backend.name, parallel, 0, stopped=True)
        return 0
    for run_dir in args.runs:
        posted = post_no_rom(run_dir, demo_runs.run_state(run_dir))
        print(f"{run_dir.name}: {len(posted)} new request(s)" + (f": {', '.join(posted)}" if posted else ""))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
