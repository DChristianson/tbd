"""Fidelity score: can a separate model tell what a sprite depicts?
(docs/design/character-study.md, "Fidelity score").

    python -m tbd.eval.describe experiments/<exp> \\
        --describer anthropic:claude-haiku-5-5 --describer ollama:mistral-small3.2 \\
        --judge ollama:phi4 [--embed nomic-embed-text] [--repeats 3] \\
        [--as image|rows] [--limit N] [--num-thread N] [--parallel N] [--out DIR] [--dry-run]

Several experiment folders can be named; their designs are read together, as
the catalog does (tbd.eval.catalog), and --out is then required.

For each describer, every distinct design (catalog key) is described
`--repeats` times. The describer gets only the sprite, never the prompt, NAME
or NOTE, and is asked for a one-sentence description of what it depicts.
Each description is then scored twice:

- embedding: the cosine similarity between Ollama /api/embed vectors of the
  description and of each subject's subject.txt (the design's own subject is
  its score);
- judge: one LLM, shared by all describers, picks which of the run's subjects
  the description matches, or "none of these".

Two baselines go through the same steps: random bitmaps that copy the height
and set-pixel count of a seeded random choice of the subject's model sprites
(author "random"), and the human sprites in tasks/<task>/<variant>/human/*.txt
when there are any (author "human").

Sprite sent: the design's cropped rows (the catalog key) centred in the
8-pixel sprite width. Image mode (default) sends a PNG with square pixels,
scaled with nearest-neighbour to about 256 px tall, dark on light, with a
2-pixel margin. `--as rows` sends the same rows as 0/1 text instead, for
describers without vision; it is an ablation, so it gets its own folder.

Weighting: a sample's score is the mean over its design's repeats, and an
author's score is the mean over its samples, so a design drawn 30 times counts
30 times. 95% confidence intervals are percentile bootstraps over samples
(attempts), with a fixed seed. The spread across repeats is reported apart,
as the describer's own inconsistency.

Output, under DIR (default experiments/<exp>/describe/):

    <describer-id>/settings.json     everything that would change a result,
                                     including the folders read ("sources");
                                     a later run with other settings is refused.
                                     A settings.json written before "sources"
                                     was recorded accepts any folders
    <describer-id>/records/<design-id>.r<k>.json
                                     one per design and repeat: the describe
                                     request and reply, the embedding model and
                                     cosines, the judge request, reply and pick.
                                     Written once, never overwritten; a rerun
                                     skips the records it finds (resume).
    <describer-id>/summary.json      derived: rebuilt from the records each run
    summary.json                     derived: every describer side by side, the
                                     mean across describers, and the designs the
                                     describers disagree on most

<describer-id> is "<provider>-<model>" with unsafe characters replaced, plus
"-rows" in rows mode and "-<tag>" with --tag. Attempts are only read.

`--dry-run` prints the requests it would send and sends none; it writes nothing.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import random
import re
import statistics
import sys
from collections import Counter, defaultdict
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from tbd.eval import tasks
from tbd.eval.catalog import (Sources, add_sources_argument, check_sources, design_id,
                              design_key, load_designs, source_names)
from tbd.eval.designs import parse_sprite, sprite_png
from tbd.eval.models import (MAX_OUTPUT_TOKENS, OLLAMA, REQUEST_TIMEOUT_S, RequestFailed,
                             ServerError, embed_body)
from tbd.paths import TASKS

DESCRIBE_VERSION = 1
PROVIDERS = ("ollama", "anthropic", "runpod", "openai-compat")
SPRITE_WIDTH = 8
IMAGE = {"format": "png", "target_height_px": 256, "margin_sprite_px": 2,
         "fg": [20, 20, 20], "bg": [240, 240, 240], "scaling": "nearest-neighbour"}
DESCRIBE_PROMPT = {
    "image": ("This image shows a tiny one-color pixel-art sprite. "
              "In one short sentence, say what it depicts."),
    "rows": ("Below is a tiny one-color pixel-art sprite, one line per row, top row first. "
             "1 is a set pixel and 0 is blank. In one short sentence, say what it depicts."
             "\n\n{rows}"),
}
NONE = "none of these"
JUDGE_PROMPT = ("Here is a one-sentence description of a small pixel-art picture:\n\n"
                "Description: {description}\n\n"
                "Which one of these subjects does the description match?\n{options}\n\n"
                "Answer with the number of the best match and nothing else.")
JUDGE_TEMPERATURE = 0.0
ANTHROPIC_MAX_TOKENS = 16000   # thinking counts, and only what is used is billed
RANDOM_PER_SUBJECT = 20
BOOTSTRAP_RESAMPLES = 2000
DISAGREEMENT_LIMIT = 20
# A describer stops after this many failures in a row. Each failure after a
# paid describe request (the judge or the embedding failing) wastes that
# request, so a dead judge must not take the whole run down with it.
MAX_CONSECUTIVE_FAILURES = 5
_THINK = re.compile(r"<think>.*?</think>", re.DOTALL)


# ---------------------------------------------------------------- models

@dataclass(frozen=True)
class ModelSpec:
    """A describer or judge: "<provider>:<model>", e.g. ollama:gemma3:12b."""
    provider: str
    model: str

    @classmethod
    def parse(cls, text: str) -> "ModelSpec":
        provider, sep, model = text.partition(":")
        if not sep or provider not in PROVIDERS or not model:
            raise ValueError(f"{text!r} is not <provider>:<model> with a provider "
                             f"from {', '.join(PROVIDERS)}")
        return cls(provider, model)

    def __str__(self) -> str:
        return f"{self.provider}:{self.model}"

    def as_dict(self) -> dict:
        return {"provider": self.provider, "model": self.model}


def describer_id(spec: ModelSpec, as_: str, tag: str | None = None) -> str:
    """The describer's folder name under describe/."""
    name = re.sub(r"[^A-Za-z0-9._-]+", "-", f"{spec.provider}-{spec.model}").strip("-.")
    return name + ("-rows" if as_ == "rows" else "") + (f"-{tag}" if tag else "")


