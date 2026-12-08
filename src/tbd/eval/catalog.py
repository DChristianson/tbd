"""Design catalog: the distinct sprites an experiment's models drew
(docs/design/character-study.md, "The catalog").

    python -m tbd.eval.catalog experiments/<exp> [--out DIR]
    python -m tbd.eval.catalog experiments/<exp1> experiments/<exp2> ... --out DIR

Reads every passing attempt's design.json and writes DIR (default
experiments/<exp>/catalog/): catalog.json for the scoring steps and index.html,
a self-contained contact sheet per subject. The catalog is derived. It is
rebuilt from scratch on every run, and nothing under the attempts is written.

Several folders are read as one set of designs, for a model whose samples were
drawn over several experiments (a first run, then top-ups). Name each one: a
glob would also pick up dry runs and runs with other settings, whose designs
would be counted under the same model. --out is then required, and a job
folder reached through two of the folders given is refused.

The experiment folder may hold jobs/ directly, run-code folders that each hold
jobs/ (experiments/<exp>/<run-code>/jobs/..., as a pod run syncs them), or
both. A run-code folder or a single job folder can also be given. The lookup
is tbd.eval.report.job_dirs, shared with the grid report.

Which attempts count
    Only jobs of design tasks (config.json "grader": "grade_reply"). One
    design per sample: the first attempt whose grade passed (a design reply
    passes when it is well-formed). Samples with no passing attempt are
    counted in catalog.json's "skipped" but never catalogued.

Same design
    Two designs are the same only when their pixels match exactly after
    cropping to the bounding box of the set pixels: blank rows above and below
    and blank columns on either side are dropped, because the prompt fixes
    neither position. A blank column on the right has to be dropped too, or a
    sprite moved one pixel right would differ from the original. Mirror images
    and one-pixel differences are different designs. Each attempt keeps its
    bitmap exactly as written (Design.rows).

Public API, for the scoring steps (fidelity, authorship):

    design_key(rows) -> str
        The grouping key: the cropped rows joined with "/", e.g.
        "0110/1111/1001". Equal keys mean the same design.
    design_id(key) -> str
        A short stable id for a key (12 hex digits of its SHA-1), safe for
        file names such as describe/<describer>/<id>.json.
    normalize(rows) -> list[str]
        The cropped rows themselves.
    load_designs(path) -> list[Design]
        Every catalogued attempt under an experiment, run-code or job folder,
        or under each of a list of them.
        A Design has model, task, variant, subject (= (task, variant)), run
        (run-code folder or None), job, sample, attempt, path (the attempt
        folder), rows (as written), name, note (both model-written and
        untrusted), key and id.
    load_game_characters(paths) -> list[Design]
        The player character each full-game sample declares (tasks/design3/),
        under demo run or experiment folders, as Designs; see its docstring.
    group_designs(designs) -> dict[str, list[Design]]
        Designs by key, most-drawn first. Fidelity describes each key once
        and weights by len(group); authorship uses Design.key as the group of
        a grouped k-fold split.
    diversity(keys) -> dict
        {"samples", "distinct", "entropy_bits"} for one model's keys.
    build_catalog(designs) -> dict
        The content of catalog.json (CATALOG_VERSION; schema below).

catalog.json
    {"catalog_version": 1, "source": <path given, or the common parent of several>,
     "sources": [<each path given, relative to the checkout when inside it>],
     "normalisation": <one-line rule>, "near_pixels": NEAR_PIXELS,
     "skipped": {"failed": n, "no_design": n},
     "subjects": [{"task", "variant", "samples", "distinct",
                   "shared": <designs drawn by more than one model>,
                   "models": {model: {"samples", "distinct", "entropy_bits"}},
                   "designs": [{"id", "key", "rows" (cropped), "width", "height",
                                "count", "by_model": {model: n},
                                "names": {model: [name, ...]},
                                "near": [id, ...], "group": <int>,
                                "attempts": [{"model", "run", "job", "sample",
                                              "attempt", "path", "rows", "name",
                                              "note"}]}]}]}
    Paths are relative to the source folder. Designs are ordered by count,
    most-drawn first. "near" and "group" are for browsing only: they list
    designs at most NEAR_PIXELS pixels apart (allowing a one-pixel shift) and
    the near-neighbour cluster a design is shown in. No metric uses them.

Diversity per model and subject: distinct designs per sample, and the Shannon
entropy (bits) of the model's design distribution, which tells one design
drawn 40 times plus ten one-offs from five designs drawn ten times each.

Standard library only; PNGs come from tbd.eval.designs.sprite_png and are
inlined into index.html as data URIs. NAME and NOTE are model-written text
and are always HTML-escaped.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import html
import json
import math
import os
import shutil
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

from tbd.eval import games
from tbd.eval.designs import Sprite, grade_sprite, sprite_png
from tbd.eval.report import job_dirs, load_job
from tbd.paths import ROOT

CATALOG_VERSION = 1
NEAR_PIXELS = 3   # contact-sheet neighbours: at most this many pixels apart
NORMALISATION = ("exact pixel match after cropping to the bounding box of set pixels "
                 "(blank rows above/below and blank columns left/right dropped); "
                 "mirror images and one-pixel differences are different designs")


# ---------------------------------------------------------------- keys

def normalize(rows: list[str] | tuple[str, ...]) -> list[str]:
    """The rows cropped to the bounding box of their set pixels. A blank
    sprite (no "1") crops to []."""
    rows = [r for r in rows]
    set_rows = [i for i, r in enumerate(rows) if "1" in r]
    if not set_rows:
        return []
    rows = rows[set_rows[0]:set_rows[-1] + 1]
    left = min(r.index("1") for r in rows if "1" in r)
    right = max(r.rindex("1") for r in rows if "1" in r)
    return [r.ljust(right + 1, "0")[left:right + 1] for r in rows]


def design_key(rows: list[str] | tuple[str, ...]) -> str:
    """The grouping key: the cropped rows joined with "/"."""
    return "/".join(normalize(rows))


def design_id(key: str) -> str:
    """A short, stable, file-name-safe id for a design key."""
    return hashlib.sha1(key.encode()).hexdigest()[:12]


# ---------------------------------------------------------------- loading

@dataclass(frozen=True)
class Design:
    """One catalogued attempt: a passing sample's design."""
    model: str
    task: str
    variant: str
    run: str | None      # run-code folder, or None for <exp>/jobs/
    job: str
    sample: int
    attempt: int
    path: Path           # the attempt folder
    rows: tuple[str, ...]  # exactly as written
    name: str | None     # model-written, untrusted
    note: str | None     # model-written, untrusted
    key: str
    # Samples that must share a cross-validation fold, when that is more than
    # the copies of one design: the game characters written from one game idea.
    group: str | None = None

    @property
    def subject(self) -> tuple[str, str]:
        return (self.task, self.variant)

    @property
    def fold_group(self) -> str:
        """What a grouped split keeps together: group if set, else key."""
        return self.group or self.key

    @property
    def id(self) -> str:
        return design_id(self.key)


