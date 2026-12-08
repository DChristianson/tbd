"""The authorship score (tbd.eval.authorship): features, grouped folds, the
too-little-data handling, human sprites, and that a classifier beats chance
only when the authors' styles differ."""

import json
import random
from pathlib import Path

import pytest

from tbd.eval import authorship
from tbd.eval.authorship import build, features, fold_assignments, load_human, pad, score
from tbd.eval.catalog import Design, design_key
from tests.test_catalog import DUDE, write_job

try:
    import numpy  # noqa: F401
    import sklearn  # noqa: F401
    HAVE_STUDY = True
except ImportError:
    HAVE_STUDY = False

needs_study = pytest.mark.skipif(
    not HAVE_STUDY, reason="numpy/scikit-learn not installed: pip install -e '.[study]'")


def design(model, rows, task="design1", variant="crab", sample=0):
    return Design(model=model, task=task, variant=variant, run=None, job=f"{model}-{variant}",
                  sample=sample, attempt=1, path=Path("."), rows=tuple(rows), name=None,
                  note=None, key=design_key(rows))


def noisy(rng, base, flips=4, height=12):
    """base (8-wide rows, padded to height) with a few random pixels flipped."""
    bits = [list(r) for r in (base + ["00000000"] * height)[:height]]
    for _ in range(flips):
        y, x = rng.randrange(height), rng.randrange(8)
        bits[y][x] = "1" if bits[y][x] == "0" else "0"
    rows = ["".join(r) for r in bits]
    return rows if any("1" in r for r in rows) else ["10000000"] + rows[1:]


TOP_HEAVY = ["11111111", "11111111", "11111111", "11111111"]
BOTTOM_HEAVY = ["00000000"] * 8 + ["11111111"] * 4
LEFT = ["11100000"] * 12


def authors_with(styles, n=40, seed=1, variants=("crab", "frog")):
    rng = random.Random(seed)
    return [design(model, noisy(rng, style), variant=variants[i % len(variants)], sample=i)
            for model, style in styles.items() for i in range(n)]


# ---------------------------------------------------------------- features

def test_padding_keeps_placement_and_fills_to_8_by_16():
    rows = ["00000000", "00011000", "00111100", "00011000",
            "00000000", "00000000", "00000000", "00000000"]
    bitmap = pad(rows)
    assert len(bitmap) == 16 and all(len(r) == 8 for r in bitmap)
    assert bitmap[:8] == rows and bitmap[8:] == ["00000000"] * 8
    f = features(rows)
    assert len(f) == 128 and set(f) <= {0, 1}
    assert f[8 + 3] == 1 and f[3] == 0   # row 1, column 3; the blank top row stays
    # Normalised, the same sprite moves to the top-left corner.
    n = features(rows, normalized=True)
    assert n[:4] == [0, 1, 1, 0] and sum(n) == sum(f)
    assert len(features(["1" * 8] * 20)) == 128   # too tall: cut to 16 rows


# ---------------------------------------------------------------- too little data

def test_authors_with_too_few_samples_are_left_out():
    ds = authors_with({"a": TOP_HEAVY, "b": BOTTOM_HEAVY}, n=12) \
        + authors_with({"c": LEFT}, n=3)
    run = score(ds, min_per_author=10) if HAVE_STUDY else None
    if run:
        assert run["excluded"] == {"c": 3} and run["authors"] == ["a", "b"]
    run = score(ds, min_per_author=20)   # nobody qualifies: no training, no crash
    assert run["status"] == "too_little_data"
    assert "at least 2 are needed" in run["reason"] and "c 3" in run["reason"]
    assert "accuracy" not in run


def test_one_distinct_design_is_too_little_data():
    ds = [design("a", DUDE, sample=i) for i in range(10)] + \
         [design("b", DUDE, sample=i) for i in range(10)]
    run = score(ds, min_per_author=5)
    assert run["status"] == "too_little_data" and "distinct design" in run["reason"]


def test_empty_experiment_is_too_little_data():
    assert score([])["status"] == "too_little_data"


