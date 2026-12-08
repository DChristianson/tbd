"""The design catalog (tbd.eval.catalog): position normalisation, what counts
as the same design, the diversity metrics, reading both experiment layouts,
the output files and escaping model-written text."""

import json
import math
from pathlib import Path

import pytest

from tbd.eval import catalog
from tbd.eval.catalog import (build_catalog, design_key, diversity, find_job_dirs,
                              group_designs, load_designs, normalize, pixel_distance,
                              render_html)

DUDE = ["00011000", "00111100", "00011000", "01111110",
        "00011000", "00111100", "00100100", "01100110"]


def shift(rows, down=0, right=0, height=None):
    """rows moved down and right inside an 8-wide sprite, padded to height."""
    moved = ["00000000"] * down + [("0" * right + r)[:8] for r in rows]
    return moved + ["00000000"] * ((height or len(moved)) - len(moved))


def mirror(rows):
    return [r[::-1] for r in rows]


# ---------------------------------------------------------------- keys

def test_normalize_crops_to_the_set_pixels():
    rows = shift(["11", "01"], down=3, right=2, height=10)
    assert normalize(rows) == ["11", "01"]
    assert normalize(["00000000"] * 8) == []


def test_a_sprite_moved_down_or_right_is_the_same_design():
    key = design_key(DUDE)
    assert design_key(shift(DUDE, down=2, height=12)) == key
    assert design_key(shift(DUDE, right=1)) == key
    assert design_key(shift(DUDE, down=1, right=1, height=16)) == key


def test_a_mirror_image_is_a_different_design():
    lopsided = shift(["1100", "0100", "0111"], down=1, height=8)
    assert design_key(mirror(lopsided)) != design_key(lopsided)
    # A symmetric figure is its own mirror image, so it stays the same design.
    assert design_key(mirror(DUDE)) == design_key(DUDE)


def test_one_pixel_is_a_different_design():
    hat = list(DUDE)
    hat[0] = "00111000"
    assert design_key(hat) != design_key(DUDE)
    assert pixel_distance(normalize(hat), normalize(DUDE)) == 1


def test_pixel_distance_allows_a_one_pixel_shift():
    a = normalize(["1110", "1000", "1110"])
    b = normalize(["1110", "1000", "1111"])   # one pixel wider on one row
    assert pixel_distance(a, b) == 1
    assert pixel_distance(normalize(DUDE), normalize(["1" * 8] * 8)) > catalog.NEAR_PIXELS


# ---------------------------------------------------------------- fixtures

def write_job(root, name, *, model, variant, designs, task="design1", run_code=None,
              grader="grade_reply"):
    """A job folder as case0 writes it: config.json, attempts.jsonl and, per
    sample, attempt-1/design.json. designs is a list of (rows, ok, name, note)."""
    job = root / name
    job.mkdir(parents=True)
    (job / "config.json").write_text(json.dumps(
        {"model": model, "task": task, "variant": variant, "mode": "one-shot",
         "grader": grader, "run_code": run_code, "samples": len(designs)}))
    lines = []
    for i, (rows, ok, nm, note) in enumerate(designs):
        folder = job / f"sample-{i:02d}" / "attempt-1"
        folder.mkdir(parents=True)
        (folder / "design.json").write_text(json.dumps({"name": nm, "note": note, "rows": rows}))
        lines.append(json.dumps({"sample": i, "attempt_no": 1, "requested_model": model,
                                 "grade": {"ok": ok, "category": "pass" if ok else "blank"}}))
    (job / "attempts.jsonl").write_text("\n".join(lines) + "\n")
    return job


@pytest.fixture
def experiment(tmp_path):
    """An experiment with jobs/ directly and one run-code folder."""
    exp = tmp_path / "exp"
    write_job(exp / "jobs", "a-crab", model="model-a", variant="crab", designs=[
        (DUDE, True, "Crab One", "first"),
        (shift(DUDE, down=1, height=10), True, "Crab Two", "same, lower"),
        (mirror(shift(["1100", "0100", "0111"], height=8)), True, "Lefty", "x"),
        (["00000000"] * 8, False, "Nothing", "blank"),
    ])
    run = exp / "20261203T2249Z-abc123"
    write_job(run / "jobs", "b-crab", model="model-b", variant="crab",
              run_code="20261203T2249Z-abc123", designs=[
                  (shift(DUDE, right=1), True, "<script>alert(1)</script>", "a & b"),
                  (shift(["1100", "0100", "0111"], height=8), True, "Righty", "y"),
              ])
    write_job(run / "jobs", "b-frog", model="model-b", variant="frog",
              run_code="20261203T2249Z-abc123", designs=[(DUDE, True, "Frog", "z")])
    write_job(exp / "jobs", "a-prog", model="model-a", variant="canonical", task="tier1",
              grader="dasm", designs=[])
    return exp