Sources = Path | str | Iterable[Path | str]


def as_paths(source: Sources) -> list[Path]:
    """One path, or a list of them, as a list of Paths."""
    if isinstance(source, (str, os.PathLike)):
        return [Path(source)]
    return [Path(s) for s in source]


def _job_dirs(source: Sources):
    """report.job_dirs over each path. Raises ValueError when one job folder
    is reached through two of the paths, since its designs would count twice."""
    seen: dict[Path, Path] = {}
    out = []
    for path in as_paths(source):
        for j in job_dirs(path):
            r = j.path.resolve()
            if r in seen:
                raise ValueError(f"the job folder {j.path} is under both {seen[r]} and {path}")
            seen[r] = path
            out.append(j)
    return out


def find_job_dirs(source: Sources) -> list[Path]:
    """Job folders under an experiment folder (its jobs/ and each run-code
    folder's jobs/), under a run-code folder, or the path itself if it is a job;
    given a list of paths, those under each in turn."""
    return [j.path for j in _job_dirs(source)]


def source_names(source: Sources) -> list[str]:
    """Each path, as recorded in an output: relative to the checkout when it
    is inside it, else absolute. The same folders give the same names from
    any working directory."""
    out = []
    for p in as_paths(source):
        p = p.resolve()
        out.append(str(p.relative_to(ROOT)) if p.is_relative_to(ROOT) else str(p))
    return out


