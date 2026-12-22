"""Demo runs: turn a run config into jobs on pod agents, collect the results,
and describe the run from what is on disk.

A run config is what the demo's builder page posts:

    {"ideas": ["Make a game where ...", ...],     1 to 3 sentences, any text
     "models": ["Sol 6.2", ...],                  1 to 3 names from the pool
     "samples": 3,                                1 to 3 games of each idea by each model
     "retries": 1, "fix_syntax": false, "facts": "none",
     "time_limit_s": 480,                         for the whole run, on each agent
     "ingredients": [{"character": "a frog", "foe": "traffic", ...}, ...]}
                                                  optional: the builder's words for each
                                                  idea (or null), for the design report

How a run maps onto the harness. Each game (an idea, a model and a sample
number) is one job with one sample. The server writes a variant of the
full-game task for each idea and sample, tasks/design3/idea<i>-s<s>/, with
the idea filled into the task's prompt template (tbd.eval.games), and gives
each sample number its own seed. Samples of the same idea are separate
jobs so that they run side by side: one job's samples run one after
another, and a game can take minutes.

Where a run lives: experiments/<run id>/, never overwritten.

    run.json              the config, the ideas, the models, each agent's state
    tasks/design3/...     the variants written for this run
    <agent>.yaml          the definition sent to each agent
    live/<agent>/<job>/   each finished sample's folder, fetched during the run
    agents/<agent>/       the agent's whole experiment, from its checked archive,
                          in the usual layout (jobs/...), once its run has ended
    debug/<request>/      requests to the debugging agent, one for each game with
                          no ROM and each playthrough sent (tbd.demo.debug)
    facts/agent.toml      a relaunch's facts, sent to its agents as their whole
                          fact store (tbd.demo.relaunch); other runs have none
    subjects.json         each idea's character and foe, for the design reports
    .../sample-00/design-report.json
                          a finished game's design report (tbd.demo.report)

State comes from disk only (run_state): it reads run.json and the folders
above, never an agent. So a finished run opens with no network, and shows
what it showed when it finished.

Each agent's part of a run is independent: an agent that can't be reached,
refuses the run or loses it fails its own games, and the others go on.
"""

from __future__ import annotations

import io
import json
import os
import secrets
import shutil
import subprocess
import tarfile
import tempfile
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

import yaml

from tbd.curriculum import roster
from tbd.demo import debug
from tbd.demo import report as design_report
from tbd.eval import experiment, facts, games, podagent, podfetch
from tbd.eval.grading import PROG_ROM
from tbd.paths import CURRICULUM, ROOT, TASKS

TASK = "design3"
TEMPLATE_VARIANT = TASKS / TASK / "canonical"
BASE_SEED = 42
POLL_S = 2.0
# How long after an agent's time limit the collector keeps asking it before
# it gives the agent up as lost.
LOST_MARGIN_S = 180
MAX = {"ideas": 3, "models": 3, "samples": 3, "retries": 3, "idea_chars": 400}
TIME_LIMIT = (30, 3600)
ACTIVE, DONE = "active", "done"
# An agent's part of a run: sent and running, ended with its archive stored,
# or failed (refused, unreachable, lost, or its archive didn't check out).
RUNNING, ENDED, FAILED = "running", "ended", "failed"


class ConfigError(ValueError):
    """The run config (or the pool file) doesn't describe a run."""


class Busy(Exception):
    """A run is already active."""


# ---------------------------------------------------------------- the pool