@needs_study
def test_fewer_designs_than_folds_uses_one_fold_per_design():
    ds = ([design("a", TOP_HEAVY, sample=i) for i in range(6)]
          + [design("b", DUDE, sample=i) for i in range(6)]
          + [design("a", LEFT, sample=9)])
    run = score(ds, folds=5, min_per_author=2)
    assert run["status"] == "ok" and run["folds_used"] == 3 and run["samples"] == 13


# ---------------------------------------------------------------- folds and scores

@needs_study
def test_copies_of_a_design_share_a_fold():
    rng = random.Random(3)
    ds = []
    for model, style in {"a": TOP_HEAVY, "b": BOTTOM_HEAVY, "c": LEFT}.items():
        for i in range(30):
            rows = noisy(rng, style, flips=1)   # few flips: many repeats
            ds.append(design(model, rows, sample=i))
    assert len({d.key for d in ds}) < len(ds)   # there are copies to separate
    fold = fold_assignments(ds, 5, seed=42)
    key_folds = {}
    for d, k in zip(ds, fold):
        key_folds.setdefault(d.key, set()).add(k)
    assert all(len(ks) == 1 for ks in key_folds.values())
    assert set(fold) == set(range(5))
    assert fold == fold_assignments(ds, 5, seed=42)   # seeded


@needs_study
def test_distinct_styles_beat_chance():
    ds = authors_with({"a": TOP_HEAVY, "b": BOTTOM_HEAVY, "c": LEFT})
    run = score(ds)
    assert run["status"] == "ok" and run["samples"] == 120
    assert run["chance"] == pytest.approx(1 / 3, abs=1e-3)
    assert run["accuracy"] > 0.9
    assert run["accuracy"] > run["majority"]["accuracy"]
    m = run["confusion"]["matrix"]
    assert run["confusion"]["labels"] == ["a", "b", "c"]
    assert sum(map(sum, m)) == 120 and all(sum(r) == 40 for r in m)
    assert [(s["task"], s["variant"]) for s in run["per_subject"]] == \
        [("design1", "crab"), ("design1", "frog")]


@needs_study
def test_identical_styles_are_near_chance():
    rng = random.Random(7)
    ds = [design(m, noisy(rng, DUDE, flips=6), sample=i)
          for i in range(60) for m in ("a", "b", "c")]
    run = score(ds)
    assert run["status"] == "ok"
    assert abs(run["accuracy"] - 1 / 3) < 0.15


@needs_study
def test_placement_alone_is_lost_when_normalized():
    """Two authors draw the same figures, one a row lower: only placement
    tells them apart, so the normalised pass drops to about chance."""
    rng = random.Random(5)
    ds = []
    for i in range(60):
        rows = noisy(rng, DUDE, flips=3, height=8)
        ds.append(design("high", rows + ["00000000"] * 4, sample=i))
        ds.append(design("low", ["00000000"] * 4 + rows, sample=i))
    runs = {r["name"]: r for r in build(ds, normalized=True)}
    assert runs["models/as_written"]["accuracy"] > 0.9
    assert runs["models/normalized"]["accuracy"] < 0.7


@needs_study
def test_per_subject_runs_learn_a_style_that_flips_between_subjects():
    # a draws crabs top-heavy and frogs bottom-heavy; b does the opposite. No
    # style holds across subjects, so the pooled classifier is near chance,
    # but a classifier for one subject at a time tells them apart.
    ds = (authors_with({"a": TOP_HEAVY, "b": BOTTOM_HEAVY}, n=30, variants=("crab",))
          + authors_with({"a": BOTTOM_HEAVY, "b": TOP_HEAVY}, n=30, seed=2, variants=("frog",)))
    runs = build(ds, per_subject=True)
    assert [r["name"] for r in runs] == ["models/as_written", "models/as_written/design1/crab",
                                         "models/as_written/design1/frog"]
    assert runs[0]["subject"] is None and runs[0]["accuracy"] < 0.7
    assert runs[1]["subject"] == {"task": "design1", "variant": "crab"}
    assert runs[1]["samples"] == 60 and runs[1]["accuracy"] > 0.9
    assert runs[2]["accuracy"] > 0.9
    [c] = authorship.comparison(runs)
    assert [(r["variant"], r["own"] > 0.9, r["pooled"] < 0.8) for r in c["subjects"]] == \
        [("crab", True, True), ("frog", True, True)]
    assert "pooled against per subject" in authorship.render_report(
        {"source": "x", "folds": 5, "seed": 42, "min_per_author": 10, "runs": runs,
         "human": {"sprites": 0, "rejected": 0}})