def source_root(source: Sources) -> Path:
    """The folder that output paths are relative to: the one path given, or
    the deepest folder that holds all of several."""
    paths = as_paths(source)
    if len(paths) == 1:
        return paths[0]
    return Path(os.path.commonpath([p.resolve() for p in paths]))


def _read_design(folder: Path) -> dict | None:
    try:
        d = json.loads((folder / "design.json").read_text())
    except (OSError, ValueError):
        return None
    if not isinstance(d, dict) or not isinstance(d.get("rows"), list):
        return None
    return d


def load_job_designs(job_dir: Path, run: str | None = None,
                     skipped: Counter | None = None) -> list[Design]:
    """The designs of one job folder: per sample, the first passing attempt.
    Design.run is the job's recorded run_code, else `run` (its folder)."""
    skipped = skipped if skipped is not None else Counter()
    job = load_job(job_dir)
    cfg = job["config"]
    if cfg.get("grader") != "grade_reply":
        return []   # not a design task: nothing to catalogue
    by_sample: dict[int, list[dict]] = {}
    for a in job["attempts"]:
        by_sample.setdefault(a.get("sample", 0), []).append(a)
    out = []
    for sample, attempts in sorted(by_sample.items()):
        attempts.sort(key=lambda a: a.get("attempt_no", 1))
        passing = [a for a in attempts if (a.get("grade") or {}).get("ok")]
        if not passing:
            skipped["failed"] += 1
            continue
        a = passing[0]
        folder = job_dir / f"sample-{sample:02d}" / f"attempt-{a.get('attempt_no', 1)}"
        d = _read_design(folder)
        if d is None or not design_key(d["rows"]):
            skipped["no_design"] += 1
            continue
        model = cfg.get("model") or a.get("requested_model") or job_dir.name
        out.append(Design(
            model=str(model), task=str(cfg.get("task") or "?"),
            variant=str(cfg.get("variant") or "canonical"),
            run=cfg.get("run_code") or run, job=job_dir.name,
            sample=sample, attempt=a.get("attempt_no", 1), path=folder,
            rows=tuple(str(r) for r in d["rows"]), name=d.get("name"), note=d.get("note"),
            key=design_key(d["rows"])))
    return out


def load_designs(path: Sources, skipped: Counter | None = None) -> list[Design]:
    """Every catalogued design under an experiment, run-code or job folder, or
    under each of a list of them (see find_job_dirs).
    Pass a Counter as `skipped` to learn how many samples were left out
    ("failed": no passing attempt; "no_design": design.json missing or blank)."""
    return [d for j in _job_dirs(path) for d in load_job_designs(j.path, j.run, skipped)]


# The tasks whose jobs ask for a whole game (tbd.eval.games).
GAME_TASKS = ("design3",)


def _game_job_dirs(source: Path) -> list[Path]:
    """Full-game job folders below source (a demo run or experiment folder):
    any folder holding a config.json and sample-NN/ folders whose task is a
    full-game task, or with a game.json in some attempt. Other tasks' jobs,
    design jobs among them, are passed over, so that a folder holding both
    kinds can be read for its designs and its characters. A game job whose
    requests all failed has no game.json, but its config names the task, so
    it is still read and its samples are counted as giving no character.
    A demo run has each job
    twice, under live/ and in the agent's archive under agents/; the two
    share a run code and a name, and the archive's copy is taken."""
    found: dict[tuple, Path] = {}
    for cfg in sorted(Path(source).rglob("config.json")):
        job = cfg.parent
        if not any(job.glob("sample-*")):
            continue
        try:
            config = json.loads(cfg.read_text())
        except (OSError, ValueError):
            continue
        if config.get("task") not in GAME_TASKS and not any(job.glob("sample-*/attempt-*/game.json")):
            continue
        run = config.get("run_code")
        key = (run or str(job.parent), job.name)
        if key not in found or ("agents" in job.parts and "agents" not in found[key].parts):
            found[key] = job
    return sorted(found.values())