def load_pool(path: Path, curriculum: Path = CURRICULUM) -> dict:
    """The pool file (demo/pool.yaml): {"agents": {name: {url, token_env}},
    "models": [{name, maker, agent, entry}], "defaults": {...}}, checked. An
    entry may be a roster reference, resolved from `curriculum`'s roster."""
    try:
        pool = yaml.safe_load(Path(path).read_text())
        agents, models = pool["agents"], pool["models"]
        for name, a in agents.items():
            a["url"]
        cur = None
        for m in models:
            # An entry may be a roster reference ({roster: <id>, via: ...});
            # the rest of the demo sees the resolved entry.
            if isinstance(m["entry"], dict) and "roster" in m["entry"]:
                cur = cur or roster.load(curriculum)
                m["entry"] = roster.resolve_entry(m["entry"], cur)
            if m["agent"] not in agents:
                raise ConfigError(f"{path}: model {m['name']!r} names agent {m['agent']!r}, "
                                  "which is not under agents")
            m["entry"]["model"]
        if len({m["name"] for m in models}) != len(models):
            raise ConfigError(f"{path}: two models share a name")
    except roster.CurriculumError as e:
        raise ConfigError(f"{path}: {e}") from None
    except (OSError, yaml.YAMLError, KeyError, TypeError, AttributeError) as e:
        raise ConfigError(f"{path}: not a pool file ({type(e).__name__}: {e})") from None
    pool.setdefault("defaults", {})
    return pool


def client_for(agent: dict) -> podagent.AgentClient:
    token = os.environ.get(agent.get("token_env") or "") or None
    return podagent.AgentClient(agent["url"], token)


# ---------------------------------------------------------------- creating a run

def new_run_id(now: datetime | None = None) -> str:
    now = now or datetime.now(timezone.utc)
    return f"demo-{now:%Y%m%dT%H%M%SZ}-{secrets.token_hex(2)}"


def variant_name(idea: int, sample: int) -> str:
    return f"idea{idea}-s{sample}"


def check_config(config: dict, pool: dict) -> dict:
    """The config with the pool's defaults filled in; raises ConfigError."""
    if not isinstance(config, dict):
        raise ConfigError("the run config must be an object")
    c = {**pool["defaults"], **config}
    ideas = c.get("ideas")
    if not isinstance(ideas, list) or not 1 <= len(ideas) <= MAX["ideas"] or not all(
            isinstance(i, str) and i.strip() and len(i) <= MAX["idea_chars"] for i in ideas):
        raise ConfigError(f"ideas: 1 to {MAX['ideas']} sentences, each up to "
                          f"{MAX['idea_chars']} characters")
    names = {m["name"] for m in pool["models"]}
    models = c.get("models")
    if not isinstance(models, list) or not 1 <= len(models) <= MAX["models"] \
            or len(set(models)) != len(models) or not set(models) <= names:
        raise ConfigError(f"models: 1 to {MAX['models']} different names from the pool "
                          f"({', '.join(sorted(names))})")
    for key, low, high in (("samples", 1, MAX["samples"]), ("retries", 0, MAX["retries"]),
                           ("time_limit_s", *TIME_LIMIT)):
        v = c.get(key)
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not low <= v <= high \
                or (key != "time_limit_s" and v != int(v)):
            raise ConfigError(f"{key}: a number from {low} to {high}")
    if c.get("facts", "none") not in facts.CONDITIONS:
        raise ConfigError(f"facts: one of {', '.join(facts.CONDITIONS)}")
    out = {"ideas": [i.strip() for i in ideas], "models": models, "samples": int(c["samples"]),
           "retries": int(c["retries"]), "fix_syntax": bool(c.get("fix_syntax", False)),
           "facts": c.get("facts", "none"), "time_limit_s": float(c["time_limit_s"]),
           # The spending cap comes from the pool file only: a viewer can't raise it.
           "budget_usd": pool["defaults"].get("budget_usd")}
    if c.get("ingredients") is not None:
        try:
            out["ingredients"] = design_report.check_ingredients(c["ingredients"], ideas)
        except ValueError as e:
            raise ConfigError(str(e)) from None
    return out


