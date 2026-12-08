"""A trained authorship classifier, and how well it carries over to sprites
drawn for another task (beads tbd-ugo.12).

    python -m tbd.eval.authormodel check --train experiments/design1-all \\
        --test experiments/demo-* [--out DIR] [--normalized] [--min-per-author N]

The authorship score (tbd.eval.authorship) cross-validates within one set of
sprites. The demo wants something else: a classifier trained once, on the
design tasks' sprites, that guesses which model drew the character of a game
it has never seen. `check` measures that. It trains on every sprite under
--train (no folds), predicts the author of every game character under --test,
and scores the predictions against the models that really drew them.

Test sprites
    A full-game reply (tasks/design3/) declares the player's character
    (tbd.eval.games). For each sample, the character shown is the one the demo
    shows: the latest attempt that gave one (games.latest_fields). The game
    need not have passed. A character that the design grade would refuse (8
    wide, 8 to 16 rows, not blank) is left out and counted. --test takes demo
    run folders or experiment folders: any folder below them holding a job's
    config.json and sample-NN/ folders is a job. A demo run has each job
    twice, under live/ and in the agent's archive under agents/; it is read
    once, from the archive when there is one.

Authors
    Training and test name models differently (claude-haiku-5-5 in design1,
    anthropic/claude-haiku-5.5 through OpenRouter), so both are compared by
    canonical_name: the part after the last "/", lower case, with "." as "-".
    An author with fewer than --min-per-author test sprites (default 10) is
    left out of the test. The classifier is trained only on the authors that
    remain, so it never guesses a model that isn't in the test.

Scores
    Accuracy, with a 95% Wilson interval and the one-sided binomial p-value
    against chance (1 / authors). Majority is the accuracy of always guessing
    the test's most common author, which the classifier can't know. The
    training sprites are balanced across authors; the test sprites need not be.

check.json (in --out, when given; also printed as a summary)
    {"authormodel_version": 1, "train_sources": [...], "test_sources": [...],
     "min_per_author": n,
     "train": {"samples": n, "by_author": {author: n}},
     "test_skipped": {"no_character": n, "refused": n},
     "excluded": {author: test sprites},
     "runs": [{"features": "as_written" | "normalized", "authors": [...],
               "samples": n, "accuracy": x, "interval95": [lo, hi], "chance": x,
               "p_value": x, "majority": {"author", "accuracy"},
               "confusion": {"labels", "matrix"},       # row = true, column = predicted
               "per_author": {author: {"samples", "correct", "accuracy"}}}]}
"""

from __future__ import annotations

import argparse
import json
import math
import shutil
import sys
from collections import Counter
from pathlib import Path

from tbd.eval import games
from tbd.eval.authorship import STUDY_HINT, WIDTH, HEIGHT, _majority, _study, features
from tbd.eval.catalog import Design, design_key, load_designs, source_names
from tbd.eval.designs import Sprite, grade_sprite

AUTHORMODEL_VERSION = 1
DEFAULT_MIN_PER_AUTHOR = 10


def canonical_name(model: str) -> str:
    """A model's name as both sources can agree on it: "anthropic/claude-haiku-5.5"
    and "claude-haiku-5-5" are both "claude-haiku-5-5"."""
    return str(model).rsplit("/", 1)[-1].lower().replace(".", "-")


# ---------------------------------------------------------------- game characters

def _game_job_dirs(source: Path) -> list[Path]:
    """Job folders below source (a demo run or experiment folder), each job
    once: from agents/ (the checked archive) before live/."""
    found: dict[tuple, Path] = {}
    for cfg in sorted(Path(source).rglob("config.json")):
        job = cfg.parent
        if not any(job.glob("sample-*")):
            continue
        try:
            run = json.loads(cfg.read_text()).get("run_code")
        except (OSError, ValueError):
            continue
        # The live/ and agents/ copies of a job share its run code and name.
        key = (run or str(job.parent), job.name)
        if key not in found or ("agents" in job.parts and "agents" not in found[key].parts):
            found[key] = job
    return sorted(found.values())