def _idea_group(cfg: dict, run: str) -> str:
    """The fold group of a game job's characters: its prompt, else its run
    and variant."""
    prompt = cfg.get("prompt")
    return "idea:" + (design_id(str(prompt)) if prompt else f"{run}/{cfg.get('variant')}")


def load_game_characters(sources: Iterable[Path],
                         skipped: Counter | None = None) -> list[Design]:
    """The player character of every full-game sample under the sources, as
    Designs (the model as the job's config names it). A sample's character is
    the one the demo shows: from the latest attempt that gave one
    (games.latest_fields), whether or not the game passed. Pass a Counter as
    `skipped` to learn how many samples gave none ("no_character") or one the
    design grade refuses ("refused": not 8 wide, 8 to 16 rows, with a pixel
    set). Design.attempt is 0, because the fields can come from different
    attempts; Design.path is the folder of the character's attempt.
    Design.group names the game idea (the prompt), which a grouped split
    keeps in one fold. It is the prompt alone, not the run and the prompt,
    because the demo draws its ideas at random and one idea can come up in
    several runs. A job whose config has no prompt falls back to its run and
    variant."""
    skipped = skipped if skipped is not None else Counter()
    out = []
    for source in sources:
        for job in _game_job_dirs(source):
            try:
                cfg = json.loads((job / "config.json").read_text())
            except (OSError, ValueError):
                continue
            for sample_dir in sorted(job.glob("sample-*")):
                attempts = sorted((d for d in sample_dir.glob("attempt-*") if d.is_dir()),
                                  key=lambda d: int(d.name.split("-")[1]))
                fields = games.latest_fields(attempts)
                rows = fields["character"]
                if not rows:
                    if attempts:
                        skipped["no_character"] += 1
                    continue
                if not grade_sprite(Sprite(None, None, list(rows)), None, width=8,
                                    min_rows=8, max_rows=16).ok:
                    skipped["refused"] += 1
                    continue
                png = fields["character_png"]
                run = cfg.get("run_code") or Path(source).name
                out.append(Design(
                    model=str(cfg.get("model") or job.name), task=str(cfg.get("task") or "?"),
                    variant=str(cfg.get("variant") or "?"),
                    run=run, job=job.name,
                    sample=int(sample_dir.name.split("-")[1]), attempt=0,
                    path=png.parent if png else sample_dir, rows=tuple(rows),
                    name=fields["name"], note=None, key=design_key(rows),
                    group=_idea_group(cfg, run)))
    return out


# ---------------------------------------------------------------- metrics

def group_designs(designs: list[Design]) -> dict[str, list[Design]]:
    """Designs by key, most-drawn first (ties by key, so the order is stable)."""
    groups: dict[str, list[Design]] = {}
    for d in designs:
        groups.setdefault(d.key, []).append(d)
    return dict(sorted(groups.items(), key=lambda kv: (-len(kv[1]), kv[0])))


def entropy_bits(counts) -> float:
    """Shannon entropy, in bits, of a distribution given by its counts."""
    counts = [c for c in counts if c]
    n = sum(counts)
    return -sum(c / n * math.log2(c / n) for c in counts) + 0.0 if n else 0.0


def diversity(keys: list[str]) -> dict:
    """Distinct designs and entropy for one model's designs of one subject."""
    c = Counter(keys)
    return {"samples": len(keys), "distinct": len(c),
            "entropy_bits": round(entropy_bits(c.values()), 4)}


def _masks(rows: list[str]) -> list[int]:
    return [int(r, 2) for r in rows]