def test_without_per_subject_there_are_only_pooled_runs():
    ds = authors_with({"a": TOP_HEAVY, "b": BOTTOM_HEAVY}, n=3)
    assert [r["subject"] for r in build(ds)] == [None]


@needs_study
def test_old_and_new_subjects_stay_separate():
    ds = authors_with({"a": TOP_HEAVY, "b": BOTTOM_HEAVY}, n=12)
    ds += [Design(**{**d.__dict__, "task": "t6"}) for d in ds]
    subjects = [(s["task"], s["variant"]) for s in score(ds)["per_subject"]]
    assert subjects == [("design1", "crab"), ("design1", "frog"), ("t6", "crab"), ("t6", "frog")]


# ---------------------------------------------------------------- human sprites

def write_human(root, task, variant, sprites):
    folder = root / task / variant / "human"
    folder.mkdir(parents=True)
    for i, rows in enumerate(sprites):
        (folder / f"{i:02d}.txt").write_text(
            f"NAME: Human {i}\nNOTE: drawn by a person.\nROWS:\n" + "\n".join(rows) + "\n")


def test_human_sprites_are_read_from_the_task_folders(tmp_path):
    rng = random.Random(9)
    write_human(tmp_path, "design1", "crab", [noisy(rng, LEFT) for _ in range(3)]
                + [["0101"] * 8])   # wrong width: rejected
    (tmp_path / "archive" / "2026-11-01" / "t6" / "frog").mkdir(parents=True)
    write_human(tmp_path / "archive" / "2026-11-01", "t6", "frog", [DUDE])
    human, rejected = load_human({("design1", "crab"), ("t6", "frog"), ("design1", "robot")},
                                 root=tmp_path)
    assert [(d.model, d.task, d.variant) for d in human] == \
        [("human", "design1", "crab")] * 3 + [("human", "t6", "frog")]
    assert rejected == {"design1/crab": 1}
    assert human[-1].key == design_key(DUDE)
    # Subjects the experiment doesn't have are not read.
    assert load_human({("design1", "frog")}, root=tmp_path) == ([], {})


@needs_study
def test_human_author_adds_runs_with_and_without(tmp_path):
    ds = authors_with({"a": TOP_HEAVY, "b": BOTTOM_HEAVY}, n=20, variants=("crab",))
    rng = random.Random(11)
    write_human(tmp_path, "design1", "crab", [noisy(rng, LEFT) for _ in range(15)])
    human, _ = load_human({d.subject for d in ds}, root=tmp_path)
    runs = build(ds, human, normalized=True)
    assert [r["name"] for r in runs] == ["models/as_written", "models/normalized",
                                         "models+human/as_written", "models+human/normalized"]
    assert runs[0]["authors"] == ["a", "b"]
    assert runs[2]["authors"] == ["a", "b", "human"] and runs[2]["samples"] == 55
    assert runs[2]["chance"] == pytest.approx(1 / 3, abs=1e-3)
    assert runs[2]["per_author"]["human"]["accuracy"] > 0.8


def test_no_human_sprites_means_models_only():
    ds = authors_with({"a": TOP_HEAVY}, n=3)
    assert [r["name"] for r in build(ds, [])] == ["models/as_written"]


# ---------------------------------------------------------------- CLI

@pytest.fixture
def experiment(tmp_path):
    rng = random.Random(13)
    exp = tmp_path / "exp"
    for model, style in {"model-a": TOP_HEAVY, "model-b": BOTTOM_HEAVY}.items():
        write_job(exp / "jobs", f"{model}-crab", model=model, variant="crab",
                  designs=[(noisy(rng, style), True, "n", "x") for _ in range(12)])
    return exp


