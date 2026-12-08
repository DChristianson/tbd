"""Authorship score: can a classifier tell which model drew a sprite from the
bitmap alone? (docs/design/character-study.md, "Authorship score").

    python -m tbd.eval.authorship experiments/<exp> [--out DIR] [--folds 5]
        [--seed 42] [--normalized] [--per-subject] [--min-per-author N]
    python -m tbd.eval.authorship experiments/<exp1> experiments/<exp2> ... --out DIR

Reads the same designs as the catalog (tbd.eval.catalog.load_designs), from
one folder or several read together (as the catalog does; --out is then
required), and
writes DIR (default experiments/<exp>/authorship/): authorship.json and a
short report.md. The output is derived. It is rebuilt from scratch on every
run, and nothing under the attempts is written.

Features
    Each sprite as the model wrote it, top row first, padded with blank rows
    at the bottom to 8 x 16: 128 binary features. Placement is kept, because
    where a model puts its figure can be part of its style. --normalized adds
    a second pass on the position-normalised bitmap (the catalog's crop,
    placed top-left), which shows how much of the accuracy comes from
    placement alone.

Classifier and split
    Logistic regression, scored by grouped k-fold cross-validation. The group
    is Design.key, so every copy of an exact design lands in the same fold and
    the classifier can't score by memorising a repeated bitmap. Every sample
    is used, duplicates included. The folds are stratified by author as far
    as the groups allow (scikit-learn's StratifiedGroupKFold, shuffled with
    --seed). Each sample is predicted once, by the model trained on the other
    folds, and the scores are computed over those out-of-fold predictions.

Pooled and per subject
    By default one classifier is trained over every subject together. It
    never sees which subject a sprite is, so it has to find a style that
    holds across subjects; its per-subject accuracies ("per_subject") are its
    own predictions grouped by subject. --per-subject adds, for every pooled
    run, one run per subject trained and tested on that subject's sprites
    alone, so the two can be compared. A per-subject run has fewer sprites to
    learn from but no other subjects to generalise over. Authors are filtered
    by --min-per-author within the subject.

Too little data
    An author with fewer than --min-per-author samples (default 10) is left
    out of a run and listed under "excluded". A run needs at least two
    authors and two distinct designs after that, or it is reported as
    "too_little_data" with the reason, and no score. When there are fewer
    distinct designs than --folds, the run uses one fold per design and says
    so ("folds_used").

Authors
    The models, plus "human" when tasks/<task>/<variant>/human/*.txt exist for
    the experiment's subjects (reply format, read by
    tbd.eval.designs.parse_sprite; files that would not pass the design grade
    are skipped and counted). With human sprites, every pass runs twice: once
    over the models only and once with the human author.

authorship.json
    {"authorship_version": 1, "source": <path given, or the common parent of several>,
     "sources": [<each path given, as tbd.eval.catalog.source_names records it>],
     "folds": k, "seed": s, "per_subject": bool,
     "min_per_author": n, "skipped": {"failed": n, "no_design": n},
     "human": {"sprites": n, "rejected": n, "by_subject": {"task/variant": n}},
     "runs": [{"name": "models/as_written", "authors_set": "models" | "models+human",
               "features": "as_written" | "normalized",
               "subject": null | {"task", "variant"},   # set on --per-subject runs,
                                                        # named e.g. models/as_written/design1/crab
               "status": "ok" | "too_little_data", "reason": str | null,
               "samples": n, "distinct_designs": n, "folds_used": k | null,
               "authors": [author, ...], "excluded": {author: samples},
               # the rest only when status is "ok":
               "accuracy": x, "chance": 1/len(authors),
               "majority": {"author": a, "accuracy": x},
               "confusion": {"labels": [author, ...],
                             "matrix": [[n, ...], ...]},   # row = true, column = predicted
               "per_author": {author: {"samples", "correct", "accuracy"}},
               "per_subject": [{"task", "variant", "samples", "authors",
                                "accuracy", "chance", "majority"}]}]}
    Per subject, chance and majority count only the authors that drew that
    subject. Old t6 and new design1 subjects stay separate, as in the catalog.

numpy and scikit-learn are the optional extra "study"
(pip install -e '.[study]'). They are imported only when a run has enough
data to train on.
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
import warnings
from collections import Counter
from pathlib import Path

from tbd.eval.catalog import (Design, add_sources_argument, check_sources, design_key,
                              load_designs, normalize, source_names, source_root)
from tbd.eval.designs import grade_sprite, parse_sprite
from tbd.eval.tasks import task_dir
from tbd.paths import TASKS

AUTHORSHIP_VERSION = 1
WIDTH, HEIGHT = 8, 16
HUMAN = "human"
DEFAULT_MIN_PER_AUTHOR = 10
STUDY_HINT = ("the authorship score needs numpy and scikit-learn: "
              "pip install -e '.[study]'")


# ---------------------------------------------------------------- features

def pad(rows) -> list[str]:
    """rows as an 8 x 16 bitmap: each row cut or padded with 0s to 8 columns,
    then blank rows added at the bottom (rows past 16 are dropped)."""
    out = [str(r).ljust(WIDTH, "0")[:WIDTH] for r in list(rows)[:HEIGHT]]
    return out + ["0" * WIDTH] * (HEIGHT - len(out))


def features(rows, normalized: bool = False) -> list[int]:
    """The 128 binary features of a sprite, row-major from the top-left. With
    normalized, the sprite is first cropped to its set pixels (the catalog's
    normalisation) and placed top-left."""
    bitmap = pad(normalize(rows) if normalized else rows)
    return [1 if c == "1" else 0 for r in bitmap for c in r]


# ---------------------------------------------------------------- human sprites

def load_human(subjects, root: Path = TASKS) -> tuple[list[Design], Counter]:
    """Human sprites for the given (task, variant) subjects, as Designs with
    model "human". Returns them and a Counter of rejected files per subject
    ("task/variant"). A file is rejected when it would not pass the design
    grade (8 wide, 8 to 16 rows, not blank)."""
    out: list[Design] = []
    rejected: Counter = Counter()
    for task, variant in sorted(set(subjects)):
        try:
            folder = task_dir(task, root) / variant / "human"
        except FileNotFoundError:
            continue
        for i, f in enumerate(sorted(folder.glob("*.txt"))):
            sprite, problem = parse_sprite(f.read_text())
            if not grade_sprite(sprite, problem, width=WIDTH, min_rows=8, max_rows=HEIGHT).ok:
                rejected[f"{task}/{variant}"] += 1
                continue
            out.append(Design(model=HUMAN, task=task, variant=variant, run=None,
                              job="human", sample=i, attempt=1, path=f,
                              rows=tuple(sprite.rows), name=sprite.name,
                              note=sprite.note, key=design_key(sprite.rows)))
    return out, rejected


# ---------------------------------------------------------------- scoring

def _study():
    """numpy, LogisticRegression and StratifiedGroupKFold, or ImportError
    with the install hint."""
    try:
        import numpy as np
        from sklearn.linear_model import LogisticRegression
        from sklearn.model_selection import StratifiedGroupKFold
    except ImportError as e:
        raise ImportError(f"{STUDY_HINT} ({e})") from None
    return np, LogisticRegression, StratifiedGroupKFold


def fold_assignments(designs: list[Design], folds: int, seed: int) -> list[int]:
    """The test fold of each design: grouped by Design.key, stratified by
    author as far as the groups allow. Needs at least `folds` distinct keys."""
    np, _, SGKF = _study()
    y = [d.model for d in designs]
    groups = [d.key for d in designs]
    splitter = SGKF(n_splits=folds, shuffle=True, random_state=seed)
    out = [-1] * len(designs)
    with warnings.catch_warnings():
        # "The least populated class in y has only n members": expected when
        # an author has few distinct designs; the split is still grouped.
        warnings.simplefilter("ignore", UserWarning)
        for k, (_, test) in enumerate(splitter.split(np.zeros(len(y)), y, groups)):
            for i in test:
                out[i] = k
    return out


def _predict_out_of_fold(designs, folds, seed, normalized) -> list[str]:
    np, LogisticRegression, _ = _study()
    X = np.array([features(d.rows, normalized) for d in designs], dtype=float)
    y = np.array([d.model for d in designs])
    fold = np.array(fold_assignments(designs, folds, seed))
    pred = np.empty(len(designs), dtype=object)
    for k in range(folds):
        test, train = fold == k, fold != k
        if not test.any():
            continue
        if len(set(y[train])) < 2:
            # Only one author left to learn from: it is the only possible guess.
            pred[test] = y[train][0]
            continue
        clf = LogisticRegression(max_iter=2000)
        clf.fit(X[train], y[train])
        pred[test] = clf.predict(X[test])
    return [str(p) for p in pred]


def _majority(labels: list[str]) -> dict:
    author, n = sorted(Counter(labels).items(), key=lambda kv: (-kv[1], kv[0]))[0]
    return {"author": author, "accuracy": round(n / len(labels), 4)}


def score(designs: list[Design], *, folds: int = 5, seed: int = 42,
          normalized: bool = False, min_per_author: int = DEFAULT_MIN_PER_AUTHOR,
          name: str = "", authors_set: str = "models",
          subject: tuple[str, str] | None = None) -> dict:
    """One run: filter authors, cross-validate, and score (one entry of
    authorship.json's "runs")."""
    counts = Counter(d.model for d in designs)
    kept = sorted(a for a, n in counts.items() if n >= min_per_author)
    excluded = {a: n for a, n in sorted(counts.items()) if n < min_per_author}
    ds = [d for d in designs if d.model in kept]
    keys = {d.key for d in ds}
    run = {"name": name, "authors_set": authors_set,
           "features": "normalized" if normalized else "as_written",
           "subject": {"task": subject[0], "variant": subject[1]} if subject else None,
           "status": "ok", "reason": None, "samples": len(ds),
           "distinct_designs": len(keys), "folds_used": None,
           "authors": kept, "excluded": excluded}
    if len(kept) < 2:
        have = ", ".join(f"{a} {n}" for a, n in sorted(counts.items())) or "no designs"
        run.update(status="too_little_data",
                   reason=f"{len(kept)} author(s) have at least {min_per_author} samples; "
                          f"at least 2 are needed (samples per author: {have})")
        return run
    if len(keys) < 2:
        run.update(status="too_little_data",
                   reason=f"only {len(keys)} distinct design among the kept authors; "
                          f"grouped folds need at least 2")
        return run
    k = min(folds, len(keys))
    run["folds_used"] = k
    pred = _predict_out_of_fold(ds, k, seed, normalized)
    truth = [d.model for d in ds]
    correct = [p == t for p, t in zip(pred, truth)]
    index = {a: i for i, a in enumerate(kept)}
    matrix = [[0] * len(kept) for _ in kept]
    for t, p in zip(truth, pred):
        matrix[index[t]][index[p]] += 1
    per_author = {}
    for a in kept:
        n = sum(t == a for t in truth)
        c = sum(ok for ok, t in zip(correct, truth) if t == a)
        per_author[a] = {"samples": n, "correct": c, "accuracy": round(c / n, 4)}
    per_subject = []
    for subject in sorted({d.subject for d in ds}):
        idx = [i for i, d in enumerate(ds) if d.subject == subject]
        labels = [truth[i] for i in idx]
        authors = sorted(set(labels))
        per_subject.append({
            "task": subject[0], "variant": subject[1], "samples": len(idx),
            "authors": authors,
            "accuracy": round(sum(correct[i] for i in idx) / len(idx), 4),
            "chance": round(1 / len(authors), 4), "majority": _majority(labels)})
    run.update(accuracy=round(sum(correct) / len(ds), 4),
               chance=round(1 / len(kept), 4), majority=_majority(truth),
               confusion={"labels": kept, "matrix": matrix},
               per_author=per_author, per_subject=per_subject)
    return run


def build(designs: list[Design], human: list[Design] | None = None, *,
          folds: int = 5, seed: int = 42, normalized: bool = False,
          min_per_author: int = DEFAULT_MIN_PER_AUTHOR, per_subject: bool = False) -> list[dict]:
    """Every run: models only, then with the human author when there are human
    sprites; as written, then normalized when asked. With per_subject, each
    pooled run is followed by one run per subject."""
    sets = [("models", designs)]
    if human:
        sets.append(("models+human", designs + human))
    passes = [False, True] if normalized else [False]
    runs = []
    for label, ds in sets:
        for n in passes:
            name = f"{label}/{'normalized' if n else 'as_written'}"
            common = dict(folds=folds, seed=seed, normalized=n, min_per_author=min_per_author,
                          authors_set=label)
            runs.append(score(ds, name=name, **common))
            if per_subject:
                for subj in sorted({d.subject for d in ds}):
                    runs.append(score([d for d in ds if d.subject == subj],
                                      name=f"{name}/{subj[0]}/{subj[1]}", subject=subj,
                                      **common))
    return runs


def comparison(runs: list[dict]) -> list[dict]:
    """For each pooled run that has per-subject runs: per subject, the pooled
    classifier's accuracy next to the accuracy of the one trained on that
    subject alone."""
    out = []
    for pooled in runs:
        if pooled["subject"] is not None:
            continue
        own = {(r["subject"]["task"], r["subject"]["variant"]): r for r in runs
               if r["subject"] is not None and r["name"].startswith(pooled["name"] + "/")}
        if not own:
            continue
        rows = []
        for (task, variant), r in sorted(own.items()):
            p = next((s for s in pooled.get("per_subject") or []
                      if (s["task"], s["variant"]) == (task, variant)), None)
            rows.append({"task": task, "variant": variant,
                         "pooled": p["accuracy"] if p else None,
                         "own": r.get("accuracy"), "chance": r.get("chance"),
                         "samples": r["samples"]})
        out.append({"name": pooled["name"], "subjects": rows})
    return out


# ---------------------------------------------------------------- report

def _pct(x: float) -> str:
    return f"{100 * x:.1f}%"


def summary_line(run: dict, named: bool = True) -> str:
    head = f"{run['name']}: " if named else ""
    if run["status"] != "ok":
        return f"{head}{'too' if named else 'Too'} little data. {run['reason']}"
    return (f"{head}accuracy {_pct(run['accuracy'])} over {run['samples']} samples "
            f"({run['distinct_designs']} distinct designs, {run['folds_used']} folds); "
            f"chance {_pct(run['chance'])}, always {run['majority']['author']} "
            f"{_pct(run['majority']['accuracy'])}")


def render_report(result: dict) -> str:
    out = ["# Authorship score", "",
           "Source: " + ", ".join(f"`{s}`" for s in result.get("sources") or [result["source"]])
           + ". Logistic regression on the 8 x 16 bitmap, "
           f"grouped {result['folds']}-fold cross-validation (copies of a design share a "
           f"fold), seed {result['seed']}. Authors with fewer than "
           f"{result['min_per_author']} samples are left out of a run.", ""]
    h = result["human"]
    out.append(f"Human sprites: {h['sprites']} ({h['rejected']} rejected)." if h["sprites"]
               or h["rejected"] else "Human sprites: none, so the models are the only authors.")
    for c in comparison(result["runs"]):
        out += ["", f"## {c['name']}: pooled against per subject", "",
                "Accuracy on each subject of the classifier trained on every subject "
                "(pooled) and of the one trained on that subject alone (own).", "",
                "| subject | samples | pooled | own | chance |", "|---|---|---|---|---|"]
        for r in c["subjects"]:
            cell = lambda x: _pct(x) if x is not None else "n/a"
            out.append(f"| {r['task']}/{r['variant']} | {r['samples']} | {cell(r['pooled'])} "
                       f"| {cell(r['own'])} | {cell(r['chance'])} |")
    for run in result["runs"]:
        out += ["", f"## {run['name']}", "", summary_line(run, named=False) + "."]
        if run["excluded"]:
            out.append("Excluded (too few samples): "
                       + ", ".join(f"{a} ({n})" for a, n in run["excluded"].items()) + ".")
        if run["status"] != "ok":
            continue
        labels = run["confusion"]["labels"]
        out += ["", "Confusion (rows: true author, columns: predicted):", "",
                "| true \\ predicted | " + " | ".join(labels) + " | accuracy |",
                "|---" * (len(labels) + 2) + "|"]
        for a, row in zip(labels, run["confusion"]["matrix"]):
            out.append(f"| {a} | " + " | ".join(map(str, row))
                       + f" | {_pct(run['per_author'][a]['accuracy'])} |")
        out += ["", "| subject | samples | accuracy | chance | majority |", "|---|---|---|---|---|"]
        for s in run["per_subject"]:
            out.append(f"| {s['task']}/{s['variant']} | {s['samples']} | {_pct(s['accuracy'])} "
                       f"| {_pct(s['chance'])} | {s['majority']['author']} "
                       f"{_pct(s['majority']['accuracy'])} |")
    return "\n".join(out) + "\n"


# ---------------------------------------------------------------- CLI

def _safe_out(out: Path, job_dirs: list[Path]) -> str | None:
    """Why `out` can't be (re)written, or None. It must not contain or sit
    inside a job folder, and an existing folder must be empty or hold an
    earlier authorship.json."""
    o = out.resolve()
    for j in job_dirs:
        j = j.resolve()
        if o == j or o in j.parents or j in o.parents:
            return f"{out} overlaps the job folder {j}"
    if out.exists() and (not out.is_dir() or (any(out.iterdir())
                                               and not (out / "authorship.json").exists())):
        return f"{out} exists and is not an earlier authorship output"
    return None


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    add_sources_argument(p)
    p.add_argument("--out", type=Path, default=None,
                   help="output folder (default: <experiment>/authorship; required with "
                        "several folders)")
    p.add_argument("--folds", type=int, default=5, help="cross-validation folds (default 5)")
    p.add_argument("--seed", type=int, default=42, help="fold shuffle seed (default 42)")
    p.add_argument("--normalized", action="store_true",
                   help="also score the position-normalised bitmaps")
    p.add_argument("--per-subject", action="store_true",
                   help="also train and score one classifier per subject")
    p.add_argument("--min-per-author", type=int, default=DEFAULT_MIN_PER_AUTHOR,
                   help=f"leave out authors with fewer samples (default {DEFAULT_MIN_PER_AUTHOR})")
    args = p.parse_args(argv)
    if args.folds < 2:
        p.error("--folds must be at least 2")
    out, job_dirs = check_sources(p, args.experiment, args.out, "authorship")
    problem = _safe_out(out, job_dirs)
    if problem:
        p.error(problem)
    skipped: Counter = Counter()
    designs = load_designs(args.experiment, skipped)
    human, rejected = load_human({d.subject for d in designs})
    try:
        runs = build(designs, human, folds=args.folds, seed=args.seed,
                     normalized=args.normalized, min_per_author=args.min_per_author,
                     per_subject=args.per_subject)
    except ImportError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    by_subject = Counter(f"{d.task}/{d.variant}" for d in human)
    result = {"authorship_version": AUTHORSHIP_VERSION, "source": str(source_root(args.experiment)),
              "sources": source_names(args.experiment),
              "folds": args.folds, "seed": args.seed, "per_subject": args.per_subject,
              "min_per_author": args.min_per_author,
              "skipped": {"failed": skipped["failed"], "no_design": skipped["no_design"]},
              "human": {"sprites": len(human), "rejected": sum(rejected.values()),
                        "by_subject": dict(sorted(by_subject.items()))},
              "runs": runs}
    if out.exists():
        shutil.rmtree(out)   # derived: rebuilt from scratch
    out.mkdir(parents=True)
    (out / "authorship.json").write_text(json.dumps(result, indent=2) + "\n")
    (out / "report.md").write_text(render_report(result))
    for run in runs:
        print(summary_line(run))
    print(f"wrote {out}/authorship.json and report.md ({len(designs)} model designs, "
          f"{len(human)} human sprites)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
