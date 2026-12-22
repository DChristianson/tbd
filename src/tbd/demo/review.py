"""Review the facts the debugging agent proposed, and import the ones a person
accepts into the fact store (tbd-ugo.13.4).

    python -m tbd.demo.review list [--out experiments] [--all]
    python -m tbd.demo.review accept <run>/<request>#<n> --license "..." [--confidence 0.7]
            [--text "a shorter wording"]
    python -m tbd.demo.review reject <run>/<request>#<n> [--reason "..."]

Facts in the store reach the prompt of every later run that uses their
condition, so none goes in without a person's say. `list` shows each fact a
debugging request proposed (tbd.demo.debug), with what that person needs to
judge it: the request's diagnosis, the server's check of the fixed program
(whether it passed, and how much of the model's program it kept), and the
fact's citations. A fact is named by its request and its place in the
recommendation, <run>/<request>#<n>, counting from 1.

`accept` writes the fact into facts/agent.toml as an agent_discovered fact
(facts/README.md): a new fact id, found_by (the debugging backend and its
model), cites (its citations), found_in (<run>/<request>), source_ref (the
request's folder, where the fix, its check and the transcript are kept), and
the licence and confidence below. Only a fact whose fix passed the server's
check can be accepted. facts/ is tracked by git, so an accepted fact is a
change to the repository that its reviewer commits.

The licence is the reviewer's to state (--license, required). The rule in
facts/README.md is the most restrictive licence among what the fact cites,
and the citations are free text naming whatever reference documents the
debugger was given, so only a person who reads them can say which licence
binds. A fact that cites only tool runs has no document behind it; the
repository's own licence (MIT) is then the natural answer.

The confidence is DEFAULT_CONFIDENCE, 0.7, unless --confidence says
otherwise. The fix shows that the fact held for one program, on the checks
racer-check makes, and the reviewer found the wording general. That is less
than a contributed fact has: a source a reader can check, which the store
rates 0.85 to 0.95. 0.7 is also in the range the store keeps for its
unverified facts (below 0.8), because no checkable source stands behind the
general claim. That is a choice; nothing in the store enforces it for
agent_discovered facts.

The new fact id is one more than the highest id the store has ever used:
the ids in facts/ now and, when git can tell, every id in facts/'s history.
So an id that was ever committed is never given to a different fact.

The review's own record, which facts were accepted (as which id) or
rejected, is kept in each request's folder as review.json, so `list` shows
only what is still to be decided. A fact counts as accepted only while the
store holds its id, found in its request.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from tbd.demo import debug
from tbd.eval import facts, tasks
from tbd.paths import FACTS, ROOT

STORE_FILE = "agent.toml"
HEADER = ("# Facts found by the demo's debugging agent (agent_discovered), each accepted\n"
          "# by a person with python -m tbd.demo.review. Format and rules: facts/README.md.\n")
DEFAULT_CONFIDENCE = 0.7
MAX_CHARS = 300          # the store's limit for a fact (tests/test_facts.py)
REVIEW = "review.json"
KEY = re.compile(r"^([^/#]+)/([^/#]+)#(\d+)$")


class ReviewError(ValueError):
    """A fact that can't be accepted as asked."""


def _read(path: Path, default=None):
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return default


def proposals(out: Path, store: list[facts.Fact] | None = None) -> list[dict]:
    """Every fact proposed by a done request under `out`, oldest request
    first: {"key", "run", "request", "n", "text", "problem", "citations",
    "diagnosis", "found_by", "folder", "verification": {"passed", "category",
    "detail", "kept", "replaced", "from_scratch"}, "decision": None,
    {"accepted": fact id} or {"rejected": reason}}."""
    found_in = {f.fact_id: f.found_in for f in (facts.load() if store is None else store)}
    found = []
    for d in sorted(debug.request_dirs(out),
                    key=lambda d: ((_read(d / "request.json", {}) or {}).get("created", ""), str(d))):
        status = _read(d / "status.json", {}) or {}
        if status.get("state") != debug.DONE:
            continue
        rec = _read(d / "out" / "recommendation.json", {}) or {}
        ver = _read(d / "verify" / "verification.json", {}) or {}
        change = ver.get("change") or {}
        review = _read(d / REVIEW, {}) or {}
        run = d.parent.parent.name
        for n, f in enumerate(rec.get("facts") or [], 1):
            decision = review.get(str(n))
            if decision and "accepted" in decision \
                    and found_in.get(decision["accepted"]) != f"{run}/{d.name}":
                decision = None   # the store lost it (the change was never committed)
            found.append({
                "key": f"{run}/{d.name}#{n}", "run": run, "request": d.name, "n": n,
                "text": " ".join(str(f.get("text", "")).split()), "problem": f.get("problem"),
                "citations": [str(c) for c in f.get("citations") or []],
                "diagnosis": rec.get("diagnosis"),
                "found_by": " ".join(str(x) for x in (status.get("backend"), status.get("model"))
                                     if x) or "unknown",
                "folder": d,
                "verification": {"passed": ver.get("passed") is True,
                                 "category": ver.get("category"), "detail": ver.get("detail"),
                                 "kept": change.get("similarity"),
                                 "replaced": change.get("replaced"),
                                 "from_scratch": change.get("from_scratch")},
                "decision": decision})
    return found