# ---------------------------------------------------------------- loading

def test_both_layouts_are_read(experiment):
    names = [j.name for j in find_job_dirs(experiment)]
    assert names == ["a-crab", "a-prog", "b-crab", "b-frog"]
    designs = load_designs(experiment)
    runs = {(d.job, d.run) for d in designs}
    assert runs == {("a-crab", None), ("b-crab", "20261203T2249Z-abc123"),
                    ("b-frog", "20261203T2249Z-abc123")}
    # A run-code folder, or one job, can be given on its own.
    assert {d.job for d in load_designs(experiment / "20261203T2249Z-abc123")} == {"b-crab",
                                                                                  "b-frog"}
    assert len(load_designs(experiment / "jobs" / "a-crab")) == 3


def test_only_passing_attempts_count_and_rows_stay_as_written(experiment):
    from collections import Counter
    skipped = Counter()
    designs = load_designs(experiment, skipped)
    assert skipped == {"failed": 1}
    lower = next(d for d in designs if d.name == "Crab Two")
    assert list(lower.rows) == shift(DUDE, down=1, height=10)
    assert lower.subject == ("design1", "crab") and lower.sample == 1


def test_grouping_merges_only_exact_matches(experiment):
    crabs = [d for d in load_designs(experiment) if d.variant == "crab"]
    groups = group_designs(crabs)
    assert [len(g) for g in groups.values()] == [3, 1, 1]   # dude x3, lefty, righty
    first = next(iter(groups.values()))
    assert {d.model for d in first} == {"model-a", "model-b"}


# ---------------------------------------------------------------- metrics

def test_diversity_counts_and_entropy():
    assert diversity(["x"] * 4) == {"samples": 4, "distinct": 1, "entropy_bits": 0.0}
    assert diversity(["a", "b", "c", "d"])["entropy_bits"] == 2.0
    # One design 40 times plus ten one-offs vs five designs ten times each.
    skewed = diversity(["a"] * 40 + [str(i) for i in range(10)])
    even = diversity([str(i % 5) for i in range(50)])
    assert skewed["distinct"] == 11 and even["distinct"] == 5
    assert skewed["entropy_bits"] < even["entropy_bits"] == round(math.log2(5), 4)


def test_catalog_json(experiment):
    designs = load_designs(experiment)
    cat = build_catalog(designs, experiment, {"failed": 1})
    assert cat["catalog_version"] == 1 and cat["skipped"] == {"failed": 1, "no_design": 0}
    crab, frog = cat["subjects"]
    assert (crab["variant"], frog["variant"]) == ("crab", "frog")
    assert crab["samples"] == 5 and crab["distinct"] == 3 and crab["shared"] == 1
    assert crab["models"]["model-a"] == {"samples": 3, "distinct": 2, "entropy_bits": 0.9183}
    top = crab["designs"][0]
    assert top["count"] == 3 and top["by_model"] == {"model-a": 2, "model-b": 1}
    assert top["rows"] == normalize(DUDE) and top["id"] == catalog.design_id(top["key"])
    assert top["names"]["model-a"] == ["Crab One", "Crab Two"]
    assert top["attempts"][0]["path"] == "jobs/a-crab/sample-00/attempt-1"
    assert top["attempts"][1]["rows"] == shift(DUDE, down=1, height=10)
    # The mirror pair is 4 pixels apart: not near neighbours at NEAR_PIXELS = 3.
    assert all(d["near"] == [] for d in crab["designs"])
    # Frog is the same bitmap as the crab dude, but subjects are catalogued apart.
    assert frog["distinct"] == 1 and frog["designs"][0]["key"] == top["key"]


def test_near_neighbours_are_grouped_but_never_merged():
    hat = list(DUDE)
    hat[0] = "00111000"
    crops = {"a": normalize(DUDE), "b": normalize(hat), "c": normalize(["1" * 8] * 8)}
    near, group = catalog.near_groups(crops)
    assert near == {"a": ["b"], "b": ["a"], "c": []}
    assert group["a"] == group["b"] != group["c"]


# ---------------------------------------------------------------- output

def test_html_escapes_model_text(experiment):
    page = render_html(build_catalog(load_designs(experiment), experiment))
    assert "<script>alert(1)</script>" not in page
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in page and "a &amp; b" in page
    assert page.count("data:image/png;base64,") == 4   # three crabs, one frog