def write_variants(run_dir: Path, ideas: list[str], samples: int,
                   prompt: str | None = None) -> None:
    """tasks/design3/idea<i>-s<s>/ for every idea and sample: the template's
    prompt with the idea in it (the template that asks for a foe picture as
    well as the character), or `prompt` when given, and the full-game task's
    check files."""
    for i, idea in enumerate(ideas):
        for s in range(samples):
            d = run_dir / "tasks" / TASK / variant_name(i, s)
            d.mkdir(parents=True)
            (d / "prompt.txt").write_text(
                prompt if prompt is not None else games.fill_template(idea, games.FOE_TEMPLATE))
            for name in ("check.toml", "check.py"):
                shutil.copy(TEMPLATE_VARIANT / name, d / name)


def mode_of(config: dict) -> str:
    return "tool-feedback" if config["retries"] else "one-shot"


def definition(run_id: str, config: dict, entries: list[dict]) -> dict:
    """The experiment definition for one agent: its models, and one task entry
    for each idea and sample, each sample number with its own seed."""
    defn = {"experiment": run_id, "models": entries, "facts": [config["facts"]],
            "tasks": [{"id": TASK, "variants": [variant_name(i, s)], "seed": BASE_SEED + s}
                      for i in range(len(config["ideas"])) for s in range(config["samples"])],
            "modes": [mode_of(config)], "samples": 1,
            # One request may take the whole run's time; the run's limit stops it.
            "timeout": config["time_limit_s"],
            "fix_syntax": config["fix_syntax"]}
    if config["retries"]:
        defn["retries"] = config["retries"]
    if config.get("budget_usd") is not None:
        defn["budget_usd"] = config["budget_usd"]
    defn["parallel"] = len(entries) * len(defn["tasks"])
    return defn


def git_sha() -> str:
    try:
        return subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True,
                              text=True).stdout.strip()
    except OSError:
        return ""


def write_json(path: Path, obj) -> None:
    tmp = path.with_name(f".{path.name}.tmp")
    tmp.write_text(json.dumps(obj, indent=2) + "\n")
    os.replace(tmp, path)


def create_run(config: dict, pool: dict, out: Path, run_id: str | None = None, *,
               prompt: str | None = None, facts_toml: str | None = None,
               seed: int | None = None, relaunch: dict | None = None) -> dict:
    """Check the config and write the run folder: run.json, the variants and
    each agent's definition. Nothing is sent yet (dispatch). Returns run.json's
    content.

    A relaunch (tbd.demo.relaunch) also gives the prompt every variant gets,
    the fact file its agents get as their whole store (facts/agent.toml in
    the run folder, sent in place of the checkout's facts/), the seed of the
    game it repeats, and its label, kept in run.json as "relaunch"."""
    config = check_config(config, pool)
    run_id = run_id or new_run_id()
    run_dir = out / run_id
    run_dir.mkdir(parents=True)   # fails if it exists: runs are never overwritten
    write_variants(run_dir, config["ideas"], config["samples"], prompt)
    facts_root = facts.FACTS
    if facts_toml is not None:
        facts_root = run_dir / "facts"
        facts_root.mkdir()
        (facts_root / "agent.toml").write_text(facts_toml)
    by_name = {m["name"]: m for m in pool["models"]}
    models = [{"name": n, "maker": by_name[n].get("maker"), "agent": by_name[n]["agent"],
               "model": str(by_name[n]["entry"]["model"])} for n in config["models"]]
    agents = {}
    for name in dict.fromkeys(m["agent"] for m in models):
        entries = [by_name[m["name"]]["entry"] for m in models if m["agent"] == name]
        defn = definition(run_id, config, entries)
        if seed is not None:
            for t in defn["tasks"]:
                t["seed"] = seed
        try:   # the same check the agent's pod runner will make, against this
            # run's variants and the facts it will be sent
            experiment.expand(defn, root=run_dir / "tasks", facts_root=facts_root)
        except experiment.DefinitionError as e:
            raise ConfigError(f"agent {name}: {e}") from None
        (run_dir / f"{name}.yaml").write_text(yaml.safe_dump(defn, sort_keys=False))
        agents[name] = {"url": pool["agents"][name]["url"],
                        "token_env": pool["agents"][name].get("token_env"),
                        "state": RUNNING, "error": None, "sent": False}
    run = {"id": run_id, "created": datetime.now(timezone.utc).isoformat(timespec="seconds"),
           "state": ACTIVE, "config": config, "models": models, "agents": agents,
           "git_sha": git_sha()}
    if relaunch is not None:
        run["relaunch"] = relaunch
    write_json(run_dir / "run.json", run)
    return run


