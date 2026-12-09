"""The design report on a finished game's pictures: does the CHARACTER (and
the FOE, when the game drew one) show what the idea asked for, and which
model does the character look like it was drawn by?

The demo server writes one report for each finished game that drew a
picture, as design-report.json in the game's sample folder. A Reporter does
the work on its own thread, after the collector has stored the game's
files, so the cube never waits for it. The debugging queue copies the report
into a request's inputs (tbd.demo.debug._copy_inputs).

The subjects are the idea's character and foe words. The builder sends the
ingredients it composed each sentence from (runs.check_config keeps them in
the run config as "ingredients"). A word counts as the builder's when the
sentence still contains it. Otherwise one short call to the namer model reads
the sentence and names the character and foe. Each word records how it was
found: "builder" or "namer". A run's subjects are worked out once and kept in
the run folder as subjects.json.

Fidelity (tbd.eval.describe, as the design1 study used it): the describer
sees one picture alone and says in one sentence what it shows. The judge
reads that sentence and picks which of the run's subjects it matches (every
idea's character and foe), or "none of these". The embedding similarity is
the cosine between the description and each subject. A picture is "matched"
when the judge picks its own subject.

Authorship (tbd.eval.authorship): a saved classifier's guess of which model
drew the character, with its probability, next to the model that did.

The models, the classifier and how many times each picture is described come
from a report config (demo/report.yaml, load_settings). Either part can be
left out; with neither, there is no report.

A failure never stops anything else: it is written into the report (a
picture's "error", the subjects' "error", or the report's "error"), and the
report is not tried again, so a broken model is not paid for twice. Delete a
design-report.json to have it made again.

design-report.json:

    {"report_version", "created", "run", "game": {"idea", "idea_text", "model",
     "model_id", "sample"},
     "subjects": {"character": {"word", "found"}, "foe": {"word", "found"}},
     "fidelity": {"describer", "judge", "embed", "repeats", "options",
                  "pictures": {"character" | "foe": {
                      "subject", "rows", "matched" (share of repeats),
                      "similarity" (mean cosine to its subject),
                      "descriptions": [{"repeat", "text", "answer", "pick",
                                        "matched", "cosine": {option: x}}]}
                      | {"subject", "rows", "error"}}},
     "authorship": {"guess", "guess_name", "probability", "probabilities",
                    "truth", "truth_name", "correct", "known",
                    "trained_on_this_run", "classifier": {...}},
     "error"}      only the parts that ran
"""

from __future__ import annotations

import json
import os
import queue
import re
import shutil
import threading
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

import yaml

from tbd.eval import authorship, describe, games
from tbd.eval.catalog import design_key
from tbd.paths import ROOT

REPORT = "design-report.json"
SUBJECTS = "subjects.json"
REPORT_VERSION = 1
DEFAULT_CONFIG = ROOT / "demo" / "report.yaml"
# The builder's ingredients (tbd/demo/static/app.js, PARTS), and the two that
# are subjects.
PARTS = ("character", "action", "foe", "journey", "location")
SUBJECT_PARTS = ("character", "foe")
MAX_INGREDIENT_CHARS = 100
NAMER_PROMPT = (
    "Here is a one-sentence idea for a video game:\n\n{idea}\n\n"
    "Name the player's character, and the main foe: the thing the player avoids or fights. "
    "Use the sentence's own words, each as a short noun phrase such as \"a frog\" or "
    "\"traffic\". Answer in exactly two lines and nothing else:\n"
    "CHARACTER: <the character>\nFOE: <the foe, or none>")
_THINK = describe._THINK
_NAMED = re.compile(r"^\W*(CHARACTER|FOE)\W*:\s*(.*?)\s*$", re.IGNORECASE)


class ConfigError(ValueError):
    """The report config can't be used."""


@dataclass
class Settings:
    """What the report uses. A part whose models are None doesn't run."""
    describer: describe.ModelSpec | None = None
    judge: describe.ModelSpec | None = None
    embed: str | None = None                  # an Ollama embedding model
    namer: describe.ModelSpec | None = None
    repeats: int = 1
    temperature: float = 0.7
    seed: int = 42
    base_url: str | None = None               # for openai-compat models
    api_key_env: str | None = None
    timeout_s: float = 120.0
    authorship_model: Path | None = None
    authorship: dict | None = None            # the loaded classifier

    @property
    def fidelity(self) -> bool:
        return self.describer is not None and self.judge is not None

    @property
    def active(self) -> bool:
        return self.fidelity or self.authorship is not None

    def clients(self) -> describe.Clients:
        return describe.Clients(base_url=self.base_url, api_key_env=self.api_key_env,
                                timeout_s=self.timeout_s, num_thread=describe.env_num_thread())