def pixel_distance(a: list[str], b: list[str], limit: int = NEAR_PIXELS) -> int:
    """Pixels that differ between two cropped designs, at the best alignment
    with each placed top-left and b shifted by at most one pixel each way.
    Returns limit + 1 as soon as every alignment is known to exceed limit."""
    w = max(len(a[0]), len(b[0])) + 2
    h = max(len(a), len(b)) + 2
    am = [0] + [m << (w - len(a[0]) - 1) for m in _masks(a)]
    am += [0] * (h - len(am))
    best = limit + 1
    bm0 = _masks(b)
    for dy in (0, 1, 2):
        for dx in (0, 1, 2):
            bm = [0] * dy + [m << (w - len(b[0]) - dx) for m in bm0]
            bm += [0] * (h - len(bm))
            diff = 0
            for x, y in zip(am, bm):
                diff += bin(x ^ y).count("1")
                if diff >= best:
                    break
            best = min(best, diff)
    return best


def near_groups(designs: dict[str, list[str]], limit: int = NEAR_PIXELS
                ) -> tuple[dict[str, list[str]], dict[str, int]]:
    """For browsing only: each id's neighbours (ids at most `limit` pixels
    apart) and a cluster number per id (single linkage over those pairs)."""
    ids = list(designs)
    near = {i: [] for i in ids}
    parent = {i: i for i in ids}

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    total = {i: sum(r.count("1") for r in designs[i]) for i in ids}
    for x in range(len(ids)):
        for y in range(x + 1, len(ids)):
            a, b = ids[x], ids[y]
            if abs(total[a] - total[b]) > limit:
                continue   # can't be within limit pixels
            if pixel_distance(designs[a], designs[b], limit) <= limit:
                near[a].append(b)
                near[b].append(a)
                parent[find(a)] = find(b)
    order: dict[str, int] = {}
    group = {}
    for i in ids:   # numbered in the order of each cluster's first member
        group[i] = order.setdefault(find(i), len(order))
    return near, group


# ---------------------------------------------------------------- catalog

def build_catalog(designs: list[Design], source: Sources | None = None,
                  skipped: Counter | dict | None = None) -> dict:
    """catalog.json's content (see the module docstring for the schema).
    `source` is the path or paths the designs were loaded from."""
    sources = as_paths(source) if source is not None else []
    source = source_root(sources) if sources else None
    by_subject: dict[tuple[str, str], list[Design]] = {}
    for d in designs:
        by_subject.setdefault(d.subject, []).append(d)
    subjects = []
    for (task, variant), ds in sorted(by_subject.items()):
        groups = group_designs(ds)
        crops = {design_id(k): normalize(g[0].rows) for k, g in groups.items()}
        near, group = near_groups(crops)
        models = sorted({d.model for d in ds})
        entries = []
        for key, g in groups.items():
            i = design_id(key)
            names: dict[str, list[str]] = {}
            for d in g:
                if d.name:
                    names.setdefault(d.model, [])
                    if d.name not in names[d.model]:
                        names[d.model].append(d.name)
            entries.append({
                "id": i, "key": key, "rows": crops[i],
                "width": len(crops[i][0]), "height": len(crops[i]),
                "count": len(g),
                "by_model": dict(sorted(Counter(d.model for d in g).items())),
                "names": dict(sorted(names.items())),
                "near": near[i], "group": group[i],
                "attempts": [_attempt_record(d, source) for d in g]})
        subjects.append({
            "task": task, "variant": variant, "samples": len(ds), "distinct": len(groups),
            "shared": sum(len({d.model for d in g}) > 1 for g in groups.values()),
            "models": {m: diversity([d.key for d in ds if d.model == m]) for m in models},
            "designs": entries})
    return {"catalog_version": CATALOG_VERSION,
            "source": str(source) if source is not None else None,
            "sources": source_names(sources),
            "normalisation": NORMALISATION, "near_pixels": NEAR_PIXELS,
            "skipped": {"failed": (skipped or {}).get("failed", 0),
                        "no_design": (skipped or {}).get("no_design", 0)},
            "subjects": subjects}