def find(out: Path, key: str, store: list[facts.Fact] | None = None) -> dict:
    if not KEY.match(key):
        raise ReviewError(f"{key!r}: name a fact as <run>/<request>#<n>")
    for p in proposals(out, store):
        if p["key"] == key:
            return p
    raise ReviewError(f"{key}: no such proposed fact (only done requests propose facts)")


def quoted_reference(text: str) -> str | None:
    """A line of a task's reference solution that the text quotes, if any: the
    check tests/test_facts.py makes on the whole store."""
    low = text.lower()
    for spec in tasks.all_specs():
        if spec.is_design:
            continue
        for line in spec.reference.read_text().splitlines():
            line = line.strip().lstrip(";").strip().lower()
            if len(line) >= 20 and line in low:
                return line
    return None


def ids_ever_used(store_dir: Path = FACTS) -> set[int]:
    """The numbers of every fact id in the store now and in facts/'s git history."""
    used = {int(f.fact_id[1:]) for f in facts.load(store_dir)}
    try:
        log = subprocess.run(["git", "log", "--all", "-p", "--format=", "--", str(store_dir)],
                             cwd=ROOT, capture_output=True, text=True, timeout=60).stdout
        used |= {int(m) for m in re.findall(r'fact_id\s*=\s*"F(\d+)"', log)}
    except (OSError, subprocess.SubprocessError):
        pass
    return used


def next_id(store_dir: Path = FACTS) -> str:
    return f"F{max(ids_ever_used(store_dir), default=0) + 1:03d}"


def _source_ref(folder: Path) -> str:
    try:
        return folder.resolve().relative_to(ROOT).as_posix()
    except ValueError:
        return str(folder.resolve())


def accept(out: Path, key: str, license: str, confidence: float = DEFAULT_CONFIDENCE,
           text: str | None = None, store_dir: Path = FACTS) -> facts.Fact:
    """Write the proposed fact into store_dir/agent.toml and record the
    decision in its request's review.json. Raises ReviewError when it can't
    be accepted; the store is then unchanged."""
    store = facts.load(store_dir)
    p = find(out, key, store)
    if p["decision"] and "accepted" in p["decision"]:
        raise ReviewError(f"{key}: already accepted as {p['decision']['accepted']}")
    if not p["verification"]["passed"]:
        raise ReviewError(f"{key}: its fix did not pass the server's check, so nothing backs it")
    if not license or not license.strip():
        raise ReviewError("--license: say which licence binds the fact (see facts/README.md)")
    text = " ".join((text if text is not None else p["text"]).split())
    if not text:
        raise ReviewError("the fact's text is empty")
    if len(text) > MAX_CHARS:
        raise ReviewError(f"the fact is {len(text)} characters; the store takes at most "
                          f"{MAX_CHARS}. Give a shorter wording with --text")
    quote = quoted_reference(text)
    if quote:
        raise ReviewError(f"the fact quotes a reference solution ({quote!r}); facts must "
                          "never carry solution code")
    fact = facts.Fact(fact_id=next_id(store_dir), text=text, source_type=facts.AGENT,
                      source_ref=_source_ref(p["folder"]), license=license.strip(),
                      confidence=float(confidence), found_by=p["found_by"],
                      cites=tuple(c for c in p["citations"] if c.strip())
                      or ("the demo server's check of the fix (verify/verification.json)",),
                      found_in=f"{p['run']}/{p['request']}")
    path = store_dir / STORE_FILE
    old = path.read_text() if path.exists() else HEADER
    new = old.rstrip("\n") + "\n\n" + facts.to_toml(fact)
    # The whole store, with the new file, must still load: ids unique, fields valid.
    with tempfile.TemporaryDirectory() as tmp:
        for f in store_dir.glob("*.toml"):
            (Path(tmp) / f.name).write_bytes(f.read_bytes())
        (Path(tmp) / STORE_FILE).write_text(new)
        try:
            facts.load(Path(tmp))
        except facts.FactError as e:
            raise ReviewError(f"the store would not load with the fact: {e}") from None
    path.write_text(new)
    _decide(p["folder"], p["n"], {"accepted": fact.fact_id})
    return fact