def _spec(conf: dict, key: str) -> describe.ModelSpec | None:
    if not conf.get(key):
        return None
    try:
        return describe.ModelSpec.parse(str(conf[key]))
    except ValueError as e:
        raise ConfigError(f"{key}: {e}") from None


def load_settings(path: Path, log=print) -> Settings:
    """The report config (demo/report.yaml). A classifier path that is
    relative is taken from the checkout's root; when the file isn't there,
    authorship is left out and `log` says so."""
    try:
        conf = yaml.safe_load(Path(path).read_text()) or {}
        if not isinstance(conf, dict):
            raise TypeError("the file must hold a mapping")
        compat = conf.get("openai_compat") or {}
        s = Settings(describer=_spec(conf, "describer"), judge=_spec(conf, "judge"),
                     embed=conf.get("embed") or None, namer=_spec(conf, "namer"),
                     repeats=int(conf.get("repeats", 1)),
                     temperature=float(conf.get("temperature", 0.7)),
                     seed=int(conf.get("seed", 42)), base_url=compat.get("base_url"),
                     api_key_env=compat.get("api_key_env"),
                     timeout_s=float(conf.get("timeout_s", 120)))
    except (OSError, yaml.YAMLError, TypeError, ValueError, AttributeError) as e:
        if isinstance(e, ConfigError):
            raise ConfigError(f"{path}: {e}") from None
        raise ConfigError(f"{path}: not a report config ({type(e).__name__}: {e})") from None
    if not 1 <= s.repeats <= 5:
        raise ConfigError(f"{path}: repeats: 1 to 5")
    if bool(s.describer) != bool(s.judge):
        raise ConfigError(f"{path}: the describer and the judge go together; give both or neither")
    if conf.get("authorship_model"):
        p = Path(conf["authorship_model"]).expanduser()
        s.authorship_model = p if p.is_absolute() else ROOT / p
        try:
            s.authorship = authorship.load_model(s.authorship_model)
        except FileNotFoundError:
            log(f"[demo] no authorship classifier at {s.authorship_model}; "
                "the report leaves authorship out")
        except (OSError, ValueError, KeyError, TypeError) as e:
            raise ConfigError(f"{path}: authorship_model: {type(e).__name__}: {e}") from None
    return s


def check_models(settings: Settings, clients) -> str | None:
    """Why the report's models can't be used now, or None. Sends no paid
    request (describe.Clients.check: Ollama's model list, Anthropic's free
    model lookup)."""
    if not settings.fidelity:
        return None
    specs = [s for s in (settings.describer, settings.judge, settings.namer) if s]
    if any(s.provider == "openai-compat" for s in specs):
        if not settings.base_url:
            return "an openai-compat model needs openai_compat.base_url"
        if settings.api_key_env and not os.environ.get(settings.api_key_env):
            return f"{settings.api_key_env} is not set in the server's environment"
    ollama = [s.model for s in specs if s.provider == "ollama"]
    embed = settings.embed or (ollama[0] if ollama else None)
    return clients.check(specs, embed) if embed else None


# ---------------------------------------------------------------- subjects

def check_ingredients(ingredients, ideas: list[str]) -> list[dict | None]:
    """The builder's ingredients for each idea, checked: a list as long as
    the ideas, each None or {part: words} with parts from PARTS. Raises
    ValueError."""
    if not isinstance(ingredients, list) or len(ingredients) != len(ideas):
        raise ValueError("ingredients: one entry for each idea (null for none)")
    out = []
    for item in ingredients:
        if item is None:
            out.append(None)
            continue
        if not isinstance(item, dict) or not set(item) <= set(PARTS) or not all(
                isinstance(v, str) and len(v) <= MAX_INGREDIENT_CHARS for v in item.values()):
            raise ValueError(f"ingredients: each is null or an object with some of "
                             f"{', '.join(PARTS)}, each a string of up to "
                             f"{MAX_INGREDIENT_CHARS} characters")
        out.append({k: v.strip() for k, v in item.items() if v.strip()})
    return out