def load_game_characters(sources: list[Path], skipped: Counter | None = None) -> list[Design]:
    """Every full-game sample's character under the sources, as Designs (the
    model as written in the job's config). Pass a Counter as `skipped` to
    learn how many samples gave no character ("no_character") or one the
    design grade refuses ("refused")."""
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
                if not grade_sprite(Sprite(None, None, list(rows)), None, width=WIDTH,
                                    min_rows=8, max_rows=HEIGHT).ok:
                    skipped["refused"] += 1
                    continue
                png = fields["character_png"]
                out.append(Design(
                    model=str(cfg.get("model") or job.name), task=str(cfg.get("task") or "?"),
                    variant=str(cfg.get("variant") or "?"),
                    run=cfg.get("run_code") or Path(source).name, job=job.name,
                    sample=int(sample_dir.name.split("-")[1]), attempt=0,
                    path=png.parent if png else sample_dir, rows=tuple(rows),
                    name=fields["name"], note=None, key=design_key(rows)))
    return out


# ---------------------------------------------------------------- training

def train(designs: list[Design], normalized: bool = False, authors: list[str] | None = None):
    """A logistic regression trained on every design (labels are canonical
    names), restricted to `authors` when given."""
    np, LogisticRegression, _ = _study()
    ds = [d for d in designs if authors is None or canonical_name(d.model) in authors]
    labels = {canonical_name(d.model) for d in ds}
    if len(labels) < 2:
        raise ValueError(f"training needs at least 2 authors, has {sorted(labels) or 'none'}")
    X = np.array([features(d.rows, normalized) for d in ds], dtype=float)
    y = np.array([canonical_name(d.model) for d in ds])
    clf = LogisticRegression(max_iter=2000)
    clf.fit(X, y)
    return clf


def predict(clf, rows_list, normalized: bool = False) -> list[str]:
    np, _, _ = _study()
    X = np.array([features(r, normalized) for r in rows_list], dtype=float)
    return [str(p) for p in clf.predict(X)]


# ---------------------------------------------------------------- scoring

def wilson(correct: int, n: int, z: float = 1.96) -> list[float]:
    """The 95% Wilson score interval for a proportion."""
    if n == 0:
        return [0.0, 1.0]
    p = correct / n
    centre = (p + z * z / (2 * n)) / (1 + z * z / n)
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / (1 + z * z / n)
    return [round(max(0.0, centre - half), 4), round(min(1.0, centre + half), 4)]


def binomial_p(correct: int, n: int, chance: float) -> float:
    """P(at least `correct` right out of n by guessing at `chance`)."""
    return round(min(1.0, sum(math.comb(n, k) * chance ** k * (1 - chance) ** (n - k)
                              for k in range(correct, n + 1))), 6)


def score_predictions(truth: list[str], pred: list[str], authors: list[str]) -> dict:
    n = len(truth)
    correct = sum(t == p for t, p in zip(truth, pred))
    index = {a: i for i, a in enumerate(authors)}
    matrix = [[0] * len(authors) for _ in authors]
    for t, p in zip(truth, pred):
        matrix[index[t]][index[p]] += 1
    per_author = {}
    for a in authors:
        k = sum(t == a for t in truth)
        c = sum(t == a == p for t, p in zip(truth, pred))
        per_author[a] = {"samples": k, "correct": c, "accuracy": round(c / k, 4) if k else None}
    chance = 1 / len(authors)
    return {"authors": authors, "samples": n, "accuracy": round(correct / n, 4),
            "interval95": wilson(correct, n), "chance": round(chance, 4),
            "p_value": binomial_p(correct, n, chance), "majority": _majority(truth),
            "confusion": {"labels": authors, "matrix": matrix}, "per_author": per_author}


def check(train_designs: list[Design], test_designs: list[Design], *,
          normalized: bool = False, min_per_author: int = DEFAULT_MIN_PER_AUTHOR) -> dict:
    """Train on train_designs and score on test_designs: the "runs",
    "excluded" and "train" parts of check.json."""
    test_counts = Counter(canonical_name(d.model) for d in test_designs)
    train_counts = Counter(canonical_name(d.model) for d in train_designs)
    authors = sorted(a for a, n in test_counts.items()
                     if n >= min_per_author and train_counts[a])
    excluded = {a: n for a, n in sorted(test_counts.items()) if a not in authors}
    result = {"train": {"samples": sum(train_counts[a] for a in authors),
                        "by_author": {a: train_counts[a] for a in authors}},
              "excluded": excluded, "runs": []}
    if len(authors) < 2:
        result["reason"] = (f"{len(authors)} author(s) have at least {min_per_author} test "
                            "sprites and training sprites; at least 2 are needed")
        return result
    test = [d for d in test_designs if canonical_name(d.model) in authors]
    truth = [canonical_name(d.model) for d in test]
    for n in ([False, True] if normalized else [False]):
        clf = train(train_designs, normalized=n, authors=authors)
        pred = predict(clf, [d.rows for d in test], normalized=n)
        result["runs"].append({"features": "normalized" if n else "as_written",
                               **score_predictions(truth, pred, authors)})
    return result