@needs_study
def test_cli_writes_json_and_report_without_touching_attempts(experiment):
    before = sorted(p for p in experiment.rglob("*"))
    assert authorship.main([str(experiment), "--normalized"]) == 0
    out = experiment / "authorship"
    assert sorted(p for p in experiment.rglob("*") if out not in p.parents and p != out) == before
    result = json.loads((out / "authorship.json").read_text())
    assert result["authorship_version"] == 1 and result["human"]["sprites"] == 0
    assert [r["name"] for r in result["runs"]] == ["models/as_written", "models/normalized"]
    assert result["runs"][0]["status"] == "ok"
    assert "Confusion" in (out / "report.md").read_text()
    assert authorship.main([str(experiment)]) == 0   # an earlier output is rebuilt


def test_cli_reports_too_little_data(experiment, tmp_path, capsys):
    out = tmp_path / "scratch"
    assert authorship.main([str(experiment), "--out", str(out),
                            "--min-per-author", "50"]) == 0
    printed = capsys.readouterr().out
    assert "too little data" in printed and "model-a 12" in printed
    run = json.loads((out / "authorship.json").read_text())["runs"][0]
    assert run["status"] == "too_little_data"
    assert "Too little data" in (out / "report.md").read_text()


def test_cli_refuses_a_folder_it_did_not_write(experiment, tmp_path):
    other = tmp_path / "other"
    other.mkdir()
    (other / "keep.txt").write_text("mine")
    with pytest.raises(SystemExit):
        authorship.main([str(experiment), "--out", str(other)])
    assert (other / "keep.txt").exists()
    with pytest.raises(SystemExit):   # inside a job folder
        authorship.main([str(experiment), "--out", str(experiment / "jobs" / "model-a-crab" / "x")])
    empty = tmp_path / "empty"
    empty.mkdir()
    assert authorship.main([str(experiment), "--out", str(empty), "--min-per-author", "50"]) == 0


def test_cli_reads_several_folders_as_one(experiment, tmp_path, capsys):
    rng = random.Random(14)
    topup = tmp_path / "topup"
    write_job(topup / "jobs", "model-a-crab", model="model-a", variant="crab",
              designs=[(noisy(rng, TOP_HEAVY), True, "n", "x") for _ in range(3)])
    with pytest.raises(SystemExit):
        authorship.main([str(experiment), str(topup)])
    assert "--out is required" in capsys.readouterr().err
    out = tmp_path / "both"
    assert authorship.main([str(experiment), str(topup), "--out", str(out),
                            "--min-per-author", "50"]) == 0
    assert "model-a 15" in capsys.readouterr().out
    result = json.loads((out / "authorship.json").read_text())
    assert result["sources"] == [str(experiment.resolve()), str(topup.resolve())]
    assert f"`{topup.resolve()}`" in (out / "report.md").read_text()


# ---------------------------------------------------------------- transfer

def test_canonical_name_agrees_across_providers():
    assert authorship.canonical_name("anthropic/claude-haiku-5.5") == "claude-haiku-5-5"
    assert authorship.canonical_name("claude-haiku-5-5") == "claude-haiku-5-5"
    assert authorship.canonical_name("openai/gpt-6.2-sol") == authorship.canonical_name("gpt-6-2-sol")


def test_wilson_and_binomial():
    lo, hi = authorship.wilson(50, 100)
    assert lo < 0.5 < hi and round(lo + hi, 3) == 1.0
    assert authorship.binomial_p(0, 10, 0.5) == 1.0
    assert authorship.binomial_p(10, 10, 0.5) == pytest.approx(0.5 ** 10, abs=1e-6)


def styled(styles, n, seed, variant):
    rng = random.Random(seed)
    return [design(model, noisy(rng, style), variant=variant, sample=i)
            for model, style in styles.items() for i in range(n)]


@needs_study
def test_a_style_that_carries_over_beats_chance():
    train = styled({"claude-a-5-5": TOP_HEAVY, "b": BOTTOM_HEAVY}, 40, 1, "crab")
    test = styled({"anthropic/claude-a-5.5": TOP_HEAVY, "x/b": BOTTOM_HEAVY}, 20, 2, "idea0-s0")
    run = authorship.transfer(train, test)["runs"][0]
    assert run["authors"] == ["b", "claude-a-5-5"]
    assert run["accuracy"] > 0.9 and run["p_value"] < 0.001
    assert sum(map(sum, run["confusion"]["matrix"])) == 40