def _contains(sentence: str, words: str) -> bool:
    return re.search(rf"(?<!\w){re.escape(words.lower())}(?!\w)", sentence.lower()) is not None


def builder_words(idea: str, ingredients: dict | None) -> dict:
    """{"character": ..., "foe": ...}: the builder's word when the sentence
    still contains it, else None."""
    ingredients = ingredients or {}
    return {p: ({"word": ingredients[p], "found": "builder"}
                if ingredients.get(p) and _contains(idea, ingredients[p]) else None)
            for p in SUBJECT_PARTS}


def parse_named(text: str) -> dict:
    """The namer's answer as {"character": words or None, "foe": ...}."""
    out = {p: None for p in SUBJECT_PARTS}
    text = re.sub(r"\s+(FOE\W*:)", r"\n\1", text, flags=re.IGNORECASE)   # both on one line
    for line in text.splitlines():
        m = _NAMED.match(line)
        if m and out[m.group(1).lower()] is None:
            value = m.group(2).strip().strip("\"'.*").strip()
            if value and value.lower() not in ("none", "n/a", "nothing", "no foe"):
                out[m.group(1).lower()] = value[:MAX_INGREDIENT_CHARS]
    return out


def name_subjects(idea: str, settings: Settings, clients) -> dict:
    """One call to the namer model: {"character", "foe", "answer"}."""
    messages = [{"role": "user", "content": NAMER_PROMPT.format(idea=idea)}]
    reply = clients.chat(settings.namer, messages, None, temperature=0.0, seed=settings.seed,
                         max_tokens=describe.default_max_tokens(settings.namer))
    answer = _THINK.sub("", (reply.get("message") or {}).get("content") or "").strip()
    return {**parse_named(answer), "answer": answer}


def find_subjects(ideas: list[str], ingredients: list[dict | None] | None, settings: Settings,
                  clients) -> list[dict]:
    """Each idea's character and foe: {"character": {"word", "found"} or
    None, "foe": ..., and "namer": {"model", "answer"} or {"model", "error"}
    when the namer was asked}. The namer is asked only about an idea with a
    word the builder's ingredients don't give."""
    ingredients = ingredients or [None] * len(ideas)
    out = []
    for idea, ing in zip(ideas, ingredients):
        words = builder_words(idea, ing)
        if all(words.values()):
            out.append(words)
            continue
        if settings.namer is None:
            out.append({**words, "namer": {"model": None,
                                           "error": "no namer model is configured"}})
            continue
        try:
            named = name_subjects(idea, settings, clients)
        except Exception as e:   # noqa: BLE001 -- recorded; the report goes on without it
            out.append({**words, "namer": {"model": str(settings.namer),
                                           "error": f"{type(e).__name__}: {e}"[:300]}})
            continue
        for p in SUBJECT_PARTS:
            if words[p] is None and named[p]:
                words[p] = {"word": named[p], "found": "namer"}
        out.append({**words, "namer": {"model": str(settings.namer), "answer": named["answer"]}})
    return out


def run_subjects(run_dir: Path, settings: Settings, clients) -> list[dict]:
    """The run's subjects, from subjects.json, worked out and saved the
    first time."""
    path = Path(run_dir) / SUBJECTS
    try:
        return json.loads(path.read_text())["ideas"]
    except (OSError, ValueError, KeyError):
        pass
    config = json.loads((Path(run_dir) / "run.json").read_text())["config"]
    ideas = find_subjects(config["ideas"], config.get("ingredients"), settings, clients)
    _write_json(path, {"created": _now(), "ideas": ideas})
    return ideas


def options_of(subjects: list[dict]) -> list[str]:
    """The judge's options: every idea's character and foe, once each, in order."""
    words = [s[p]["word"] for s in subjects for p in SUBJECT_PARTS if s.get(p)]
    seen, out = set(), []
    for w in words:
        if w.lower() not in seen:
            seen.add(w.lower())
            out.append(w)
    return out


# ---------------------------------------------------------------- one picture

