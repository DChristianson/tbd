"""Authorship score: can a classifier tell which model drew a sprite from the
bitmap alone? (docs/design/character-study.md, "Authorship score").

    python -m tbd.eval.authorship experiments/<exp> [--out DIR] [--folds 5]
        [--seed 42] [--normalized] [--per-subject] [--min-per-author N]
    python -m tbd.eval.authorship experiments/<exp1> experiments/<exp2> ... --out DIR
    python -m tbd.eval.authorship experiments/<design exp> ... --test experiments/<demo run> ...
        [--out DIR] [--normalized] [--min-per-author N]
    python -m tbd.eval.authorship experiments/<demo run> ... --save DIR
        [--features normalized|as_written] [--folds 5] [--seed 42] [--min-per-author N]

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

Transfer (--test)
    Can a classifier trained on one set of sprites name the authors of
    another? The demo wants to guess which model wrote a game from the player
    character the model declares (tasks/design3/), using a classifier trained
    on design sprites. With --test, the folders given are the training set:
    every sprite, no folds. The test set is the game characters under the
    --test folders (demo run or experiment folders; catalog.load_game_characters).
    Two harness runs can name one model differently (claude-haiku-5-5 from
    the Anthropic API, anthropic/claude-haiku-5.5 through OpenRouter), so
    authors are matched by canonical_name. An author is kept only with at
    least --min-per-author test sprites and some training sprites; the
    classifier is trained on the kept authors only, so it never guesses a
    model that isn't in the test. Each run reports accuracy with a 95% Wilson
    interval and the one-sided binomial p-value against chance, the majority
    guess (which the classifier can't know: the training set is balanced, the
    test need not be) and the confusion matrix. Output, in DIR (default
    <folder>/authorship-transfer): transfer.json and transfer.md.

    transfer.json
        {"authorship_version": 1, "mode": "transfer", "sources": [...],
         "test_sources": [...], "min_per_author": n,
         "test_skipped": {"no_character": n, "refused": n},
         "train": {"samples": n, "by_author": {author: n}},
         "excluded": {author: test sprites},
         "reason": str,                           # only when there are no runs
         "runs": [{"features": "as_written" | "normalized", "authors": [...],
                   "samples": n, "accuracy": x, "interval95": [lo, hi],
                   "chance": x, "p_value": x, "majority": {"author", "accuracy"},
                   "confusion": {"labels", "matrix"}, "per_author": {...}}]}

A saved classifier (--save)
    For the demo, which guesses who drew each game's character: train on
    the sprites under the folders given, design sprites and game characters
    alike, and write the classifier to DIR. Authors are canonical names, as
    in transfer. An author with fewer than --min-per-author sprites is left
    out, and the classifier is trained on every sprite of the others.

    Give it the demo runs (experiments/demo-*) alone. On the ten saved runs
    (85 characters by three models), a classifier trained on their
    characters scores 62% (normalized) and 66% (as written) on ideas it has
    not seen, at seed 42, against chance at 33%; other seeds move each by a
    few points. Adding those three models' design1 sprites lowers that to 45% to
    52% on the same characters, because design1's fixed subjects teach a
    style that carries over poorly to free subjects. Adding all of design1
    is worse still (18%), because it brings in four authors that the demo
    runs barely use (beads tbd-ugo.12.1, tbd-ugo.12.2).
    --features picks the feature step, normalized by default. In
    cross-validation on the game characters the two steps are within a few
    points of each other. Normalized carried over better from design1 to the
    game characters (bead tbd-ugo.12.1), which suggests it depends less on
    where a model happens to place its figure.

    authorship-model.json
        {"authorship_model_version": 1, "features": "as_written" | "normalized",
         "width": 8, "height": 16, "feature_rule": <how a sprite becomes 128 numbers>,
         "labels": [author, ...], "weights": [[128 numbers] per label],
         "intercepts": [one per label], "probability": <the rule below>,
         "names": {author: [model names as the runs wrote them]},
         "trained_on": {"sources", "samples", "by_task", "by_author", "excluded", "skipped"},
         "cross_validation": {"folds_used", "seed", "grouping", "accuracy", "chance",
                              "majority", "confusion", "per_author",
                              "by_task": {task: {"samples", "accuracy"}}},
         "checked": {"json_scorer": n, "onnxruntime": n | null},
         "onnx": <file name>, "trained": <UTC time>, "versions": {...}}
        A label's probability is the softmax over labels of weights . features
        + intercepts, which guess() computes in plain Python. The file is
        enough to score a sprite without numpy or scikit-learn, in Python or
        in a browser. The cross-validated accuracy is measured before the
        final training, with grouped folds as above. The game characters
        written for one idea (one prompt, in any run) also share a fold, so
        the score is for ideas the classifier has not seen; ungrouped folds
        overstate it. "by_task" splits the accuracy by task, so that with
        design sprites in the training set the game characters' own score is
        still visible.
    authorship.onnx
        The same classifier as ONNX (skl2onnx, zipmap off): input "sprite",
        float, n x 128, the features above; outputs "label" and
        "probabilities" (n x labels). Its metadata holds the labels, in the
        probabilities' order, and the feature step.
    Before writing, the JSON numbers and (with onnxruntime) the ONNX model are
    checked to give the classifier's own guess for every training sprite;
    "checked" counts them. DIR is rebuilt from scratch.

numpy and scikit-learn are the optional extra "study"
(pip install -e '.[study]'), with skl2onnx, onnx and onnxruntime for
--save. They are imported only when a run has enough data to train on.
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import math
import shutil
import sys
import warnings
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

from tbd.eval.catalog import (Design, add_sources_argument, check_sources, design_key,
                              load_designs, load_game_characters, normalize, source_names,
                              source_root)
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


def canonical_name(model: str) -> str:
    """A model's name as two harness runs can agree on it, whatever provider
    served it: the part after the last "/", lower case, "." as "-". So
    "anthropic/claude-haiku-5.5" (OpenRouter) and "claude-haiku-5-5" (the
    Anthropic API) are both "claude-haiku-5-5"."""
    return str(model).rsplit("/", 1)[-1].lower().replace(".", "-")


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
    """The test fold of each design: grouped by Design.fold_group (the
    design's key, or for game characters the prompt they were written for),
    stratified by author as far as the groups allow. Needs at least `folds`
    distinct groups."""
    np, _, SGKF = _study()
    y = [d.model for d in designs]
    groups = [d.fold_group for d in designs]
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


def fit(designs: list[Design], labels: list[str], normalized: bool = False):
    """The classifier, trained on the designs' features with these labels."""
    np, LogisticRegression, _ = _study()
    clf = LogisticRegression(max_iter=2000)
    clf.fit(np.array([features(d.rows, normalized) for d in designs], dtype=float),
            np.array(labels))
    return clf


def predict(clf, designs: list[Design], normalized: bool = False) -> list[str]:
    np, _, _ = _study()
    X = np.array([features(d.rows, normalized) for d in designs], dtype=float)
    return [str(p) for p in clf.predict(X)]


def _predict_out_of_fold(designs, folds, seed, normalized) -> list[str]:
    np, _, _ = _study()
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
        clf = fit([designs[i] for i in np.flatnonzero(train)], list(y[train]), normalized)
        pred[test] = predict(clf, [designs[i] for i in np.flatnonzero(test)], normalized)
    return [str(p) for p in pred]


def _majority(labels: list[str]) -> dict:
    author, n = sorted(Counter(labels).items(), key=lambda kv: (-kv[1], kv[0]))[0]
    return {"author": author, "accuracy": round(n / len(labels), 4)}


def tally(truth: list[str], pred: list[str], authors: list[str]) -> dict:
    """Accuracy, chance, majority, confusion and per_author for predictions
    against the true authors (each in `authors`)."""
    index = {a: i for i, a in enumerate(authors)}
    matrix = [[0] * len(authors) for _ in authors]
    for t, p in zip(truth, pred):
        matrix[index[t]][index[p]] += 1
    per_author = {}
    for a in authors:
        n = sum(t == a for t in truth)
        c = matrix[index[a]][index[a]]
        per_author[a] = {"samples": n, "correct": c, "accuracy": round(c / n, 4) if n else None}
    correct = sum(t == p for t, p in zip(truth, pred))
    return {"accuracy": round(correct / len(truth), 4), "chance": round(1 / len(authors), 4),
            "majority": _majority(truth), "confusion": {"labels": authors, "matrix": matrix},
            "per_author": per_author}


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
    groups = {d.fold_group for d in ds}
    if len(groups) < 2:
        run.update(status="too_little_data",
                   reason=f"only {len(groups)} distinct design (or prompt) among the kept "
                          f"authors; grouped folds need at least 2")
        return run
    k = min(folds, len(groups))
    run["folds_used"] = k
    pred = _predict_out_of_fold(ds, k, seed, normalized)
    truth = [d.model for d in ds]
    correct = [p == t for p, t in zip(pred, truth)]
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
    run.update(**tally(truth, pred, kept), per_subject=per_subject)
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


# ---------------------------------------------------------------- transfer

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


def transfer(train: list[Design], test: list[Design], *, normalized: bool = False,
             min_per_author: int = DEFAULT_MIN_PER_AUTHOR) -> dict:
    """Train on every design in `train` (no folds) and score on `test`, by
    canonical name: the "train", "excluded" and "runs" of transfer.json."""
    test_counts = Counter(canonical_name(d.model) for d in test)
    train_counts = Counter(canonical_name(d.model) for d in train)
    authors = sorted(a for a, n in test_counts.items()
                     if n >= min_per_author and train_counts[a])
    result = {"train": {"samples": sum(train_counts[a] for a in authors),
                        "by_author": {a: train_counts[a] for a in authors}},
              "excluded": {a: n for a, n in sorted(test_counts.items()) if a not in authors},
              "runs": []}
    if len(authors) < 2:
        result["reason"] = (f"{len(authors)} author(s) have at least {min_per_author} test "
                            "sprites and some training sprites; at least 2 are needed")
        return result
    tr = [d for d in train if canonical_name(d.model) in authors]
    te = [d for d in test if canonical_name(d.model) in authors]
    truth = [canonical_name(d.model) for d in te]
    for n in ([False, True] if normalized else [False]):
        clf = fit(tr, [canonical_name(d.model) for d in tr], n)
        pred = predict(clf, te, n)
        correct = sum(t == p for t, p in zip(truth, pred))
        result["runs"].append({"features": "normalized" if n else "as_written",
                               "authors": authors, "samples": len(te),
                               "interval95": wilson(correct, len(te)),
                               "p_value": binomial_p(correct, len(te), 1 / len(authors)),
                               **tally(truth, pred, authors)})
    return result


# ---------------------------------------------------------------- a saved classifier

MODEL_VERSION = 1
MODEL_FILE = "authorship-model.json"
ONNX_FILE = "authorship.onnx"
FEATURE_RULE = ("the sprite's rows top first, each cut or padded with 0s to 8 columns, blank "
                "rows added at the bottom to 16 rows (rows past 16 dropped); 1 for a set "
                "pixel, else 0; row-major from the top-left. normalized: the sprite is "
                "first cropped to its set pixels (tbd.eval.catalog.normalize)")


def export_model(clf, normalized: bool) -> dict:
    """The classifier's numbers as plain lists: one weight row and one
    intercept per label, so that a label's probability is the softmax of
    weights . features + intercepts. scikit-learn keeps a single row for two
    labels (the second label's logit, against 0 for the first); it is
    written as two rows, the first all zeros, which gives the same
    probabilities."""
    labels = [str(c) for c in clf.classes_]
    weights = [[float(w) for w in row] for row in clf.coef_]
    intercepts = [float(b) for b in clf.intercept_]
    if len(labels) == 2:
        weights = [[0.0] * len(weights[0])] + weights
        intercepts = [0.0] + intercepts
    return {"features": "normalized" if normalized else "as_written",
            "width": WIDTH, "height": HEIGHT, "feature_rule": FEATURE_RULE,
            "labels": labels, "weights": weights, "intercepts": intercepts,
            "probability": "softmax over weights . features + intercepts, one row per label"}


def guess(model: dict, rows) -> list[tuple[str, float]]:
    """Each label's probability for a sprite (its rows, top first), most
    likely first: the saved model applied in plain Python."""
    x = features(rows, model["features"] == "normalized")
    logits = [sum(w * v for w, v in zip(row, x)) + b
              for row, b in zip(model["weights"], model["intercepts"])]
    top = max(logits)
    exps = [math.exp(z - top) for z in logits]
    total = sum(exps)
    return sorted(((label, e / total) for label, e in zip(model["labels"], exps)),
                  key=lambda kv: -kv[1])


def load_model(path: Path) -> dict:
    """A saved authorship-model.json, checked."""
    model = json.loads(Path(path).read_text())
    if model.get("authorship_model_version") != MODEL_VERSION:
        raise ValueError(f"{path}: not an authorship model of version {MODEL_VERSION}")
    k, n = len(model["labels"]), WIDTH * HEIGHT
    if len(model["weights"]) != k or len(model["intercepts"]) != k \
            or any(len(row) != n for row in model["weights"]):
        raise ValueError(f"{path}: weights and intercepts don't match {k} labels and {n} features")
    return model


def onnx_model(clf, normalized: bool) -> bytes:
    """The classifier as ONNX: input "sprite" (float, n x 128, the features
    above), outputs "label" and "probabilities" (n x labels, in the order of
    the metadata's labels)."""
    try:
        from skl2onnx import to_onnx
        from skl2onnx.common.data_types import FloatTensorType
    except ImportError as e:
        raise ImportError(f"{STUDY_HINT} ({e})") from None
    onx = to_onnx(clf, initial_types=[("sprite", FloatTensorType([None, WIDTH * HEIGHT]))],
                  options={id(clf): {"zipmap": False}})
    for key, value in (("labels", json.dumps([str(c) for c in clf.classes_])),
                       ("features", "normalized" if normalized else "as_written"),
                       ("feature_rule", FEATURE_RULE)):
        entry = onx.metadata_props.add()
        entry.key, entry.value = key, value
    return onx.SerializeToString()


def _onnx_guesses(data: bytes, designs: list[Design], normalized: bool) -> list[str] | None:
    """onnxruntime's guesses for the designs, or None without onnxruntime."""
    try:
        import numpy as np
        import onnxruntime
    except ImportError:
        return None
    session = onnxruntime.InferenceSession(data)
    X = np.array([features(d.rows, normalized) for d in designs], dtype=np.float32)
    return [str(label) for label in session.run(["label"], {"sprite": X})[0]]


def train_model(designs: list[Design], *, normalized: bool = True, folds: int = 5,
                seed: int = 42, min_per_author: int = DEFAULT_MIN_PER_AUTHOR):
    """Score the designs by grouped cross-validation, then train on all of
    them. Authors are canonical names. Returns (the model's JSON content, the
    ONNX bytes); raises ValueError when there is too little data."""
    names: dict[str, set] = {}
    for d in designs:
        names.setdefault(canonical_name(d.model), set()).add(d.model)
    relabelled = [dataclasses.replace(d, model=canonical_name(d.model)) for d in designs]
    cv = score(relabelled, folds=folds, seed=seed, normalized=normalized,
               min_per_author=min_per_author, name="cross_validation")
    if cv["status"] != "ok":
        raise ValueError(cv["reason"])
    kept = [d for d in relabelled if d.model in cv["authors"]]
    clf = fit(kept, [d.model for d in kept], normalized)
    model = export_model(clf, normalized)
    # The saved numbers must give the classifier's own answers.
    expected = predict(clf, kept, normalized)
    if [guess(model, d.rows)[0][0] for d in kept] != expected:
        raise RuntimeError("the exported weights don't reproduce the classifier's guesses")
    data = onnx_model(clf, normalized)
    onnx_guesses = _onnx_guesses(data, kept, normalized)
    if onnx_guesses is not None and onnx_guesses != expected:
        raise RuntimeError("the ONNX model doesn't reproduce the classifier's guesses")
    by_task = Counter(d.task for d in kept)
    cv_by_task: dict[str, dict] = {}
    for s in cv["per_subject"]:
        t = cv_by_task.setdefault(s["task"], {"samples": 0, "correct": 0})
        t["samples"] += s["samples"]
        t["correct"] += round(s["accuracy"] * s["samples"])
    cv_by_task = {task: {"samples": t["samples"], "accuracy": round(t["correct"] / t["samples"], 4)}
                  for task, t in sorted(cv_by_task.items())}
    model = {"authorship_model_version": MODEL_VERSION, **model,
             "names": {a: sorted(names[a]) for a in model["labels"]},
             "trained_on": {"samples": len(kept), "by_task": dict(sorted(by_task.items())),
                            "by_author": {a: cv["per_author"][a]["samples"]
                                          for a in model["labels"]},
                            "excluded": cv["excluded"]},
             "cross_validation": {k: cv[k] for k in ("folds_used", "accuracy", "chance",
                                                     "majority", "confusion", "per_author")}
                                 | {"by_task": cv_by_task, "seed": seed,
                                    "grouping": "copies of a design share a fold; so do the "
                                    "game characters written for one idea (one prompt, in "
                                    "any run)"},
             "checked": {"json_scorer": len(kept), "onnxruntime": len(kept)
                         if onnx_guesses is not None else None}}
    return model, data


def _save_main(p, args) -> int:
    """--save: train on the sprites under the folders given (design sprites
    and game characters), write the model as JSON and ONNX."""
    for f in args.experiment:
        if not f.is_dir():
            p.error(f"{f} is not a folder")
    out = args.save
    problem = _safe_out(out, list(args.experiment), marker=MODEL_FILE)
    if problem:
        p.error(problem)
    skipped: Counter = Counter()
    designs = load_designs(args.experiment, skipped) + load_game_characters(args.experiment,
                                                                            skipped)
    try:
        model, data = train_model(designs, normalized=args.features == "normalized",
                                  folds=args.folds, seed=args.seed,
                                  min_per_author=args.min_per_author)
    except ImportError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    except ValueError as e:
        print(f"error: too little data to train on: {e}", file=sys.stderr)
        return 1
    if out.exists():
        shutil.rmtree(out)   # derived: rebuilt from scratch
    out.mkdir(parents=True)
    model["trained_on"] = {"sources": source_names(args.experiment), **model["trained_on"],
                           "skipped": dict(sorted(skipped.items()))}
    model |= {"onnx": ONNX_FILE,
              "trained": datetime.now(timezone.utc).isoformat(timespec="seconds"),
              "versions": _versions()}
    (out / MODEL_FILE).write_text(json.dumps(model, indent=2) + "\n")
    (out / ONNX_FILE).write_bytes(data)
    cv = model["cross_validation"]
    print(f"{model['features']}: {model['trained_on']['samples']} sprites, "
          f"{', '.join(f'{a} {n}' for a, n in model['trained_on']['by_author'].items())}; "
          f"cross-validated accuracy {_pct(cv['accuracy'])} ({cv['folds_used']} folds, "
          f"grouped by design and idea), chance {_pct(cv['chance'])}, always "
          f"{cv['majority']['author']} {_pct(cv['majority']['accuracy'])}")
    if len(cv["by_task"]) > 1:
        print("by task: " + ", ".join(f"{t} {_pct(v['accuracy'])} of {v['samples']}"
                                      for t, v in cv["by_task"].items()))
    print(f"wrote {out}/{MODEL_FILE} and {ONNX_FILE}")
    return 0


def _versions() -> dict:
    out = {}
    for name in ("sklearn", "skl2onnx", "onnx"):
        try:
            out[name] = __import__(name).__version__
        except ImportError:
            pass
    return out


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
        out += [""] + _confusion_table(run)
        out += ["", "| subject | samples | accuracy | chance | majority |", "|---|---|---|---|---|"]
        for s in run["per_subject"]:
            out.append(f"| {s['task']}/{s['variant']} | {s['samples']} | {_pct(s['accuracy'])} "
                       f"| {_pct(s['chance'])} | {s['majority']['author']} "
                       f"{_pct(s['majority']['accuracy'])} |")
    return "\n".join(out) + "\n"


def _confusion_table(run: dict) -> list[str]:
    labels = run["confusion"]["labels"]
    out = ["Confusion (rows: true author, columns: predicted):", "",
           "| true \\ predicted | " + " | ".join(labels) + " | accuracy |",
           "|---" * (len(labels) + 2) + "|"]
    for a, row in zip(labels, run["confusion"]["matrix"]):
        out.append(f"| {a} | " + " | ".join(map(str, row))
                   + f" | {_pct(run['per_author'][a]['accuracy'])} |")
    return out


def transfer_line(run: dict) -> str:
    lo, hi = run["interval95"]
    return (f"{run['features']}: accuracy {_pct(run['accuracy'])} over {run['samples']} "
            f"sprites (95% {_pct(lo)} to {_pct(hi)}); chance {_pct(run['chance'])}, "
            f"p = {run['p_value']:.3g}; always {run['majority']['author']} "
            f"{_pct(run['majority']['accuracy'])}")


def render_transfer(result: dict) -> str:
    t = result["train"]
    out = ["# Authorship transfer", "",
           "Trained on " + ", ".join(f"`{s}`" for s in result["sources"]) + " (every sprite, "
           "no folds); tested on the game characters under "
           + ", ".join(f"`{s}`" for s in result["test_sources"]) + ". Authors are matched by "
           "canonical name.", "",
           f"Training sprites: {t['samples']} ("
           + ", ".join(f"{a} {n}" for a, n in t["by_author"].items()) + ").",
           f"Test sprites skipped: {result['test_skipped']['no_character']} without a "
           f"character, {result['test_skipped']['refused']} refused by the design grade."]
    if result["excluded"]:
        out.append(f"Excluded (fewer than {result['min_per_author']} test sprites, or no "
                   "training sprites): "
                   + ", ".join(f"{a} ({n})" for a, n in result["excluded"].items()) + ".")
    if not result["runs"]:
        out += ["", f"No score: {result['reason']}."]
    for run in result["runs"]:
        out += ["", f"## {run['features']}", "", transfer_line(run) + ".", ""]
        out += _confusion_table(run)
    return "\n".join(out) + "\n"


def _transfer_main(p, args) -> int:
    """--test: train on the positional folders, score on the game characters
    under --test, write transfer.json and transfer.md."""
    if args.per_subject:
        p.error("--per-subject does not apply with --test")
    out, job_dirs = check_sources(p, args.experiment, args.out, "authorship-transfer")
    for t in args.test:
        if not t.is_dir():
            p.error(f"{t} is not a folder")
    problem = _safe_out(out, job_dirs + list(args.test))
    if problem:
        p.error(problem)
    skipped: Counter = Counter()
    test = load_game_characters(args.test, skipped)
    try:
        part = transfer(load_designs(args.experiment), test, normalized=args.normalized,
                        min_per_author=args.min_per_author)
    except ImportError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    result = {"authorship_version": AUTHORSHIP_VERSION, "mode": "transfer",
              "sources": source_names(args.experiment),
              "test_sources": source_names(args.test),
              "min_per_author": args.min_per_author,
              "test_skipped": {"no_character": skipped["no_character"],
                               "refused": skipped["refused"]}, **part}
    if out.exists():
        shutil.rmtree(out)   # derived: rebuilt from scratch
    out.mkdir(parents=True)
    (out / "transfer.json").write_text(json.dumps(result, indent=2) + "\n")
    (out / "transfer.md").write_text(render_transfer(result))
    if part["excluded"]:
        print("excluded: " + ", ".join(f"{a} {n}" for a, n in part["excluded"].items()))
    for run in part["runs"]:
        print(transfer_line(run))
    if not part["runs"]:
        print(f"no score: {part['reason']}")
    print(f"wrote {out}/transfer.json and transfer.md ({len(test)} test sprites)")
    return 0


# ---------------------------------------------------------------- CLI

def _safe_out(out: Path, job_dirs: list[Path], marker: str | None = None) -> str | None:
    """Why `out` can't be (re)written, or None. It must not contain or sit
    inside a job folder, and an existing folder must be empty or hold an
    earlier authorship.json."""
    o = out.resolve()
    for j in job_dirs:
        j = j.resolve()
        if o == j or o in j.parents or j in o.parents:
            return f"{out} overlaps the job folder {j}"
    if out.exists() and (not out.is_dir() or (any(out.iterdir())
                                               and not (out / "authorship.json").exists()
                                               and not (out / "transfer.json").exists()
                                               and not (marker and (out / marker).exists()))):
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
    p.add_argument("--test", type=Path, nargs="+", default=None, metavar="FOLDER",
                   help="train on the folders given (every sprite, no folds) and score on the "
                        "game characters under these demo run or experiment folders; writes "
                        "transfer.json (default output: <folder>/authorship-transfer)")
    p.add_argument("--save", type=Path, default=None, metavar="DIR",
                   help="train on the folders given (design sprites and game characters, "
                        "every sprite of each author kept) and write the classifier to DIR as "
                        f"{MODEL_FILE} and {ONNX_FILE}, with its grouped cross-validated "
                        "accuracy")
    p.add_argument("--features", choices=["normalized", "as_written"], default=None,
                   help="with --save: the feature step of the saved classifier "
                        "(default normalized)")
    args = p.parse_args(argv)
    if args.save and args.test:
        p.error("--save and --test are separate runs")
    if args.save:
        if args.per_subject or args.out or args.normalized:
            p.error("--per-subject, --out and --normalized don't apply with --save "
                    "(--features picks the feature step)")
        if args.folds < 2:
            p.error("--folds must be at least 2")
        args.features = args.features or "normalized"
        return _save_main(p, args)
    if args.features:
        p.error("--features applies only with --save")
    if args.test:
        return _transfer_main(p, args)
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