class Clients:
    """The real model clients, picked by provider the way case0 picks them.
    Tests pass an object with the same three methods instead."""

    def __init__(self, *, endpoint: str | None = None, base_url: str | None = None,
                 api_key_env: str | None = None, effort: str = "low",
                 timeout_s: float = REQUEST_TIMEOUT_S, num_thread: int | None = None):
        self.endpoint, self.base_url, self.api_key_env = endpoint, base_url, api_key_env
        self.effort, self.timeout_s, self.num_thread = effort, timeout_s, num_thread

    def host(self, spec: ModelSpec) -> str | None:
        if spec.provider == "ollama":
            from urllib.parse import urlsplit
            u = urlsplit(OLLAMA)  # without any credentials in the URL
            return f"{u.scheme}://{u.hostname}" + (f":{u.port}" if u.port else "")
        if spec.provider == "runpod":
            return f"runpod:{self.endpoint}"
        if spec.provider == "openai-compat":
            from tbd.eval.openai_compat_client import host
            return host(self.base_url)
        return None

    def body(self, spec: ModelSpec, messages: list[dict], images: list[bytes] | None, *,
             temperature: float, seed: int, max_tokens: int) -> dict:
        """The exact request body the client would send."""
        if spec.provider == "anthropic":
            from tbd.eval.claude_client import claude_body
            return claude_body(spec.model, messages, max_tokens=max_tokens, effort=self.effort,
                               images=images)
        if spec.provider == "openai-compat":
            from tbd.eval.openai_compat_client import openai_body
            return openai_body(self.base_url, spec.model, messages, temperature=temperature,
                               seed=seed, max_tokens=max_tokens, images=images)
        if spec.provider == "runpod":
            from tbd.eval.runpod_client import runpod_input
            return {"input": runpod_input(messages, temperature=temperature, seed=seed,
                                          think=None, max_tokens=max_tokens, images=images)}
        from tbd.eval.models import ollama_body
        return ollama_body(spec.model, messages, temperature=temperature, seed=seed,
                           think=None, max_tokens=max_tokens, num_thread=self.num_thread,
                           images=images)

    def chat(self, spec: ModelSpec, messages: list[dict], images: list[bytes] | None, *,
             temperature: float, seed: int, max_tokens: int) -> dict:
        if spec.provider == "anthropic":
            import anthropic
            from tbd.eval.claude_client import claude_chat
            try:
                return claude_chat(spec.model, messages, max_tokens=max_tokens,
                                   effort=self.effort, timeout_s=self.timeout_s, save_to=None,
                                   images=images)
            except anthropic.APIStatusError as e:   # after the SDK's own retries
                raise ServerError(f"HTTP {e.status_code} from Anthropic: {e}", {}) from e
        if spec.provider == "openai-compat":
            from tbd.eval.openai_compat_client import openai_chat
            return openai_chat(self.base_url, spec.model, messages, temperature=temperature,
                               seed=seed, max_tokens=max_tokens, api_key_env=self.api_key_env,
                               timeout_s=self.timeout_s, images=images)
        if spec.provider == "runpod":
            from tbd.eval.runpod_client import runpod_chat
            return runpod_chat(self.endpoint, spec.model, messages, temperature=temperature,
                               seed=seed, think=None, max_tokens=max_tokens,
                               timeout_s=self.timeout_s, images=images)
        from tbd.eval.models import ollama_chat
        return ollama_chat(spec.model, messages, temperature=temperature, seed=seed,
                           think=None, max_tokens=max_tokens, num_thread=self.num_thread,
                           timeout_s=self.timeout_s, images=images)

    def embed(self, model: str, texts: list[str]) -> list[list[float]]:
        from tbd.eval.models import ollama_embed
        return ollama_embed(model, texts, timeout_s=self.timeout_s)

    def check(self, specs: list[ModelSpec], embed: str) -> str | None:
        """Why these models can't be used now, or None. Sends no paid request:
        Ollama's model list, and Anthropic's free model lookup."""
        ollama = [s.model for s in specs if s.provider == "ollama"] + [embed]
        from tbd.eval.experiment import ollama_check
        problem = ollama_check(list(dict.fromkeys(ollama)))
        if problem:
            return problem
        for s in specs:
            if s.provider == "anthropic":
                try:
                    import anthropic
                except ImportError:
                    return "the anthropic SDK isn't installed: pip install -e '.[eval]'"
                from tbd.eval.claude_client import make_client
                try:
                    make_client(anthropic).models.retrieve(s.model)
                except (anthropic.AnthropicError, TypeError) as e:
                    return f"Anthropic API not usable for {s.model}: {type(e).__name__}: {e}"
        return None