def score_picture(rows: list[str], subject: str | None, options: list[str],
                  settings: Settings, clients) -> dict:
    """Describe the picture `repeats` times, and judge and embed each
    description. Raises on any model's failure."""
    shown = describe.centred(design_key(rows))
    messages, images, _ = describe.describe_request(shown, "image")
    vectors = None
    found = []
    for k in range(1, settings.repeats + 1):
        reply = clients.chat(settings.describer, messages, images,
                             temperature=settings.temperature, seed=settings.seed + k - 1,
                             max_tokens=describe.default_max_tokens(settings.describer))
        text = describe.reply_text(reply)
        if not text:
            raise ValueError("the describer's reply is empty")
        jreply = clients.chat(settings.judge, describe.judge_messages(text, options), None,
                              temperature=describe.JUDGE_TEMPERATURE, seed=settings.seed,
                              max_tokens=describe.default_max_tokens(settings.judge))
        answer = describe.reply_text(jreply)
        pick = describe.parse_pick(answer, options)
        cos = None
        if settings.embed and options:
            if vectors is None:
                vectors = clients.embed(settings.embed, options)
            [vec] = clients.embed(settings.embed, [text])
            cos = {o: round(describe.cosine(vec, v), 4) for o, v in zip(options, vectors)}
        found.append({"repeat": k, "text": text, "answer": answer, "pick": pick,
                      "matched": (pick == subject) if subject else None, "cosine": cos})
    matched = [d["matched"] for d in found if d["matched"] is not None]
    sims = [d["cosine"][subject] for d in found if d["cosine"] and subject in d["cosine"]]
    return {"matched": round(sum(matched) / len(matched), 4) if matched else None,
            "similarity": round(sum(sims) / len(sims), 4) if sims else None,
            "descriptions": found}


# ---------------------------------------------------------------- authorship

def guess_author(model: dict, rows: list[str], truth_id: str, run_models: list[dict],
                 run_id: str) -> dict:
    """The classifier's guess for the character, next to the model that drew
    it. Labels are canonical names (authorship.canonical_name); the run's own
    model names are shown where one matches."""
    ranked = authorship.guess(model, rows)
    label, p = ranked[0]
    names = {authorship.canonical_name(m["model"]): m["name"] for m in run_models}
    truth = authorship.canonical_name(truth_id)
    sources = (model.get("trained_on") or {}).get("sources") or []
    cv = model.get("cross_validation") or {}
    return {"guess": label, "guess_name": names.get(label, label), "probability": round(p, 4),
            "probabilities": {k: round(v, 4) for k, v in ranked},
            "truth": truth, "truth_name": names.get(truth, truth_id),
            "correct": label == truth, "known": truth in model["labels"],
            # A game the classifier learned from is not a fair test of it.
            "trained_on_this_run": any(Path(s).name == run_id for s in sources),
            "classifier": {"labels": model["labels"], "features": model["features"],
                           "accuracy": cv.get("accuracy"), "chance": cv.get("chance"),
                           "samples": (model.get("trained_on") or {}).get("samples"),
                           "trained": model.get("trained")}}


# ---------------------------------------------------------------- one game

def build_report(run_dir: Path, state: dict, cell: dict, settings: Settings, clients) -> dict:
    """The report for one finished game (a cell of runs.run_state). Never
    raises: what fails is written into the report."""
    model = state["models"][cell["model"]]
    report = {"report_version": REPORT_VERSION, "created": _now(), "run": state["id"],
              "game": {"idea": cell["idea"], "idea_text": state["ideas"][cell["idea"]],
                       "model": model["name"], "model_id": model["model"],
                       "sample": cell["sample"]}}
    try:
        view = games.sample_view(Path(run_dir) / cell["folder"])
        pictures = {p: view[p] for p in games.PICTURES
                    if view[p] and any("1" in r for r in view[p])}
        if settings.fidelity and pictures:
            subjects = run_subjects(run_dir, settings, clients)
            mine = subjects[cell["idea"]]
            report["subjects"] = {p: mine.get(p) for p in SUBJECT_PARTS}
            if mine.get("namer"):
                report["subjects"]["namer"] = mine["namer"]
            options = options_of(subjects)
            fid = {"describer": str(settings.describer), "judge": str(settings.judge),
                   "embed": settings.embed, "repeats": settings.repeats,
                   "options": options + [describe.NONE], "pictures": {}}
            for p, rows in pictures.items():
                subject = (mine.get(p) or {}).get("word")
                entry = {"subject": subject, "rows": rows}
                try:
                    entry.update(score_picture(rows, subject, options, settings, clients))
                except Exception as e:   # noqa: BLE001 -- recorded
                    entry["error"] = f"{type(e).__name__}: {e}"[:300]
                fid["pictures"][p] = entry
            report["fidelity"] = fid
        if settings.authorship is not None and pictures.get("character"):
            report["authorship"] = guess_author(settings.authorship, pictures["character"],
                                                model["model"], state["models"], state["id"])
            report["authorship"]["classifier"]["path"] = str(settings.authorship_model or "")
    except Exception as e:   # noqa: BLE001 -- recorded
        report["error"] = f"{type(e).__name__}: {e}"[:300]
    return report