@needs_study
def test_training_is_restricted_to_the_authors_tested():
    train = styled({"a": TOP_HEAVY, "b": BOTTOM_HEAVY, "c": LEFT, "d": LEFT}, 30, 1, "crab")
    test = (styled({"a": TOP_HEAVY, "b": BOTTOM_HEAVY}, 20, 2, "idea0-s0")
            + styled({"c": LEFT}, 3, 3, "idea0-s0") + styled({"e": LEFT}, 20, 4, "idea0-s0"))
    r = authorship.transfer(train, test, min_per_author=10)
    assert r["excluded"] == {"c": 3, "e": 20}   # too few test sprites; never trained on
    assert r["train"]["by_author"] == {"a": 30, "b": 30}
    assert r["runs"][0]["authors"] == ["a", "b"] and r["runs"][0]["samples"] == 40


def test_one_author_left_is_no_transfer_score():
    train = styled({"a": TOP_HEAVY, "b": BOTTOM_HEAVY}, 10, 1, "crab")
    r = authorship.transfer(train, styled({"a": TOP_HEAVY}, 20, 2, "idea0-s0"))
    assert r["runs"] == [] and "at least 2" in r["reason"]


@needs_study
def test_cli_test_writes_transfer_json(experiment, tmp_path, monkeypatch, capsys):
    from tests.test_catalog import write_game_job
    run = tmp_path / "demo-1"
    rng = random.Random(5)
    styles = {"model-a": TOP_HEAVY, "model-b": BOTTOM_HEAVY}
    monkeypatch.setattr(authorship, "load_designs",
                        lambda sources: styled(styles, 30, 1, "crab"))
    for i in range(12):
        for model, style in styles.items():
            write_game_job(run / "live" / "pod", "demo-1", f"{model}-{i}", f"x/{model}",
                           noisy(rng, style))
    out = tmp_path / "out"
    assert authorship.main([str(experiment), "--test", str(run), "--normalized",
                            "--out", str(out)]) == 0
    result = json.loads((out / "transfer.json").read_text())
    assert result["mode"] == "transfer"
    assert [r["features"] for r in result["runs"]] == ["as_written", "normalized"]
    assert result["runs"][0]["samples"] == 24
    assert "## normalized" in (out / "transfer.md").read_text()
    assert "as_written: accuracy" in capsys.readouterr().out
    with pytest.raises(SystemExit):   # the output can't sit inside a test folder
        authorship.main([str(experiment), "--test", str(run), "--out", str(run / "x")])



# ---------------------------------------------------------------- a saved classifier

try:
    import onnxruntime  # noqa: F401
    import skl2onnx  # noqa: F401
    HAVE_ONNX = True
except ImportError:
    HAVE_ONNX = False


@needs_study
@pytest.mark.parametrize("styles", [
    {"a": TOP_HEAVY, "b": BOTTOM_HEAVY},
    {"a": TOP_HEAVY, "b": BOTTOM_HEAVY, "c": LEFT}])
def test_the_exported_numbers_give_the_classifiers_probabilities(styles):
    ds = styled(styles, 20, 1, "crab")
    clf = authorship.fit(ds, [d.model for d in ds])
    model = authorship.export_model(clf, normalized=False)
    assert len(model["weights"]) == len(styles) == len(model["intercepts"])
    proba = clf.predict_proba([authorship.features(d.rows) for d in ds])
    for d, row in zip(ds[:15], proba):
        got = dict(authorship.guess(model, d.rows))
        for label, p in zip(clf.classes_, row):
            assert got[label] == pytest.approx(p, abs=1e-9)


@needs_study
@pytest.mark.skipif(not HAVE_ONNX, reason="skl2onnx/onnxruntime not installed")
def test_the_onnx_model_gives_the_classifiers_probabilities():
    import numpy as np
    ds = styled({"a": TOP_HEAVY, "b": BOTTOM_HEAVY, "c": LEFT}, 20, 1, "crab")
    clf = authorship.fit(ds, [d.model for d in ds], normalized=True)
    data = authorship.onnx_model(clf, normalized=True)
    session = onnxruntime.InferenceSession(data)
    meta = session.get_modelmeta().custom_metadata_map
    assert json.loads(meta["labels"]) == ["a", "b", "c"] and meta["features"] == "normalized"
    X = np.array([authorship.features(d.rows, True) for d in ds], dtype=np.float32)
    labels, proba = session.run(None, {"sprite": X})
    assert list(labels) == list(clf.predict(X))
    assert np.abs(proba - clf.predict_proba(X)).max() < 1e-5
    model = authorship.export_model(clf, normalized=True)   # and the JSON scorer agrees
    for d, row in zip(ds, proba):
        got = dict(authorship.guess(model, d.rows))
        assert [got[label] for label in json.loads(meta["labels"])] == pytest.approx(row, abs=1e-5)