def reject(out: Path, key: str, reason: str = "", store_dir: Path = FACTS) -> None:
    p = find(out, key, facts.load(store_dir))
    if p["decision"] and "accepted" in p["decision"]:
        raise ReviewError(f"{key}: already accepted as {p['decision']['accepted']}; "
                          "remove it from facts/ by hand")
    _decide(p["folder"], p["n"], {"rejected": reason or "rejected"})


def _decide(folder: Path, n: int, decision: dict) -> None:
    review = _read(folder / REVIEW, {}) or {}
    review[str(n)] = {**decision, "at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    debug.write_json(folder / REVIEW, review)


def describe(p: dict) -> str:
    v = p["verification"]
    if v["passed"]:
        kept = ("written from scratch: the model wrote no program" if v["from_scratch"] else
                f"keeps {round(v['kept'] * 100)}% of the model's program"
                + (", so it may not show what the model got wrong" if v["replaced"] else "")
                if v["kept"] is not None else "no measure of what it kept")
        check = f"passed the server's check; the fix {kept}"
    else:
        check = (f"did NOT pass the server's check ({v['category']}: {v['detail']}); "
                 "it can't be accepted" if v["category"] else "was not checked; it can't be accepted")
    decision = p["decision"] or {}
    state = (f"accepted as {decision['accepted']}" if "accepted" in decision else
             f"rejected: {decision['rejected']}" if "rejected" in decision else "to review")
    lines = [f"{p['key']}  [{state}]",
             f"  fact       {p['text']}",
             f"  problem    {p['problem']}",
             f"  diagnosis  {p['diagnosis']}",
             f"  fix        {check}",
             "  cites      " + ("; ".join(p["citations"]) or "(nothing)"),
             f"  found by   {p['found_by']}, in {p['folder']}"]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m tbd.demo.review",
                                 description="Review the debugging agent's proposed facts and "
                                             "import the accepted ones into facts/.")
    ap.add_argument("--out", type=Path, default=ROOT / "experiments",
                    help="where the runs are (default experiments/)")
    sub = ap.add_subparsers(dest="command", required=True)
    ls = sub.add_parser("list", help="the proposed facts still to review")
    ls.add_argument("--all", action="store_true", help="include accepted and rejected ones")
    acc = sub.add_parser("accept", help="write a fact into facts/agent.toml")
    acc.add_argument("key", help="<run>/<request>#<n>, as list shows it")
    acc.add_argument("--license", required=True,
                     help="the most restrictive licence among what the fact cites "
                          "(facts/README.md); for tool runs only, MIT (this repository)")
    acc.add_argument("--confidence", type=float, default=DEFAULT_CONFIDENCE,
                     help=f"0 to 1 (default {DEFAULT_CONFIDENCE})")
    acc.add_argument("--text", help="a reworded fact, one line, in place of the proposal's")
    rej = sub.add_parser("reject", help="record that a fact is not to go into the store")
    rej.add_argument("key")
    rej.add_argument("--reason", default="")
    args = ap.parse_args(argv)
    try:
        if args.command == "list":
            shown = [p for p in proposals(args.out, facts.load(FACTS))
                     if args.all or not p["decision"]]
            print("\n\n".join(describe(p) for p in shown) if shown
                  else "No proposed facts to review.")
        elif args.command == "accept":
            fact = accept(args.out, args.key, args.license, args.confidence, args.text,
                          store_dir=FACTS)
            rel = _source_ref(FACTS / STORE_FILE)
            print(f"Accepted {args.key} as {fact.fact_id}, written to {rel}.\n"
                  f"{rel} is tracked by git, so this changed the repository: review the "
                  f"change with `git diff {rel}` and commit it. Until it is committed, only "
                  "runs from this checkout see the fact.\n"
                  "Runs with the \"agent\" reference-notes condition now give the model this fact.")
        else:
            reject(args.out, args.key, args.reason, store_dir=FACTS)
            print(f"Rejected {args.key}.")
    except (ReviewError, facts.FactError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