def env_num_thread() -> int | None:
    """TBD_NUM_THREAD, as case0 reads it; None when unset or not a number."""
    import os
    try:
        return int(os.environ.get("TBD_NUM_THREAD", "")) or None
    except ValueError:
        return None


def default_max_tokens(spec: ModelSpec) -> int:
    return ANTHROPIC_MAX_TOKENS if spec.provider == "anthropic" else MAX_OUTPUT_TOKENS


# ---------------------------------------------------------------- sprites

def centred(key: str, width: int = SPRITE_WIDTH) -> list[str]:
    """A design key's cropped rows, centred in the sprite width (the leftover
    column, if odd, goes on the right)."""
    rows = key.split("/")
    w = max(width, max(len(r) for r in rows))
    left = (w - len(rows[0])) // 2
    return [("0" * left + r).ljust(w, "0") for r in rows]


def sprite_image(rows: list[str]) -> tuple[bytes, dict]:
    """The PNG a describer sees, and its settings (IMAGE plus the scale and size)."""
    margin = IMAGE["margin_sprite_px"]
    cells_tall = len(rows) + 2 * margin
    scale = max(1, round(IMAGE["target_height_px"] / cells_tall))
    png = sprite_png(rows, scale=scale, margin=margin, fg=tuple(IMAGE["fg"]),
                     bg=tuple(IMAGE["bg"]))
    return png, {**IMAGE, "scale": scale,
                 "width_px": (max(len(r) for r in rows) + 2 * margin) * scale,
                 "height_px": cells_tall * scale,
                 "sha256": hashlib.sha256(png).hexdigest()}


def describe_request(rows: list[str], as_: str) -> tuple[list[dict], list[bytes] | None, dict | None]:
    """The messages, images and image settings for one describe request."""
    if as_ == "rows":
        text = DESCRIBE_PROMPT["rows"].format(rows="\n".join(rows))
        return [{"role": "user", "content": text}], None, None
    png, settings = sprite_image(rows)
    return [{"role": "user", "content": DESCRIBE_PROMPT["image"]}], [png], settings


def judge_messages(description: str, options: list[str]) -> list[dict]:
    listing = "\n".join(f"{i}. {o}" for i, o in enumerate(options + [NONE], 1))
    return [{"role": "user", "content": JUDGE_PROMPT.format(description=description,
                                                            options=listing)}]


def reply_text(resp: dict) -> str:
    """A reply's text without any <think> block, whitespace collapsed."""
    text = _THINK.sub("", (resp.get("message") or {}).get("content") or "")
    return " ".join(text.split())


def parse_pick(answer: str, options: list[str]) -> str | None:
    """The option a judge's answer names: its first number, else an option's
    text if exactly one appears. None when it names nothing."""
    choices = options + [NONE]
    m = re.search(r"\d+", answer)
    if m and 1 <= int(m.group()) <= len(choices):
        return choices[int(m.group()) - 1]
    named = [c for c in choices if c.lower() in answer.lower()]
    return named[0] if len(named) == 1 else None