def test_load_model_checks_the_shapes(tmp_path):
    model = {"authorship_model_version": 1, "labels": ["a", "b"],
             "weights": [[0.0] * 128, [0.0] * 127], "intercepts": [0.0, 0.0]}
    (tmp_path / "m.json").write_text(json.dumps(model))
    with pytest.raises(ValueError):
        authorship.load_model(tmp_path / "m.json")
    model["weights"][1].append(0.0)
    (tmp_path / "m.json").write_text(json.dumps(model))
    assert authorship.load_model(tmp_path / "m.json")["labels"] == ["a", "b"]


@needs_study
def test_a_group_shares_a_fold():
    import dataclasses
    ds = styled({"a": TOP_HEAVY, "b": BOTTOM_HEAVY}, 30, 1, "idea0-s0")
    ds = [dataclasses.replace(d, group=f"idea{i % 6}") for i, d in enumerate(ds)]
    folds = fold_assignments(ds, 3, seed=1)
    by_group = {}
    for d, k in zip(ds, folds):
        by_group.setdefault(d.group, set()).add(k)
    assert all(len(ks) == 1 for ks in by_group.values())


@needs_study
@pytest.mark.skipif(not HAVE_ONNX, reason="skl2onnx/onnxruntime not installed")
def test_cli_save_writes_the_model_and_its_score(tmp_path, capsys):
    from tests.test_catalog import write_game_job
    rng = random.Random(5)
    runs = []
    for r in range(3):
        run = tmp_path / f"demo-{r}"
        runs.append(run)
        for i in range(8):
            for model, style in (("x/model-a.1", TOP_HEAVY), ("y/model-b", BOTTOM_HEAVY)):
                write_game_job(run / "live" / "pod", run.name, f"{model[2:]}-{i}", model,
                               noisy(rng, style), prompt=f"idea {i % 4}")
    out = tmp_path / "model"
    assert authorship.main([*map(str, runs), "--save", str(out)]) == 0
    assert sorted(p.name for p in out.iterdir()) == ["authorship-model.json", "authorship.onnx"]
    model = authorship.load_model(out / "authorship-model.json")
    assert model["features"] == "normalized"   # the default
    assert model["labels"] == ["model-a-1", "model-b"]
    assert model["names"] == {"model-a-1": ["x/model-a.1"], "model-b": ["y/model-b"]}
    assert model["trained_on"]["samples"] == 48
    assert model["checked"] == {"json_scorer": 48, "onnxruntime": 48}
    cv = model["cross_validation"]
    assert cv["accuracy"] > 0.9 and cv["seed"] == 42
    assert cv["by_task"] == {"design3": {"samples": 48, "accuracy": cv["accuracy"]}}
    assert model["onnx"] == "authorship.onnx"
    assert authorship.guess(model, TOP_HEAVY)[0][0] == "model-a-1"
    assert "cross-validated accuracy" in capsys.readouterr().out
    assert authorship.main([*map(str, runs), "--save", str(out), "--features", "as_written"]) == 0
    assert authorship.load_model(out / "authorship-model.json")["features"] == "as_written"
    with pytest.raises(SystemExit):   # not inside a folder it reads
        authorship.main([str(runs[0]), "--save", str(runs[0] / "model")])
    with pytest.raises(SystemExit):
        authorship.main([str(runs[0]), "--save", str(out), "--test", str(runs[1])])
    with pytest.raises(SystemExit):   # --features picks the step; --normalized means "also"
        authorship.main([str(runs[0]), "--save", str(out), "--normalized"])
    with pytest.raises(SystemExit):
        authorship.main([str(runs[0]), "--features", "as_written"])