def _pct(x: float) -> str:
    return f"{100 * x:.1f}%"


def summary_lines(result: dict) -> list[str]:
    lines = [f"train: {result['train']['samples']} sprites "
             f"({', '.join(f'{a} {n}' for a, n in result['train']['by_author'].items())})"]
    if result.get("excluded"):
        lines.append("excluded from the test (too few sprites or not trained on): "
                     + ", ".join(f"{a} {n}" for a, n in result["excluded"].items()))
    if not result["runs"]:
        lines.append(f"no score: {result.get('reason')}")
    for r in result["runs"]:
        lo, hi = r["interval95"]
        lines.append(f"{r['features']}: accuracy {_pct(r['accuracy'])} on {r['samples']} "
                     f"characters (95% {_pct(lo)} to {_pct(hi)}), chance {_pct(r['chance'])}, "
                     f"p={r['p_value']:.3g}, majority {_pct(r['majority']['accuracy'])} "
                     f"({r['majority']['author']})")
        width = max(len(a) for a in r["authors"])
        lines.append(f"  {'true / guessed':<{width}}  " + "  ".join(
            f"{a[:12]:>12}" for a in r["authors"]))
        for a, row in zip(r["authors"], r["confusion"]["matrix"]):
            lines.append(f"  {a:<{width}}  " + "  ".join(f"{v:>12}" for v in row))
    return lines


# ---------------------------------------------------------------- CLI

def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = p.add_subparsers(dest="command", required=True)
    c = sub.add_parser("check", help="train on design sprites, score on game characters")
    c.add_argument("--train", type=Path, nargs="+", required=True,
                   help="experiment folders of design tasks to train on")
    c.add_argument("--test", type=Path, nargs="+", required=True,
                   help="demo run or experiment folders of full-game tasks to score")
    c.add_argument("--out", type=Path, default=None,
                   help="write check.json here (a folder; rebuilt from scratch)")
    c.add_argument("--normalized", action="store_true",
                   help="also score the position-normalised bitmaps")
    c.add_argument("--min-per-author", type=int, default=DEFAULT_MIN_PER_AUTHOR,
                   help=f"leave out authors with fewer test sprites (default "
                        f"{DEFAULT_MIN_PER_AUTHOR})")
    args = p.parse_args(argv)
    for folder in args.train + args.test:
        if not folder.is_dir():
            p.error(f"{folder} is not a folder")
    if args.out and args.out.exists() and (
            not args.out.is_dir() or (any(args.out.iterdir())
                                      and not (args.out / "check.json").exists())):
        p.error(f"{args.out} exists and is not an earlier check output")
    train_designs = load_designs(args.train)
    skipped: Counter = Counter()
    test_designs = load_game_characters(args.test, skipped)
    try:
        result = check(train_designs, test_designs, normalized=args.normalized,
                       min_per_author=args.min_per_author)
    except ImportError as e:
        print(f"error: {e} ({STUDY_HINT})", file=sys.stderr)
        return 2
    result = {"authormodel_version": AUTHORMODEL_VERSION,
              "train_sources": source_names(args.train),
              "test_sources": [str(t) for t in args.test],
              "min_per_author": args.min_per_author,
              "test_skipped": {"no_character": skipped["no_character"],
                               "refused": skipped["refused"]}, **result}
    for line in summary_lines(result):
        print(line)
    if args.out:
        if args.out.exists():
            shutil.rmtree(args.out)
        args.out.mkdir(parents=True)
        (args.out / "check.json").write_text(json.dumps(result, indent=2) + "\n")
        print(f"wrote {args.out}/check.json")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