def cosine(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    return dot / (na * nb) if na and nb else 0.0


# ---------------------------------------------------------------- samples

@dataclass(frozen=True)
class Sample:
    """One sample to score: a model's attempt, a human sprite or a random bitmap."""
    author: str                  # the model, "human" or "random"
    task: str
    variant: str
    key: str                     # catalog key: what is described
    rows: tuple[str, ...]        # as written (height and density for the random baseline)
    source: str                  # attempt folder, human file, or random:<subject>#<i>

    @property
    def subject(self) -> tuple[str, str]:
        return (self.task, self.variant)

    @property
    def id(self) -> str:
        return design_id(self.key)


def model_samples(designs) -> list[Sample]:
    return [Sample(d.model, d.task, d.variant, d.key, d.rows, str(d.path)) for d in designs]


def human_samples(subjects, root: Path = TASKS) -> list[Sample]:
    """The human sprites of each subject that parse and have a set pixel.
    Variants without a human/ folder (all of them, so far) contribute none."""
    out = []
    for task, variant in sorted(subjects):
        for path in tasks.load(task, variant, root).human:
            sprite, problem = parse_sprite(path.read_text())
            if problem or not design_key(sprite.rows):
                print(f"skipping {path}: {problem or 'blank'}", file=sys.stderr)
                continue
            out.append(Sample("human", task, variant, design_key(sprite.rows),
                              tuple(sprite.rows), str(path)))
    return out


def random_samples(samples: list[Sample], per_subject: int, seed: int) -> list[Sample]:
    """Per subject, `per_subject` random bitmaps, each copying the height and
    number of set pixels of a seeded random choice of that subject's samples.
    The same inputs and seed give the same bitmaps."""
    by_subject: dict[tuple[str, str], list[Sample]] = defaultdict(list)
    for s in samples:
        by_subject[s.subject].append(s)
    out = []
    for (task, variant), group in sorted(by_subject.items()):
        group = sorted(group, key=lambda s: (s.author, s.source))
        for i in range(per_subject):
            rng = random.Random(f"{seed}:{task}/{variant}:{i}")
            template = rng.choice(group).rows
            height = len(template)
            width = max(len(r) for r in template)
            ones = sum(r.count("1") for r in template)
            cells = set(rng.sample(range(height * width), ones))
            rows = tuple("".join("1" if y * width + x in cells else "0" for x in range(width))
                         for y in range(height))
            out.append(Sample("random", task, variant, design_key(rows), rows,
                              f"random:{task}/{variant}#{i}"))
    return out


def subject_texts(subjects, root: Path = TASKS) -> dict[tuple[str, str], str]:
    """Each subject's subject.txt, found through tbd.eval.tasks (so old ids
    resolve to the archive)."""
    out = {}
    for task, variant in sorted(subjects):
        path = tasks.load(task, variant, root).dir / "subject.txt"
        if not path.exists():
            raise FileNotFoundError(f"{path} is missing: fidelity compares against it")
        out[(task, variant)] = " ".join(path.read_text().split())
    return out


# ---------------------------------------------------------------- statistics

def mean(values) -> float | None:
    values = list(values)
    return sum(values) / len(values) if values else None


def bootstrap_ci(values: list[float], seed: int, resamples: int = BOOTSTRAP_RESAMPLES,
                 level: float = 0.95) -> list[float] | None:
    """Percentile bootstrap interval of the mean, resampling the values."""
    if not values:
        return None
    rng = random.Random(seed)
    n = len(values)
    means = sorted(sum(rng.choices(values, k=n)) / n for _ in range(resamples))
    lo = means[int((1 - level) / 2 * resamples)]
    hi = means[min(resamples - 1, int((1 + level) / 2 * resamples))]
    return [round(lo, 6), round(hi, 6)]


def _r(x):
    return None if x is None else round(x, 6)


def summarize(samples: list[Sample], records: dict[str, list[dict]],
              texts: dict[tuple[str, str], str], options: list[str], seed: int) -> dict:
    """One describer's scores from its records (design id -> list of records,
    one per repeat). See the module docstring for the weighting."""
    authors: dict[str, list[Sample]] = defaultdict(list)
    for s in samples:
        authors[s.author].append(s)

    def per_sample(s: Sample) -> dict | None:
        recs = records.get(s.id) or []
        if not recs:
            return None
        text = texts[s.subject]
        cos = [r["embed"]["cosine"][text] for r in recs]
        picks = [r["judge"]["pick"] for r in recs]
        return {"cosine": mean(cos), "correct": mean(p == text for p in picks),
                "none": mean(p == NONE for p in picks), "picks": picks, "text": text}

    scored = {s: per_sample(s) for s in samples}

    def block(group: list[Sample], seed_offset: int) -> dict:
        got = [scored[s] for s in group if scored[s] is not None]
        cos = [g["cosine"] for g in got]
        acc = [g["correct"] for g in got]
        return {"samples": len(group), "scored": len(got),
                "cosine": _r(mean(cos)), "cosine_ci95": bootstrap_ci(cos, seed + seed_offset),
                "judge_correct": _r(mean(acc)),
                "judge_correct_ci95": bootstrap_ci(acc, seed + seed_offset),
                "judge_none": _r(mean(g["none"] for g in got))}

    by_author = {}
    for n, (author, group) in enumerate(sorted(authors.items())):
        subjects = defaultdict(list)
        for s in group:
            subjects[s.subject].append(s)
        confusion: dict[str, Counter] = defaultdict(Counter)
        for s in group:
            if scored[s]:
                for p in scored[s]["picks"]:
                    confusion[scored[s]["text"]][p if p is not None else "(unparsed)"] += 1
        spreads = []   # per sample: its design's spread across repeats
        for s in group:
            cos = [r["embed"]["cosine"][texts[s.subject]] for r in records.get(s.id) or []]
            if len(cos) > 1:
                spreads.append(statistics.stdev(cos))
        by_author[author] = {
            **block(group, 1000 * n),
            "repeat_stdev_cosine": _r(mean(spreads)),
            "subjects": {f"{t}/{v}": {"subject": texts[(t, v)], **block(g, 1000 * n + 1 + i)}
                         for i, ((t, v), g) in enumerate(sorted(subjects.items()))},
            "confusion": {k: dict(sorted(v.items())) for k, v in sorted(confusion.items())}}

    designs = []
    pairs: dict[tuple, list[Sample]] = defaultdict(list)
    for s in samples:
        pairs[(s.id, s.subject)].append(s)
    for group in pairs.values():
        s = group[0]
        if not scored[s]:
            continue
        cos = [r["embed"]["cosine"][texts[s.subject]] for r in records[s.id]]
        picks = Counter(r["judge"]["pick"] for r in records[s.id])
        designs.append({
            "id": s.id, "task": s.task, "variant": s.variant, "subject": texts[s.subject],
            "by_author": dict(sorted(Counter(x.author for x in group).items())),
            "repeats": len(cos), "cosine": _r(mean(cos)),
            "cosine_stdev": _r(statistics.stdev(cos)) if len(cos) > 1 else None,
            "picks": dict(sorted(picks.items(), key=lambda kv: str(kv[0]))),
            "descriptions": [r["description"] for r in records[s.id]]})
    described = [d for d in designs if d["repeats"] > 1]
    return {
        "describe_version": DESCRIBE_VERSION, "options": options + [NONE],
        "authors": by_author,
        "repeat_spread": {
            "designs": len(described),
            "mean_stdev_cosine": _r(mean(d["cosine_stdev"] for d in described)),
            "judge_agreement": _r(mean(len(d["picks"]) == 1 for d in described))},
        "designs": designs}


def combine(summaries: dict[str, dict], limit: int = DISAGREEMENT_LIMIT) -> dict:
    """Every describer's per-author scores side by side, the mean across
    describers (the headline, never shown alone), and the designs whose mean
    cosine differs most between describers."""
    authors = sorted({a for s in summaries.values() for a in s["authors"]})
    table = {}
    for a in authors:
        per = {d: {k: s["authors"][a][k] for k in ("cosine", "cosine_ci95", "judge_correct")}
               for d, s in sorted(summaries.items()) if a in s["authors"]}
        table[a] = {"per_describer": per,
                    "mean_cosine": _r(mean(v["cosine"] for v in per.values()
                                           if v["cosine"] is not None)),
                    "mean_judge_correct": _r(mean(v["judge_correct"] for v in per.values()
                                                  if v["judge_correct"] is not None))}
    by_design: dict[tuple, dict] = defaultdict(dict)
    for d, s in summaries.items():
        for row in s["designs"]:
            by_design[(row["id"], row["task"], row["variant"])][d] = row
    disagreements = []
    for (i, t, v), rows in by_design.items():
        if len(rows) < 2:
            continue
        cos = {d: r["cosine"] for d, r in rows.items()}
        majority = {d: max(r["picks"].items(), key=lambda kv: kv[1])[0] for d, r in rows.items()}
        disagreements.append({"id": i, "task": t, "variant": v,
                              "subject": next(iter(rows.values()))["subject"],
                              "cosine_range": _r(max(cos.values()) - min(cos.values())),
                              "cosine": dict(sorted(cos.items())),
                              "majority_pick": dict(sorted(majority.items()))})
    disagreements.sort(key=lambda x: (-x["cosine_range"], x["id"]))
    return {"describe_version": DESCRIBE_VERSION, "describers": sorted(summaries),
            "authors": table, "disagreements": disagreements[:limit]}


# ---------------------------------------------------------------- running

@dataclass
class Plan:
    samples: list[Sample]
    texts: dict[tuple[str, str], str]
    options: list[str]
    designs: dict[str, Sample]     # design id -> a sample with that key (first seen)


def make_plan(exp: Sources, *, random_per_subject: int, seed: int, limit: int | None = None,
              root: Path = TASKS) -> Plan:
    model = model_samples(load_designs(exp))
    subjects = sorted({s.subject for s in model})
    human = human_samples(subjects, root)
    rand = random_samples(model, random_per_subject, seed)
    samples = model + human + rand
    texts = subject_texts(subjects, root)
    options = list(dict.fromkeys(texts[s] for s in subjects))
    # Most-drawn model designs first, then human, then random: --limit keeps
    # the designs that weigh most.
    count = Counter(s.id for s in model)
    designs: dict[str, Sample] = {}
    for s in sorted(model, key=lambda s: (-count[s.id], s.key)) + human + rand:
        designs.setdefault(s.id, s)
    if limit is not None:
        designs = dict(list(designs.items())[:limit])
        samples = [s for s in samples if s.id in designs]
    return Plan(samples, texts, options, designs)


def settings_for(describer: ModelSpec, judge: ModelSpec, args, clients, plan: Plan) -> dict:
    """What would change a result. A describe folder holds one set of these."""
    return {
        "describe_version": DESCRIBE_VERSION,
        "describer": describer.as_dict(), "as": args.as_,
        "describe_prompt": DESCRIBE_PROMPT[args.as_],
        "image": dict(IMAGE, sprite_width=SPRITE_WIDTH, placement="cropped design centred")
        if args.as_ == "image" else None,
        "temperature": args.temperature, "seed": args.seed,
        "seeds": "repeat k (1-based) uses seed + k - 1",
        "max_tokens": args.max_tokens or default_max_tokens(describer),
        "effort": args.effort if "anthropic" in (describer.provider, judge.provider) else None,
        "embed": {"provider": "ollama", "model": args.embed, "input": "text as is"},
        "judge": {**judge.as_dict(), "prompt": JUDGE_PROMPT, "temperature": JUDGE_TEMPERATURE,
                  "seed": args.seed,
                  "max_tokens": args.max_tokens or default_max_tokens(judge)},
        "options": plan.options + [NONE],
        "random": {"per_subject": args.random, "seed": args.seed},
        "sources": source_names(args.experiment),
    }


def load_records(folder: Path) -> dict[str, list[dict]]:
    out: dict[str, list[dict]] = defaultdict(list)
    for p in sorted((folder / "records").glob("*.r*.json")):
        rec = json.loads(p.read_text())
        out[rec["design_id"]].append(rec)
    for recs in out.values():
        recs.sort(key=lambda r: r["repeat"])
    return dict(out)


def describe_one(clients, describer: ModelSpec, judge: ModelSpec, settings: dict, args,
                 sample: Sample, repeat: int, subject_vectors: dict[str, list[float]]) -> dict:
    """The requests for one design and repeat; returns its record."""
    rows = centred(sample.key)
    messages, images, image = describe_request(rows, args.as_)
    seed = args.seed + repeat - 1
    opts = dict(temperature=args.temperature, seed=seed, max_tokens=settings["max_tokens"])
    request = clients.body(describer, messages, images, **opts)
    reply = clients.chat(describer, messages, images, **opts)
    description = reply_text(reply)
    if not description:
        raise ValueError("the describer's reply is empty")
    [vector] = clients.embed(args.embed, [description])
    jmsg = judge_messages(description, settings["options"][:-1])
    jopts = dict(temperature=JUDGE_TEMPERATURE, seed=args.seed,
                 max_tokens=settings["judge"]["max_tokens"])
    jrequest = clients.body(judge, jmsg, None, **jopts)
    jreply = clients.chat(judge, jmsg, None, **jopts)
    answer = reply_text(jreply)
    return {
        "describe_version": DESCRIBE_VERSION, "design_id": sample.id, "key": sample.key,
        "repeat": repeat, "seed": seed, "as": args.as_, "rows": rows, "image": image,
        "describer": {**describer.as_dict(), "host": clients.host(describer)},
        "request": request, "reply": reply, "description": description,
        "embed": {"model": args.embed,
                  "cosine": {t: round(cosine(vector, v), 6) for t, v in subject_vectors.items()}},
        "judge": {**judge.as_dict(), "host": clients.host(judge), "request": jrequest,
                  "reply": jreply, "answer": answer,
                  "pick": parse_pick(answer, settings["options"][:-1])},
        "parallel": args.parallel,
        "time": datetime.now(timezone.utc).isoformat(timespec="seconds")}


def check_settings(folder: Path, settings: dict) -> str | None:
    """Why `folder` can't take results with `settings`, or None."""
    path = folder / "settings.json"
    if not path.exists():
        return None
    old = json.loads(path.read_text())
    keys = set(old) | set(settings)
    if "sources" not in old:
        keys.discard("sources")   # written before the folders were recorded
    diff = sorted(k for k in keys if old.get(k) != settings.get(k))
    if diff:
        return (f"{folder} holds results made with other settings ({', '.join(diff)}); "
                f"use --tag for a separate folder")
    return None


def run_describer(clients, describer: ModelSpec, judge: ModelSpec, args, plan: Plan,
                  out: Path, subject_vectors: dict[str, list[float]] | None, log=print) -> int:
    """Describe and score every design `args.repeats` times, skipping saved
    records. Returns the number of failed requests."""
    folder = out / describer_id(describer, args.as_, args.tag)
    settings = settings_for(describer, judge, args, clients, plan)
    (folder / "records").mkdir(parents=True, exist_ok=True)
    if not (folder / "settings.json").exists():
        (folder / "settings.json").write_text(json.dumps(settings, indent=2) + "\n")
    failed = 0
    todo = [(s, k) for s in plan.designs.values() for k in range(1, args.repeats + 1)
            if not (folder / "records" / f"{s.id}.r{k}.json").exists()]
    log(f"{folder.name}: {len(todo)} of {len(plan.designs) * args.repeats} requests to send"
        + (f", {args.parallel} at a time" if args.parallel > 1 else ""))
    done = 0

    def save(sample: Sample, k: int, rec: dict) -> None:
        path = folder / "records" / f"{sample.id}.r{k}.json"
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(rec, indent=2) + "\n")
        tmp.rename(path)
        log(f"  [{done}/{len(todo)}] {sample.id} r{k}: {rec['description'][:80]!r} "
            f"-> {rec['judge']['pick']}")

    # At most --parallel records (each a describe, an embed and a judge request)
    # are in flight; a new one starts only as one finishes and the run goes on,
    # so a stop sends nothing beyond what is already under way. Records are
    # saved in the order they finish. A record's seeds come from its repeat
    # number, never from that order, so the order changes nothing in it.
    queue = iter(todo)
    sent = 0
    running: dict = {}
    in_a_row, stopped = 0, False
    with ThreadPoolExecutor(max_workers=args.parallel) as pool:
        def top_up() -> None:
            nonlocal sent
            while not stopped and len(running) < args.parallel:
                item = next(queue, None)
                if item is None:
                    return
                sent += 1
                running[pool.submit(describe_one, clients, describer, judge, settings, args,
                                    item[0], item[1], subject_vectors)] = item
        top_up()
        try:
            while running:
                finished, _ = wait(running, return_when=FIRST_COMPLETED)
                for fut in finished:
                    sample, k = running.pop(fut)
                    done += 1
                    try:
                        rec = fut.result()
                    except (RequestFailed, ValueError) as e:
                        failed += 1
                        log(f"  {sample.id} r{k}: failed: {e}")
                        if not stopped:
                            in_a_row += 1
                            if in_a_row >= MAX_CONSECUTIVE_FAILURES:
                                stopped = True
                                log(f"{folder.name}: stopped after {in_a_row} failures in a "
                                    f"row; {len(todo) - sent} requests not sent")
                        continue
                    if not stopped:
                        in_a_row = 0
                    # Records that finish after a stop are kept too: they may be paid for.
                    save(sample, k, rec)
                top_up()
        except BaseException:
            # An unexpected error or Ctrl-C: start nothing new, but let the records
            # under way finish and keep the ones that succeed, since they may be
            # paid for. Leaving the pool would wait for them anyway.
            stopped = True
            if running:
                log(f"{folder.name}: finishing the {len(running)} record(s) under way")
            for fut in list(running):
                sample, k = running.pop(fut)
                try:
                    save(sample, k, fut.result())
                except Exception:
                    pass
            raise
    summary = summarize(plan.samples, load_records(folder), plan.texts, plan.options, args.seed)
    summary["describer"] = describer_id(describer, args.as_, args.tag)
    summary["settings"] = settings
    (folder / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    return failed


def write_combined(out: Path) -> dict:
    summaries = {}
    for p in sorted(out.glob("*/summary.json")):
        summaries[p.parent.name] = json.loads(p.read_text())
    combined = combine(summaries)
    (out / "summary.json").write_text(json.dumps(combined, indent=2) + "\n")
    return combined


def dry_run(clients, describers: list[ModelSpec], judge: ModelSpec, args, plan: Plan,
            out: Path, log=print) -> None:
    """Print the requests a run would send. Sends nothing, writes nothing."""
    authors = Counter(s.author for s in plan.samples)
    log(f"dry run: {len(plan.designs)} distinct designs from {len(plan.samples)} samples "
        f"({', '.join(f'{a} {n}' for a, n in sorted(authors.items()))}); "
        f"subjects: {', '.join(plan.options)}")
    for d in describers:
        folder = out / describer_id(d, args.as_, args.tag)
        settings = settings_for(d, judge, args, clients, plan)
        problem = check_settings(folder, settings)
        todo = [(s, k) for s in plan.designs.values() for k in range(1, args.repeats + 1)
                if not (folder / "records" / f"{s.id}.r{k}.json").exists()]
        log(f"\n{folder}: {len(todo)} describe requests to {d}, {len(todo)} embed requests "
            f"to ollama:{args.embed}, {len(todo)} judge requests to {judge}"
            + (f"\n  REFUSED: {problem}" if problem else ""))
        for s, k in todo:
            log(f"  describe {s.id} r{k} seed={args.seed + k - 1} ({s.author}, "
                f"{s.task}/{s.variant}, {sum(x.id == s.id for x in plan.samples)} samples)")
        if todo:
            s, k = todo[0]
            messages, images, image = describe_request(centred(s.key), args.as_)
            body = clients.body(d, messages, images, temperature=args.temperature,
                                seed=args.seed + k - 1, max_tokens=settings["max_tokens"])
            log(f"\nfirst describe request ({d}, host {clients.host(d)}), design {s.id} r{k}:")
            log("  rows: " + " / ".join(centred(s.key)))
            if image:
                log(f"  image: {image['width_px']}x{image['height_px']} px, scale {image['scale']}")
            log(json.dumps(body, indent=2))
    log(f"\nsubject embed request (ollama {OLLAMA}/api/embed):")
    log(json.dumps(embed_body(args.embed, list(plan.options)), indent=2))
    log(f"\nper description, an embed request like {json.dumps(embed_body(args.embed, ['<description>']))}")
    jmsg = judge_messages("<description>", plan.options)
    log(f"\njudge request ({judge}, host {clients.host(judge)}), for each description:")
    log(json.dumps(clients.body(judge, jmsg, None, temperature=JUDGE_TEMPERATURE, seed=args.seed,
                                max_tokens=args.max_tokens or default_max_tokens(judge)),
                   indent=2))


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        description=__doc__.split("\n")[0],
        epilog="Chosen for the character study (docs/design/character-study.md): describers "
               "anthropic:claude-haiku-5-5 and ollama:mistral-small3.2, judge ollama:phi4, "
               "embedding model nomic-embed-text. None is from a scored model's family.")
    add_sources_argument(p)
    p.add_argument("--describer", action="append", required=True, metavar="PROVIDER:MODEL",
                   help=f"a describer, e.g. anthropic:claude-haiku-5-5; repeat for several. "
                        f"Providers: {', '.join(PROVIDERS)}")
    p.add_argument("--judge", required=True, metavar="PROVIDER:MODEL",
                   help="the one judge model shared by every describer")
    p.add_argument("--embed", default="nomic-embed-text",
                   help="Ollama embedding model for /api/embed (default: nomic-embed-text)")
    p.add_argument("--repeats", type=int, default=3,
                   help="descriptions per distinct design (default 3)")
    p.add_argument("--as", dest="as_", choices=("image", "rows"), default="image",
                   help="send the sprite as a PNG (default) or as 0/1 text rows")
    p.add_argument("--random", type=int, default=RANDOM_PER_SUBJECT,
                   help=f"random-bitmap baseline sprites per subject (default {RANDOM_PER_SUBJECT})")
    p.add_argument("--limit", type=int, default=None,
                   help="describe only the first N distinct designs (most-drawn first), "
                        "for a small first run")
    p.add_argument("--temperature", type=float, default=0.7,
                   help="describer temperature (the judge uses 0)")
    p.add_argument("--seed", type=int, default=42,
                   help="base seed: describer requests, the judge, random bitmaps, bootstrap")
    p.add_argument("--max-tokens", type=int, default=None,
                   help=f"output cap including thinking (default {ANTHROPIC_MAX_TOKENS} for "
                        f"anthropic, {MAX_OUTPUT_TOKENS} otherwise)")
    p.add_argument("--effort", choices=("low", "medium", "high", "xhigh", "max"), default="low",
                   help="anthropic only: thinking depth")
    p.add_argument("--endpoint", default=None,
                   help="runpod only: the serverless endpoint id (default: TBD_RUNPOD_ENDPOINT)")
    p.add_argument("--base-url", default=None, help="openai-compat only: the API root")
    p.add_argument("--api-key-env", default=None,
                   help="openai-compat only: the environment variable holding the API key")
    p.add_argument("--num-thread", type=int, default=None,
                   help="ollama only: CPU threads per request (default: TBD_NUM_THREAD, else "
                        "Ollama's choice). On a RunPod pod, set it to the pod's CPU quota: "
                        "Ollama sizes its threads from the host's CPUs and runs slowly "
                        "(docs/running.md). It changes speed, not results, so it is not a "
                        "setting; each record's request shows it")
    p.add_argument("--timeout", type=float, default=REQUEST_TIMEOUT_S,
                   help="wall-clock seconds per request")
    p.add_argument("--parallel", type=int, default=1,
                   help="requests in flight at once (default 1). For an Ollama model, set "
                        "OLLAMA_NUM_PARALLEL on the server to at least this. It changes speed, "
                        "not settings; each record notes it")
    p.add_argument("--tag", default=None,
                   help="suffix for the describer folders, to keep runs with other settings apart")
    p.add_argument("--out", type=Path, default=None,
                   help="output folder (default: <experiment>/describe; required with "
                        "several folders). A rerun resumes in it")
    p.add_argument("--dry-run", action="store_true",
                   help="print the requests that would be sent; send and write nothing")
    return p