def _attempt_record(d: Design, source: Path | None) -> dict:
    path = d.path
    if source is not None:
        for base, p in ((source, d.path), (source.resolve(), d.path.resolve())):
            try:
                path = p.relative_to(base)
                break
            except ValueError:
                pass
    return {"model": d.model, "run": d.run, "job": d.job, "sample": d.sample,
            "attempt": d.attempt, "path": str(path), "rows": list(d.rows),
            "name": d.name, "note": d.note}


# ---------------------------------------------------------------- HTML

STYLE = """
:root{--fg:#1d1d1f;--muted:#5f6368;--bg:#fff;--panel:#f5f5f7;--line:#c8c8cc;--link:#0b57d0}
@media (prefers-color-scheme:dark){:root{--fg:#e8e8ea;--muted:#a0a0a8;--bg:#16161a;
  --panel:#222228;--line:#3a3a42;--link:#8ab4f8}}
body{font:14px/1.45 system-ui,sans-serif;color:var(--fg);background:var(--bg);
  margin:0;padding:1.5rem 16px;max-width:110rem}
a{color:var(--link)}
.wrap{overflow-x:auto}
table{border-collapse:collapse;margin:.5rem 0}
th,td{border:1px solid var(--line);padding:.25rem .5rem;text-align:left}
th{background:var(--panel)}
.muted{color:var(--muted);font-size:.9em}
.sheet{display:flex;flex-wrap:wrap;gap:.75rem;align-items:flex-start}
.group{display:flex;flex-wrap:wrap;gap:.5rem;border:1px dashed var(--line);
  border-radius:8px;padding:.4rem}
.card{background:var(--panel);border-radius:6px;padding:.5rem;width:11rem;font-size:.85em}
.card img{image-rendering:pixelated;display:block;margin:0 auto .3rem}
.card ul{margin:.2rem 0;padding-left:1.1rem}
code{font:12px ui-monospace,Menlo,Consolas,monospace}
"""


def _e(text) -> str:
    return html.escape(str(text), quote=True)


def _png_uri(rows: list[str]) -> str:
    return "data:image/png;base64," + base64.b64encode(sprite_png(rows, scale=6)).decode()


def _card(entry: dict) -> str:
    models = ", ".join(f"{_e(m)} ×{n}" for m, n in entry["by_model"].items())
    names = "".join(f"<li>{_e(n)} <span class=muted>({_e(m)})</span></li>"
                    for m, ns in entry["names"].items() for n in ns)
    notes = "".join(f"<li>{_e(a['note'])} <span class=muted>({_e(a['model'])})</span></li>"
                    for a in entry["attempts"] if a.get("note"))
    return (f'<div class=card id="d-{_e(entry["id"])}">'
            f'<img src="{_png_uri(entry["rows"])}" alt="design {_e(entry["id"])}">'
            f'<div><b>{entry["count"]}×</b> <code>{_e(entry["id"])}</code></div>'
            f'<div>{models}</div>'
            + (f"<ul>{names}</ul>" if names else "")
            + (f"<details><summary>notes</summary><ul>{notes}</ul></details>" if notes else "")
            + "</div>")