# ---------------------------------------------------------------- sending and collecting

class Collector:
    """Sends a run to its agents and collects it, on its own thread. Every
    change to run.json goes through here, one at a time."""

    def __init__(self, run_dir: Path, client_for=client_for, poll_s: float = POLL_S,
                 on_posted=None, reporter: design_report.Reporter | None = None):
        self.run_dir, self.client_for, self.poll_s = Path(run_dir), client_for, poll_s
        self.on_posted, self.reporter = on_posted, reporter
        self.run = json.loads((self.run_dir / "run.json").read_text())
        self.lock = threading.Lock()
        self.thread = threading.Thread(target=self._work, daemon=True, name=f"run-{self.run['id']}")
        self.started = time.monotonic()

    def start(self) -> None:
        self.thread.start()

    def _save(self) -> None:
        write_json(self.run_dir / "run.json", self.run)

    def _fail(self, name: str, why: str) -> None:
        with self.lock:
            self.run["agents"][name].update(state=FAILED, error=why)
            self._save()

    def _send(self) -> None:
        """Each agent gets the same bundle and its own definition. An agent
        that was already sent the run (the server restarted) is left alone."""
        todo = [n for n, a in self.run["agents"].items() if a["state"] == RUNNING and not a["sent"]]
        if not todo:
            return
        own_facts = self.run_dir / "facts"   # a relaunch's, sent in place of the store
        bundle = podagent.make_bundle(extra_tasks=self.run_dir / "tasks",
                                      facts=own_facts if own_facts.is_dir() else None)
        for name in todo:
            agent = self.run["agents"][name]
            try:
                client = self.client_for(agent)
                sha = client.put_bundle(bundle)
                client.start(self.run["id"], sha, (self.run_dir / f"{name}.yaml").read_text(),
                             self.run["config"]["time_limit_s"], self.run.get("git_sha") or "")
            except podagent.AgentError as e:
                self._fail(name, f"the agent did not take the run: {e}")
                continue
            with self.lock:
                agent["sent"] = True
                self._save()

    def _work(self) -> None:
        try:
            if self.reporter:   # games that arrived before the server last stopped
                self.reporter.notify(self.run_dir)
            self._send()
            deadline = self.started + self.run["config"]["time_limit_s"] + LOST_MARGIN_S
            while any(a["state"] == RUNNING for a in self.run["agents"].values()):
                for name, agent in self.run["agents"].items():
                    if agent["state"] == RUNNING:
                        self._poll(name, agent, time.monotonic() > deadline)
                time.sleep(self.poll_s)
        finally:
            with self.lock:
                self.run["state"] = DONE
                self._save()

    def _poll(self, name: str, agent: dict, overdue: bool) -> None:
        client = self.client_for(agent)
        try:
            status = client.run(self.run["id"])
        except podagent.AgentError as e:
            if overdue:
                self._fail(name, f"the agent stopped answering: {e}")
            return
        write_json(self._agent_file(name), status)
        arrived = False
        for job in status["jobs"]:
            for sample in job["samples"]:
                dest = self.run_dir / "live" / name / job["job"]
                if sample["state"] in ("finished", "stopped") and sample["attempts"] \
                        and not (dest / f"sample-{sample['sample']:02d}").exists():
                    try:
                        unpack_sample(client.sample(self.run["id"], job["job"], sample["sample"]),
                                      dest)
                        arrived = True
                    except (podagent.AgentError, tarfile.TarError, OSError):
                        pass   # asked again on the next poll
        if arrived:
            self.arrived()
        if status["state"] != "running":
            if not status.get("archive"):
                try:   # the pod runner's last words usually say why
                    last = [l for l in client.log(self.run["id"]).splitlines() if l.strip()][-1][:300]
                except (podagent.AgentError, IndexError):
                    last = ""
                return self._fail(name, f"the agent's run ended (exit {status.get('exit_code')}) "
                                        "without an archive" + (f": {last}" if last else ""))
            try:
                store_archive(client, self.run["id"], self.run_dir / "agents" / name)
            except (podagent.AgentError, podfetch.FetchError, OSError, KeyError) as e:
                if overdue:
                    self._fail(name, f"the archive could not be stored: {e}")
                return
            with self.lock:
                agent.update(state=ENDED, exit_code=status.get("exit_code"),
                             ended=status["state"])
                self._save()
            if self.reporter:   # the games' folders are now under agents/
                self.reporter.notify(self.run_dir)
        elif overdue:
            self._fail(name, "the agent's run was still going long after its time limit")

    def arrived(self) -> None:
        """New games are on disk. With a reporter, their design reports are
        made on its thread, and the games with no ROM go to the debugger
        once theirs are written, so each request carries its report.
        Without one, they go to the debugger now."""
        if self.reporter:
            self.reporter.notify(self.run_dir, then=self.post_debug)
        else:
            self.post_debug()

    def post_debug(self) -> None:
        """Queue the games that arrived with no ROM for the debugger
        (tbd.demo.debug). A failure here must not stop the collecting."""
        try:
            if debug.post_no_rom(self.run_dir, run_state(self.run_dir)) and self.on_posted:
                self.on_posted()
        except Exception as e:   # noqa: BLE001
            print(f"[demo] could not post {self.run['id']}'s failures to the debugger: "
                  f"{type(e).__name__}: {e}", flush=True)

    def _agent_file(self, name: str) -> Path:
        d = self.run_dir / "live" / name
        d.mkdir(parents=True, exist_ok=True)
        return d / "status.json"

    def cancel(self) -> None:
        for name, agent in self.run["agents"].items():
            if agent["state"] == RUNNING:
                try:
                    self.client_for(agent).cancel(self.run["id"])
                except podagent.AgentError:
                    pass