def wants_report(cell: dict, settings: Settings) -> bool:
    """A finished game with a picture the report would use."""
    if not cell.get("folder"):
        return False
    if settings.fidelity and (cell.get("character_png") or cell.get("foe_png")):
        return True
    return settings.authorship is not None and bool(cell.get("character_png"))


# ---------------------------------------------------------------- the reporter

class Reporter:
    """Writes the reports of a run's finished games, on its own thread, one
    run's sweep at a time. notify(run_dir) asks for a sweep; `then`, if
    given, is called once the sweep has done the games with no ROM (the
    ones the debugging queue takes), so their requests carry the report.
    `state_of` is runs.run_state (passed in, to keep the import one way)."""

    def __init__(self, settings: Settings, state_of, clients=None, log=print):
        self.settings, self.state_of, self.log = settings, state_of, log
        self.clients = clients if clients is not None else settings.clients()
        self.queue: queue.Queue = queue.Queue()
        self.thread = threading.Thread(target=self._work, daemon=True, name="design-report")
        self.thread.start()

    def notify(self, run_dir: Path, then=None) -> None:
        self.queue.put((Path(run_dir), then))

    def idle(self) -> bool:
        return self.queue.unfinished_tasks == 0

    def _work(self) -> None:
        while True:
            run_dir, then = self.queue.get()
            called = []

            def once():
                if then and not called:
                    called.append(True)
                    then()
            try:
                self.sweep(run_dir, once)
            except Exception as e:   # noqa: BLE001 -- the thread must go on
                self.log(f"[demo] design reports for {run_dir.name} stopped: "
                         f"{type(e).__name__}: {e}")
                _call(once, self.log)
            finally:
                self.queue.task_done()

    def sweep(self, run_dir: Path, then=None) -> None:
        state = self.state_of(run_dir)
        cells = sorted((c for c in state["cells"] if wants_report(c, self.settings)),
                       key=lambda c: c["state"] != games.NO_ROM)
        called = then is None
        for cell in cells:
            if not called and cell["state"] != games.NO_ROM:
                _call(then, self.log)
                called = True
            self.ensure(run_dir, state, cell)
        if not called:
            _call(then, self.log)

    def ensure(self, run_dir: Path, state: dict, cell: dict) -> None:
        """The cell's report in its folder: kept if there, copied from the
        game's other folder (a game moves from live/ to agents/ when the
        agent's archive is stored), else made."""
        folder = Path(run_dir) / cell["folder"]
        if (folder / REPORT).exists():
            return
        for other in _other_folders(run_dir, folder):
            if (other / REPORT).is_file():
                shutil.copy(other / REPORT, folder / f".{REPORT}.tmp")
                (folder / f".{REPORT}.tmp").replace(folder / REPORT)
                return
        _write_json(folder / REPORT, build_report(run_dir, state, cell, self.settings,
                                                  self.clients))


def _other_folders(run_dir: Path, folder: Path) -> list[Path]:
    """The same sample's folder in the other place it can be: live/<agent>/<job>/
    and agents/<agent>/jobs/<job>/ (tbd.demo.runs)."""
    rel = folder.relative_to(run_dir).parts
    if rel[0] == "agents" and len(rel) == 5:      # agents/<agent>/jobs/<job>/sample-00
        return [Path(run_dir, "live", rel[1], rel[3], rel[4])]
    if rel[0] == "live" and len(rel) == 4:        # live/<agent>/<job>/sample-00
        return [Path(run_dir, "agents", rel[1], "jobs", rel[2], rel[3])]
    return []


def _call(fn, log) -> None:
    try:
        fn()
    except Exception as e:   # noqa: BLE001
        log(f"[demo] after the design reports: {type(e).__name__}: {e}")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _write_json(path: Path, obj) -> None:
    tmp = path.with_name(f".{path.name}.tmp")
    tmp.write_text(json.dumps(obj, indent=2) + "\n")
    tmp.replace(path)