def main(argv: list[str] | None = None, clients=None, log=print) -> int:
    p = build_parser()
    args = p.parse_args(argv)
    try:
        describers = [ModelSpec.parse(d) for d in args.describer]
        judge = ModelSpec.parse(args.judge)
    except ValueError as e:
        p.error(str(e))
    if len(set(describers)) != len(describers):
        p.error("a describer is given twice")
    if args.repeats < 1:
        p.error("--repeats must be at least 1")
    if args.parallel < 1:
        p.error("--parallel must be at least 1")
    if args.tag and not re.fullmatch(r"[A-Za-z0-9._-]+", args.tag):
        p.error("--tag may hold only letters, digits, '.', '_' and '-'")
    out, job_dirs = check_sources(p, args.experiment, args.out, "describe")
    providers = {d.provider for d in describers} | {judge.provider}
    if "runpod" in providers and clients is None:
        from tbd.eval.runpod_client import ENDPOINT_ENV, setting
        args.endpoint = args.endpoint or setting(ENDPOINT_ENV)
        if not args.endpoint:
            p.error(f"runpod needs --endpoint, or {ENDPOINT_ENV} in the environment")
    if "openai-compat" in providers and not args.base_url:
        p.error("openai-compat needs --base-url")
    for j in job_dirs:
        if j.resolve() == out.resolve() or j.resolve() in out.resolve().parents:
            p.error(f"{out} would be inside the job folder {j}; give the experiment folder")
    clients = clients or Clients(endpoint=args.endpoint, base_url=args.base_url,
                                 api_key_env=args.api_key_env, effort=args.effort,
                                 timeout_s=args.timeout,
                                 num_thread=args.num_thread or env_num_thread())
    try:
        plan = make_plan(args.experiment, random_per_subject=args.random, seed=args.seed,
                         limit=args.limit)
    except FileNotFoundError as e:
        p.error(str(e))
    if not plan.designs:
        p.error(f"no passing designs under {', '.join(map(str, args.experiment))} "
                "(run tbd.eval.catalog to check)")
    if args.dry_run:
        dry_run(clients, describers, judge, args, plan, out, log)
        return 0
    for d in describers:
        problem = check_settings(out / describer_id(d, args.as_, args.tag),
                                 settings_for(d, judge, args, clients, plan))
        if problem:
            p.error(problem)
    # Before any request: a judge that isn't pulled would otherwise fail after
    # every describe request, and an Anthropic describer pays for each of those.
    problem = clients.check(describers + [judge], args.embed)
    if problem:
        log(problem)
        return 1
    try:
        vectors = clients.embed(args.embed, list(plan.options))
    except RequestFailed as e:
        log(f"embedding the subjects failed: {e}")
        return 1
    subject_vectors = dict(zip(plan.options, vectors))
    failed = sum(run_describer(clients, d, judge, args, plan, out, subject_vectors, log)
                 for d in describers)
    combined = write_combined(out)
    for author, row in combined["authors"].items():
        per = ", ".join(f"{d} {v['cosine']} (judge {v['judge_correct']})"
                        for d, v in row["per_describer"].items())
        log(f"{author}: mean cosine {row['mean_cosine']}; {per}")
    log(f"wrote {out}/summary.json" + (f"; {failed} request(s) failed, rerun to retry"
                                       if failed else ""))
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