def unpack_sample(data: bytes, dest: Path) -> None:
    """A sample archive (podagent.sample_archive) into dest: config.json and
    sample-NN/... Only plain files below dest; the sample folder appears
    whole, by a rename, so a reader never sees half of it."""
    with tempfile.TemporaryDirectory(prefix=".sample-", dir=_made(dest)) as tmp:
        with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as tar:
            for m in tar.getmembers():
                parts = Path(m.name).parts
                if not m.isfile() or Path(m.name).is_absolute() or ".." in parts:
                    raise tarfile.TarError(f"unexpected entry {m.name!r}")
                out = Path(tmp).joinpath(*parts)
                out.parent.mkdir(parents=True, exist_ok=True)
                with tar.extractfile(m) as src:
                    out.write_bytes(src.read())
        for child in Path(tmp).iterdir():
            if not (dest / child.name).exists():
                child.rename(dest / child.name)


def _made(d: Path) -> Path:
    d.mkdir(parents=True, exist_ok=True)
    return d


def store_archive(client, run_id: str, dest: Path) -> None:
    """Download the agent's archive of the run, check it against its manifest
    (sha256, file count, plain files only: podfetch.check_and_unpack) and
    unpack it as dest/, with jobs/ directly inside."""
    if dest.exists():
        return
    data, manifest = client.archive(run_id)
    with tempfile.TemporaryDirectory(prefix=".archive-", dir=_made(dest.parent)) as tmp:
        path = Path(tmp) / "run.tar.gz"
        path.write_bytes(data)
        unpacked = podfetch.check_and_unpack(path, manifest, Path(tmp) / "unpacked")
        unpacked.rename(dest)


# ---------------------------------------------------------------- a run's state

