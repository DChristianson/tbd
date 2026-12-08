"""A trained authorship classifier applied to game characters
(tbd.eval.authormodel): reading the characters, names, scoring and the CLI."""

import json
import random

import pytest

from tbd.eval import authormodel
from tbd.eval.authormodel import (binomial_p, canonical_name, check, load_game_characters,
                                  wilson)
from tests.test_authorship import BOTTOM_HEAVY, LEFT, TOP_HEAVY, design, needs_study, noisy


def test_canonical_name_agrees_across_providers():
    assert canonical_name("anthropic/claude-haiku-5.5") == "claude-haiku-5-5"
    assert canonical_name("claude-haiku-5-5") == "claude-haiku-5-5"
    assert canonical_name("openai/gpt-6.2-sol") == canonical_name("gpt-6-2-sol")


def test_wilson_and_binomial():
    lo, hi = wilson(50, 100)
    assert lo < 0.5 < hi and round(lo + hi, 3) == 1.0
    assert binomial_p(0, 10, 0.5) == 1.0
    assert binomial_p(10, 10, 0.5) == pytest.approx(0.5 ** 10, abs=1e-6)


# ---------------------------------------------------------------- game characters

GOOD = ["00011000", "00111100", "01111110", "11111111",
        "00111100", "00100100", "00100100", "01100110"]


def write_game_job(root, run, job, model, character, variant="idea0-s0", attempts=1):
    d = root / job
    d.mkdir(parents=True)
    (d / "config.json").write_text(json.dumps(
        {"model": model, "task": "design3", "variant": variant, "run_code": run}))
    for n in range(1, attempts + 1):
        a = d / "sample-00" / f"attempt-{n}"
        a.mkdir(parents=True)
        # A retry's reply usually holds only the program: the character comes
        # from the first attempt.
        game = {"name": "G", "manual": "M", "character": character if n == 1 else None}
        (a / "game.json").write_text(json.dumps(game))
    return d


def test_a_demo_run_is_read_once_from_the_archive(tmp_path):
    run = tmp_path / "demo-1"
    write_game_job(run / "live" / "pod", "demo-1", "j1", "anthropic/claude-haiku-5.5", GOOD)
    archived = write_game_job(run / "agents" / "pod" / "jobs", "demo-1", "j1",
                              "anthropic/claude-haiku-5.5", GOOD, attempts=2)
    write_game_job(run / "live" / "pod", "demo-1", "j2", "openai/gpt-6.2-sol", GOOD)
    ds = load_game_characters([run])
    assert sorted(d.job for d in ds) == ["j1", "j2"]
    j1 = next(d for d in ds if d.job == "j1")
    assert archived in j1.path.parents and j1.rows == tuple(GOOD)


def test_jobs_of_the_same_name_in_two_runs_are_both_read(tmp_path):
    for run in ("demo-1", "demo-2"):
        write_game_job(tmp_path / run / "live" / "pod", run, "j1", "m", GOOD)
    assert len(load_game_characters([tmp_path / "demo-1", tmp_path / "demo-2"])) == 2


def test_missing_and_refused_characters_are_counted(tmp_path):
    write_game_job(tmp_path, "r", "none", "m", None)
    write_game_job(tmp_path, "r", "narrow", "m", ["0110"] * 8)
    write_game_job(tmp_path, "r", "short", "m", GOOD[:4])
    write_game_job(tmp_path, "r", "ok", "m", GOOD)
    from collections import Counter
    skipped = Counter()
    ds = load_game_characters([tmp_path], skipped)
    assert [d.job for d in ds] == ["ok"]
    assert skipped == Counter(no_character=1, refused=2)


# ---------------------------------------------------------------- check

def styled(styles, n, seed, variant):
    rng = random.Random(seed)
    return [design(model, noisy(rng, style), variant=variant, sample=i)
            for model, style in styles.items() for i in range(n)]


@needs_study
def test_a_style_that_carries_over_beats_chance():
    train = styled({"claude-a-5-5": TOP_HEAVY, "b": BOTTOM_HEAVY}, 40, 1, "crab")
    test = styled({"anthropic/claude-a-5.5": TOP_HEAVY, "x/b": BOTTOM_HEAVY}, 20, 2, "idea0-s0")
    r = check(train, test)
    run = r["runs"][0]
    assert run["authors"] == ["b", "claude-a-5-5"]
    assert run["accuracy"] > 0.9 and run["p_value"] < 0.001
    assert sum(map(sum, run["confusion"]["matrix"])) == 40


@needs_study
def test_training_is_restricted_to_the_authors_tested():
    train = styled({"a": TOP_HEAVY, "b": BOTTOM_HEAVY, "c": LEFT}, 30, 1, "crab")
    test = styled({"a": TOP_HEAVY, "b": BOTTOM_HEAVY}, 20, 2, "idea0-s0") \
        + styled({"c": LEFT}, 3, 3, "idea0-s0")
    r = check(train, test, min_per_author=10)
    assert r["excluded"] == {"c": 3}
    assert r["train"]["by_author"] == {"a": 30, "b": 30}
    assert r["runs"][0]["authors"] == ["a", "b"] and r["runs"][0]["samples"] == 40


def test_one_author_left_is_no_score():
    train = styled({"a": TOP_HEAVY, "b": BOTTOM_HEAVY}, 10, 1, "crab")
    test = styled({"a": TOP_HEAVY}, 20, 2, "idea0-s0")
    r = check(train, test)
    assert r["runs"] == [] and "at least 2" in r["reason"]


# ---------------------------------------------------------------- CLI

@needs_study
def test_cli_writes_check_json(tmp_path, monkeypatch, capsys):
    train = styled({"a": TOP_HEAVY, "b": BOTTOM_HEAVY}, 30, 1, "crab")
    monkeypatch.setattr(authormodel, "load_designs", lambda sources: train)
    run = tmp_path / "demo-1"
    rng = random.Random(5)
    for i in range(12):
        for model, style in (("x/a", TOP_HEAVY), ("x/b", BOTTOM_HEAVY)):
            write_game_job(run / "live" / "pod", "demo-1", f"{model[2:]}-{i}", model,
                           noisy(rng, style))
    (tmp_path / "design").mkdir()
    out = tmp_path / "out"
    assert authormodel.main(["check", "--train", str(tmp_path / "design"), "--test", str(run),
                             "--normalized", "--out", str(out)]) == 0
    result = json.loads((out / "check.json").read_text())
    assert [r["features"] for r in result["runs"]] == ["as_written", "normalized"]
    assert result["runs"][0]["samples"] == 24
    assert "accuracy" in capsys.readouterr().out


def test_cli_refuses_to_overwrite_a_folder_it_did_not_write(tmp_path):
    (tmp_path / "out").mkdir()
    (tmp_path / "out" / "keep.txt").write_text("x")
    with pytest.raises(SystemExit):
        authormodel.main(["check", "--train", str(tmp_path), "--test", str(tmp_path),
                          "--out", str(tmp_path / "out")])