def render_html(catalog: dict) -> str:
    where = ", ".join(catalog.get("sources") or []) or catalog.get("source") or ""
    out = ["<!doctype html><html><head><meta charset=utf-8>",
           '<meta name=viewport content="width=device-width,initial-scale=1">',
           f"<title>Design catalog: {_e(where)}</title>",
           f"<style>{STYLE}</style></head><body>",
           f"<h1>Design catalog</h1><p class=muted>{_e(where)}. "
           f"Same design = {_e(catalog['normalisation'])}. Dashed boxes group near neighbours "
           f"(at most {catalog['near_pixels']} pixels apart) for browsing only; they are "
           f"never merged and no metric uses them. Skipped samples: "
           f"{catalog['skipped']['failed']} without a passing attempt, "
           f"{catalog['skipped']['no_design']} without a readable design.</p>"]
    if not catalog["subjects"]:
        out.append("<p>No designs found.</p>")
    for s in catalog["subjects"]:
        out.append(f"<h2>{_e(s['task'])} / {_e(s['variant'])}</h2>")
        out.append(f"<p>{s['distinct']} distinct designs in {s['samples']} samples; "
                   f"{s['shared']} drawn by more than one model.</p>")
        out.append("<div class=wrap><table><tr><th>model</th><th>distinct / samples</th>"
                   "<th>entropy (bits)</th></tr>")
        for m, d in s["models"].items():
            out.append(f"<tr><td>{_e(m)}</td><td>{d['distinct']} of {d['samples']}</td>"
                       f"<td>{d['entropy_bits']:.2f}</td></tr>")
        out.append("</table></div><div class=sheet>")
        clusters: dict[int, list[dict]] = {}
        for entry in s["designs"]:
            clusters.setdefault(entry["group"], []).append(entry)
        for members in clusters.values():
            cards = "".join(_card(e) for e in members)
            out.append(f"<div class=group>{cards}</div>" if len(members) > 1 else cards)
        out.append("</div>")
    out.append("</body></html>\n")
    return "\n".join(out)


# ---------------------------------------------------------------- CLI

def add_sources_argument(p: argparse.ArgumentParser) -> None:
    """The positional folders shared by catalog, authorship and describe."""
    p.add_argument("experiment", type=Path, nargs="+", metavar="FOLDER",
                   help="experiment folder (experiments/<exp>), run-code folder or job folder; "
                        "name several to read their designs together")


def check_sources(p: argparse.ArgumentParser, folders: list[Path], out: Path | None,
                  default_name: str) -> tuple[Path, list[Path]]:
    """The output folder and every job folder, after checking the folders
    given; a problem exits through p.error. Without --out the output goes in
    the one folder given, as <folder>/<default_name>."""
    for f in folders:
        if not f.is_dir():
            p.error(f"{f} is not a folder")
    if out is None:
        if len(folders) > 1:
            p.error("--out is required when more than one folder is given")
        out = folders[0] / default_name
    try:
        return out, find_job_dirs(folders)
    except ValueError as e:
        p.error(str(e))


def _safe_out(out: Path, job_dirs: list[Path]) -> str | None:
    """Why `out` can't be (re)written, or None. It must not contain or sit
    inside a job folder, and an existing folder must be an earlier catalog."""
    o = out.resolve()
    for j in job_dirs:
        j = j.resolve()
        if o == j or o in j.parents or j in o.parents:
            return f"{out} overlaps the job folder {j}"
    if out.exists() and (not out.is_dir() or (any(out.iterdir())
                                               and not (out / "catalog.json").exists())):
        return f"{out} exists and is not an earlier catalog"
    return None


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    add_sources_argument(p)
    p.add_argument("--out", type=Path, default=None,
                   help="output folder (default: <experiment>/catalog; required with "
                        "several folders)")
    args = p.parse_args(argv)
    out, job_dirs = check_sources(p, args.experiment, args.out, "catalog")
    problem = _safe_out(out, job_dirs)
    if problem:
        p.error(problem)
    skipped: Counter = Counter()
    designs = load_designs(args.experiment, skipped)
    catalog = build_catalog(designs, args.experiment, skipped)
    if out.exists():
        shutil.rmtree(out)   # derived: rebuilt from scratch
    out.mkdir(parents=True)
    (out / "catalog.json").write_text(json.dumps(catalog, indent=2) + "\n")
    (out / "index.html").write_text(render_html(catalog))
    for s in catalog["subjects"]:
        per_model = ", ".join(f"{m} {d['distinct']}/{d['samples']}"
                              for m, d in s["models"].items())
        print(f"{s['task']}/{s['variant']}: {s['distinct']} distinct of {s['samples']} "
              f"({per_model})")
    print(f"wrote {out}/catalog.json and index.html "
          f"({len(designs)} designs; skipped {skipped['failed']} failed, "
          f"{skipped['no_design']} without a design)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