def test_cli_writes_the_catalog_and_never_touches_attempts(experiment, tmp_path, capsys):
    before = sorted(p for p in experiment.rglob("*"))
    out = tmp_path / "out"
    assert catalog.main([str(experiment), "--out", str(out)]) == 0
    assert sorted(p.name for p in out.iterdir()) == ["catalog.json", "index.html"]
    assert sorted(p for p in experiment.rglob("*")) == before
    # Rebuilt from scratch: a stale file from an earlier catalog is gone.
    (out / "stale.png").write_bytes(b"x")
    assert catalog.main([str(experiment), "--out", str(out)]) == 0
    assert not (out / "stale.png").exists()
    # The default folder is <exp>/catalog.
    assert catalog.main([str(experiment)]) == 0
    assert (experiment / "catalog" / "catalog.json").exists()
    assert "crab: 3 distinct of 5" in capsys.readouterr().out


def test_cli_refuses_an_output_folder_it_does_not_own(experiment, tmp_path):
    other = tmp_path / "notes"
    other.mkdir()
    (other / "keep.txt").write_text("mine")
    with pytest.raises(SystemExit):
        catalog.main([str(experiment), "--out", str(other)])
    assert (other / "keep.txt").exists()
    with pytest.raises(SystemExit):
        catalog.main([str(experiment), "--out", str(experiment / "jobs" / "a-crab" / "c")])


# ---------------------------------------------------------------- several folders

@pytest.fixture
def topup(tmp_path):
    """A second experiment that adds samples for model-a, as a top-up run does."""
    exp = tmp_path / "topup"
    write_job(exp / "jobs", "a-crab", model="model-a", variant="crab",
              designs=[(DUDE, True, "Crab Again", "more")])
    return exp


def test_several_folders_are_read_as_one_set(experiment, topup):
    both = load_designs([experiment, topup])
    assert len(both) == len(load_designs(experiment)) + 1
    assert [j.name for j in find_job_dirs([experiment, topup])][-1] == "a-crab"
    crabs = build_catalog(both, [experiment, topup])["subjects"][0]
    # model-a's sprites from both folders count as one author.
    assert crabs["models"]["model-a"]["samples"] == 4


def test_a_job_folder_reached_twice_is_refused(experiment):
    with pytest.raises(ValueError, match="under both"):
        load_designs([experiment, experiment / "jobs" / "a-crab"])


def test_several_folders_record_each_and_paths_from_their_parent(experiment, topup):
    cat = build_catalog(load_designs([experiment, topup]), [experiment, topup])
    assert cat["source"] == str(experiment.parent.resolve())
    assert cat["sources"] == [str(experiment.resolve()), str(topup.resolve())]
    paths = {a["path"] for s in cat["subjects"] for d in s["designs"] for a in d["attempts"]}
    assert "topup/jobs/a-crab/sample-00/attempt-1" in paths
    assert "exp/jobs/a-crab/sample-00/attempt-1" in paths
    # One folder: unchanged, paths relative to it.
    one = build_catalog(load_designs(experiment), experiment)
    assert one["source"] == str(experiment) and one["sources"] == [str(experiment.resolve())]
    assert "jobs/a-crab/sample-00/attempt-1" in {
        a["path"] for s in one["subjects"] for d in s["designs"] for a in d["attempts"]}


def test_sources_inside_the_checkout_are_named_from_its_root(monkeypatch, tmp_path):
    monkeypatch.setattr(catalog, "ROOT", tmp_path.resolve())
    (tmp_path / "experiments" / "e").mkdir(parents=True)
    monkeypatch.chdir(tmp_path / "experiments")
    assert catalog.source_names([Path("e"), tmp_path / "experiments" / "e", Path("/")]) \
        == ["experiments/e", "experiments/e", "/"]


def test_cli_reads_several_folders_and_needs_out(experiment, topup, tmp_path, capsys):
    with pytest.raises(SystemExit):
        catalog.main([str(experiment), str(topup)])
    assert "--out is required" in capsys.readouterr().err
    with pytest.raises(SystemExit):
        catalog.main([str(experiment), str(experiment), "--out", str(tmp_path / "out")])
    assert "under both" in capsys.readouterr().err
    out = tmp_path / "out"
    assert catalog.main([str(experiment), str(topup), "--out", str(out)]) == 0
    assert "crab: 3 distinct of 6" in capsys.readouterr().out
    assert str(topup) in (out / "index.html").read_text()
    with pytest.raises(SystemExit):   # inside the second folder's job
        catalog.main([str(experiment), str(topup), "--out", str(topup / "jobs" / "a-crab" / "c")])