def _attempts(sample_dir: Path) -> list[dict]:
    out = []
    for d in sorted((p for p in sample_dir.glob("attempt-*") if p.is_dir()),
                    key=lambda p: int(p.name.split("-")[1])):
        try:
            grade = json.loads((d / "attempt.json").read_text()).get("grade") or {}
        except (OSError, ValueError):
            grade = {}
        out.append({"attempt": int(d.name.split("-")[1]),
                    "category": "pass" if grade.get("ok") else grade.get("category") or "stopped",
                    "detail": grade.get("detail") or ""})
    return out


def run_state(run_dir: Path) -> dict:
    """The run for the demo's pages, from the run folder alone.

    cells: one for each idea, model and sample, with
      state   "pending", "running", or a finished state: "passed" (a ROM that
              passed the check), "fails_check" (a ROM, none passed), "no_rom".
      reason  for no_rom: the last attempt's failure, or why there was no attempt.
      name, manual; and paths under the run folder, when they exist:
      screenshot, rom, character_png, foe_png; folder (the sample's), attempts;
      design_report, once the game's report is written (tbd.demo.report).
    counts: cells by state. state: "active" or "done"."""
    run_dir = Path(run_dir)
    run = json.loads((run_dir / "run.json").read_text())
    config = run["config"]
    statuses = {}
    for name in run["agents"]:
        try:
            status = json.loads((run_dir / "live" / name / "status.json").read_text())
            statuses[name] = {j["job"]: j for j in status["jobs"]}
        except (OSError, ValueError, KeyError):
            statuses[name] = {}

    def rel(path: Path | None) -> str | None:
        return path.relative_to(run_dir).as_posix() if path and path.exists() else None

    cells = []
    for i in range(len(config["ideas"])):
        for mi, model in enumerate(run["models"]):
            for s in range(config["samples"]):
                agent = run["agents"][model["agent"]]
                job = experiment.job_id(model["model"], TASK, variant_name(i, s),
                                        config["facts"], mode_of(config))
                cell = {"idea": i, "model": mi, "sample": s, "job": job, "state": "pending",
                        "reason": None, "name": None, "manual": None, "screenshot": None,
                        "rom": None, "character_png": None, "foe_png": None, "folder": None,
                        "design_report": None, "attempts": []}
                folders = [run_dir / "agents" / model["agent"] / "jobs" / job / "sample-00",
                           run_dir / "live" / model["agent"] / job / "sample-00"]
                folder = next((f for f in folders if f.is_dir()), None)
                live = (statuses[model["agent"]].get(job) or {}).get("samples") or [{}]
                if folder:
                    view = games.sample_view(folder)
                    shown = view["attempt"]
                    cell.update(state=view["state"], name=view["name"], manual=view["manual"],
                                character_png=rel(view["character_png"]),
                                foe_png=rel(view["foe_png"]), folder=rel(folder),
                                design_report=rel(folder / design_report.REPORT),
                                attempts=_attempts(folder),
                                screenshot=rel(shown / "screenshot.png") if shown else None,
                                rom=rel(shown / PROG_ROM) if shown else None)
                    if view["state"] == games.NO_ROM:
                        cell["reason"] = (f"{view['category']}: {view['detail'] or ''}".strip(": ")
                                          if view["category"] else "stopped before an attempt finished")
                    elif view["state"] == games.FAILS_CHECK:
                        cell["reason"] = view["detail"]
                elif agent["state"] == FAILED:
                    cell.update(state=games.NO_ROM, reason=agent["error"])
                elif agent["state"] == ENDED or run["state"] == DONE:
                    cell.update(state=games.NO_ROM, reason="the run ended before this game started")
                # "finished" with no folder yet: its files are on their way here.
                elif live[0].get("state") in ("running", "finished"):
                    cell.update(state="running", attempts=[{"attempt": n + 1, "category": None,
                                                            "detail": ""}
                                                           for n in range(live[0].get("attempts", 0))])
                    cell["reason"] = live[0].get("category")   # the last finished attempt's result
                cells.append(cell)
    counts: dict[str, int] = {}
    for c in cells:
        counts[c["state"]] = counts.get(c["state"], 0) + 1
    return {"id": run["id"], "created": run["created"], "state": run["state"],
            "ideas": config["ideas"], "models": [{k: m[k] for k in ("name", "maker", "model")}
                                                 for m in run["models"]],
            "samples": config["samples"], "config": config,
            "relaunch": run.get("relaunch"),
            "agents": {n: {"state": a["state"], "error": a["error"]}
                       for n, a in run["agents"].items()},
            "cells": cells, "counts": counts, "total": len(cells)}