# ---------------------------------------------------------------- game characters

def write_game_job(root, run, job, model, character, variant="idea0-s0", attempts=1,
                   prompt=None):
    """A full-game job folder (as case0 and the demo write it) whose first
    attempt declares `character`; later attempts give no character, as a
    retry's reply usually doesn't."""
    d = root / job
    d.mkdir(parents=True)
    (d / "config.json").write_text(json.dumps(
        {"model": model, "task": "design3", "variant": variant, "run_code": run,
         "prompt": prompt or f"Make a game ({variant})"}))
    for n in range(1, attempts + 1):
        a = d / "sample-00" / f"attempt-{n}"
        a.mkdir(parents=True)
        game = {"name": "G", "manual": "M", "character": character if n == 1 else None}
        (a / "game.json").write_text(json.dumps(game))
    return d


def test_a_demo_run_is_read_once_from_the_archive(tmp_path):
    run = tmp_path / "demo-1"
    write_game_job(run / "live" / "pod", "demo-1", "j1", "anthropic/claude-haiku-5.5", DUDE)
    archived = write_game_job(run / "agents" / "pod" / "jobs", "demo-1", "j1",
                              "anthropic/claude-haiku-5.5", DUDE, attempts=2)
    write_game_job(run / "live" / "pod", "demo-1", "j2", "openai/gpt-6.2-sol", DUDE)
    ds = catalog.load_game_characters([run])
    assert sorted(d.job for d in ds) == ["j1", "j2"]
    j1 = next(d for d in ds if d.job == "j1")
    assert archived in j1.path.parents and j1.rows == tuple(DUDE)
    assert (j1.model, j1.task, j1.variant, j1.run) == (
        "anthropic/claude-haiku-5.5", "design3", "idea0-s0", "demo-1")


def test_jobs_of_the_same_name_in_two_runs_are_both_read(tmp_path):
    for run in ("demo-1", "demo-2"):
        write_game_job(tmp_path / run / "live" / "pod", run, "j1", "m", DUDE)
    assert len(catalog.load_game_characters([tmp_path / "demo-1", tmp_path / "demo-2"])) == 2


def test_missing_and_refused_characters_are_counted(tmp_path):
    from collections import Counter
    write_game_job(tmp_path, "r", "none", "m", None)
    write_game_job(tmp_path, "r", "narrow", "m", ["0110"] * 8)
    write_game_job(tmp_path, "r", "short", "m", DUDE[:4])
    write_game_job(tmp_path, "r", "ok", "m", DUDE)
    skipped = Counter()
    ds = catalog.load_game_characters([tmp_path], skipped)
    assert [d.job for d in ds] == ["ok"]
    assert skipped == Counter(no_character=1, refused=2)


def test_design_jobs_are_not_game_jobs(tmp_path):
    from collections import Counter
    write_job(tmp_path / "jobs", "a-crab", model="m", variant="crab",
              designs=[(DUDE, True, "n", "x")])
    skipped = Counter()
    assert catalog.load_game_characters([tmp_path], skipped) == [] and not skipped


def test_only_full_game_jobs_are_read_for_characters(tmp_path):
    """A design job that drew nothing, and another task's job, have no
    design.json and no game.json; neither is read as a game. A game job
    whose requests all failed is, so its sample counts as no character."""
    from collections import Counter
    for job, task in (("design-empty", "design1"), ("asm", "t1"), ("game-failed", "design3")):
        d = tmp_path / job
        (d / "sample-00" / "attempt-1").mkdir(parents=True)
        (d / "config.json").write_text(json.dumps({"task": task, "variant": "v", "model": "m",
                                                   "run_code": "r", "prompt": "p"}))
    skipped = Counter()
    assert catalog.load_game_characters([tmp_path], skipped) == []
    assert skipped == Counter({"no_character": 1})


def test_characters_of_one_prompt_share_a_group_across_runs(tmp_path):
    for run in ("demo-1", "demo-2"):
        for job, prompt in (("j1", "a bee game"), ("j2", "a bee game"), ("j3", "a frog game")):
            write_game_job(tmp_path / run / "live" / "pod", run, job, "m", DUDE, prompt=prompt)
    ds = catalog.load_game_characters([tmp_path / "demo-1", tmp_path / "demo-2"])
    group = {(d.run, d.job): d.fold_group for d in ds}
    assert group["demo-1", "j1"] == group["demo-1", "j2"] != group["demo-1", "j3"]
    assert group["demo-1", "j1"] == group["demo-2", "j1"]   # the same idea in another run