def list_runs(out: Path) -> list[dict]:
    """Every run under `out`, newest first: id, created, state, ideas, model
    names and counts."""
    found = []
    for path in sorted(Path(out).glob("*/run.json"), reverse=True):
        try:
            s = run_state(path.parent)
        except (OSError, ValueError, KeyError):
            continue
        found.append({k: s[k] for k in ("id", "created", "state", "ideas", "samples",
                                        "counts", "total", "relaunch")}
                     | {"models": [m["name"] for m in s["models"]]})
    return sorted(found, key=lambda r: r["created"], reverse=True)


# ---------------------------------------------------------------- one run at a time

class Runs:
    """The server's runs: creates one at a time, and goes on collecting a run
    that was active when the server last stopped."""

    def __init__(self, out: Path, pool: dict, client_for=client_for, poll_s: float = POLL_S,
                 on_posted=None, reporter: design_report.Reporter | None = None):
        self.out, self.pool, self.client_for, self.poll_s = Path(out), pool, client_for, poll_s
        self.on_posted, self.reporter = on_posted, reporter
        self.lock = threading.Lock()
        self.collector: Collector | None = None
        self.debugger: str | None = None   # the debugging backend's name, for the page
        self.out.mkdir(parents=True, exist_ok=True)
        for path in sorted(self.out.glob("*/run.json")):
            try:
                active = json.loads(path.read_text()).get("state") == ACTIVE
            except (OSError, ValueError):
                continue
            if active and not self.busy():
                self._collect(path.parent)

    def busy(self) -> bool:
        return self.collector is not None and self.collector.thread.is_alive()

    def _collect(self, run_dir: Path) -> None:
        self.collector = Collector(run_dir, self.client_for, self.poll_s, self.on_posted,
                                   self.reporter)
        self.collector.start()

    def start(self, config: dict) -> dict:
        with self.lock:
            if self.busy():
                raise Busy(f"run {self.collector.run['id']} is still active; one run at a time")
            run = create_run(config, self.pool, self.out)
            self._collect(self.out / run["id"])
        return run_state(self.out / run["id"])

    def relaunch(self, run_id: str, request_id: str, use_facts: bool, use_prompt: bool) -> dict:
        """Launch a debugging request's recommendation as a run of its own
        (tbd.demo.relaunch), under the one-run-at-a-time rule."""
        from tbd.demo import relaunch

        request_dir = self.run_dir(run_id) / "debug" / request_id
        if not podagent.ID.fullmatch(request_id) or not (request_dir / "request.json").is_file():
            raise KeyError(request_id)
        with self.lock:
            if self.busy():
                raise Busy(f"run {self.collector.run['id']} is still active; one run at a time")
            run = relaunch.launch(request_dir, self.pool, self.out, use_facts, use_prompt)
            self._collect(self.out / run["id"])
        return run_state(self.out / run["id"])

    def run_dir(self, run_id: str) -> Path:
        path = self.out / run_id
        if not podagent.ID.fullmatch(run_id) or not (path / "run.json").exists():
            raise KeyError(run_id)
        return path

    def cancel(self, run_id: str) -> dict:
        path = self.run_dir(run_id)
        if self.busy() and self.collector.run["id"] == run_id:
            self.collector.cancel()
        return run_state(path)
