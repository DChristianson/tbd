"""Full-game tasks (tbd.eval.games, tasks/design3/): reading the name, manual,
character and foe out of a reply, the files saved beside an attempt, and the
prompt template."""

import json

import pytest

from tbd.eval import games, tasks
from tbd.eval.grading import assemble_program
from tbd.paths import RACER_CHECK, TASKS

needs_racer = pytest.mark.skipif(not RACER_CHECK.exists(), reason="racer-check not built")

ROWS = ["00111100", "01111110", "11011011", "11111111", "01111110", "00100100", "01000010",
        "10000001"]
REPLY = """NAME: Hop Lane
MANUAL:
Guide the frog across the road.
Push the joystick to hop. A car ends the game.
CHARACTER:
{rows}
```asm
; NAME: not this one
    processor 6502
```
""".format(rows="\n".join(ROWS))


def test_parse_reply():
    game = games.parse_game(REPLY)
    assert game.name == "Hop Lane"
    assert game.manual == ("Guide the frog across the road.\n"
                           "Push the joystick to hop. A car ends the game.")
    assert game.character == ROWS


def test_parse_markdown_and_fenced_rows():
    text = ("<think>NAME: wrong</think>\n**NAME:** \"Rock Run\"\n\n## MANUAL:\nDodge rocks.\n\n"
            "**CHARACTER:**\n```\n" + "\n".join(ROWS) + "\n```\n\n```asm\n processor 6502\n```\n")
    game = games.parse_game(text)
    assert (game.name, game.manual, game.character) == ("Rock Run", "Dodge rocks.", ROWS)


def test_parse_program_only():
    """A retry's reply: the program and nothing else."""
    game = games.parse_game("Fixed:\n```asm\n processor 6502\n```\n")
    assert game.to_dict() == {"name": None, "manual": None, "character": None, "foe": None}


FOE = ["00011000", "00111100", "01111110", "11011011", "11111111", "00100100", "01011010",
       "10100101"]


def test_parse_the_foe():
    """The demo's template asks for a FOE: picture after the CHARACTER:."""
    text = REPLY.replace("```asm", "FOE:\n" + "\n".join(FOE) + "\n```asm")
    game = games.parse_game(text)
    assert (game.character, game.foe) == (ROWS, FOE)
    assert games.parse_game(REPLY).foe == []


def test_a_foe_line_in_a_manual_is_prose():
    """The fixed variants don't ask for a foe; a manual line that begins
    "Foe:" stays in the manual."""
    text = REPLY.replace("A car ends the game.", "A car ends the game.\nFoe: the cars.")
    game = games.parse_game(text)
    assert game.manual.endswith("A car ends the game.\nFoe: the cars.")
    assert game.character == ROWS and game.foe == []


def test_the_demo_template_asks_for_a_foe():
    prompt = games.fill_template("Make a game where a frog dodges cars.", games.FOE_TEMPLATE)
    assert prompt.startswith("Make a game where a frog dodges cars.\n")
    assert "CHARACTER:" in prompt and "FOE:" in prompt
    assert "FOE:" not in games.fill_template("x")   # the fixed variants' template doesn't


def test_template_fills_every_variant():
    """Each design3 prompt is the template with one idea sentence in it."""
    specs = [s for s in tasks.all_specs() if s.task == "design3"]
    assert {s.variant for s in specs} == {"canonical", "caveman", "robot"}
    for spec in specs:
        idea = spec.prompt.splitlines()[0]
        assert games.fill_template(idea).removesuffix("\n") == spec.prompt
        for name in ("check.toml", "check.py", "reference.asm"):
            assert ((spec.dir / name).read_text().replace(f"design3/{spec.variant}", "X")
                    == (TASKS / "design3" / "canonical" / name).read_text()
                    .replace("design3/canonical", "X")), (spec.id, name)


def test_hook_without_a_program(tmp_path):
    spec = tasks.load("design3")
    out = spec.after_attempt("NAME: Only A Name\n", tmp_path)
    # A foe is not missing: only the demo's template asks for one.
    assert out == {"missing": ["manual", "character"], "character_png": False,
                   "foe_png": False, "screenshot": False}
    assert json.loads((tmp_path / "game.json").read_text())["name"] == "Only A Name"
    assert not (tmp_path / "screenshot.png").exists()


@needs_racer
def test_hook_saves_the_game_files(tmp_path):
    spec = tasks.load("design3")
    _, failed = assemble_program(spec.reference.read_text(), tmp_path)
    assert failed is None
    out = spec.after_attempt(REPLY, tmp_path)
    assert out == {"missing": [], "character_png": True, "foe_png": False, "screenshot": True}
    for name in ("character.png", "screenshot.png"):
        assert (tmp_path / name).read_bytes().startswith(b"\x89PNG")
    # 160 clocks at 2 pixels each, and all 262 lines of the frame.
    png = (tmp_path / "screenshot.png").read_bytes()
    assert (int.from_bytes(png[16:20]), int.from_bytes(png[20:24])) == (320, 262)


def test_latest_fields(tmp_path):
    """A retry that gives only the program keeps the first attempt's fields."""
    a1, a2, a3 = (tmp_path / f"attempt-{i}" for i in (1, 2, 3))
    games.save_game_files(REPLY, a1, "")
    games.save_game_files("```asm\n processor 6502\n```", a2, "")
    games.save_game_files("NAME: Hop Lane II\n", a3, "")
    got = games.latest_fields([a1, a2, a3])
    assert got["name"] == "Hop Lane II"
    assert got["manual"].startswith("Guide the frog")
    assert got["character"] == ROWS and got["character_png"] == a1 / "character.png"
    assert got["foe"] is None and got["foe_png"] is None


def test_latest_fields_keeps_the_foe(tmp_path):
    a1, a2 = tmp_path / "attempt-1", tmp_path / "attempt-2"
    games.save_game_files(REPLY.replace("```asm", "FOE:\n" + "\n".join(FOE) + "\n```asm"), a1, "")
    games.save_game_files("```asm\n processor 6502\n```", a2, "")
    got = games.latest_fields([a1, a2])
    assert got["foe"] == FOE and got["foe_png"] == a1 / "foe.png"
    assert (a1 / "foe.png").read_bytes().startswith(b"\x89PNG")


# ---------------------------------------------------------------- sample_view, the sheet

def write_attempt(sample, n, *, reply, program=None, ok=False, category="assemble_error"):
    """An attempt folder as case0 leaves it, with the hook's files."""
    d = sample / f"attempt-{n}"
    d.mkdir(parents=True)
    spec = tasks.load("design3")
    if program:
        assert assemble_program(program, d)[1] is None
        (d / "check.toml").write_text((spec.dir / "check.toml").read_text())
    (d / "attempt.json").write_text(json.dumps(
        {"grade": {"ok": ok, "category": "pass" if ok else category, "detail": "why"}}))
    spec.after_attempt(reply, d)
    return d


def test_sample_view_states(tmp_path):
    ref = tasks.load("design3").reference.read_text()
    no_rom = tmp_path / "a" / "sample-00"
    write_attempt(no_rom, 1, reply=REPLY)
    view = games.sample_view(no_rom)
    assert (view["state"], view["category"], view["name"]) == ("no_rom", "assemble_error",
                                                               "Hop Lane")
    fails = tmp_path / "b" / "sample-00"
    write_attempt(fails, 1, reply=REPLY)
    shown = write_attempt(fails, 2, reply="```asm\n```", program=ref, category="timing")
    write_attempt(fails, 3, reply="```asm\n```")
    view = games.sample_view(fails)
    assert (view["state"], view["attempt"], view["category"]) == ("fails_check", shown, "timing")
    assert view["name"] == "Hop Lane" and view["attempts"] == 3
    passed = tmp_path / "c" / "sample-00"
    write_attempt(passed, 1, reply=REPLY, program=ref, category="timing")
    shown = write_attempt(passed, 2, reply="```asm\n```", program=ref, ok=True)
    view = games.sample_view(passed)
    assert (view["state"], view["attempt"], view["category"]) == ("passed", shown, "pass")
    assert games.sample_view(tmp_path / "none")["state"] == "no_rom"


@needs_racer
def test_sheet(tmp_path):
    from tbd.eval import gamesheet
    ref = tasks.load("design3").reference.read_text()
    exp = tmp_path / "exp"
    for model in ("maker/one", "maker/two"):
        for variant in ("caveman", "robot"):
            job = exp / "jobs" / f"{model.replace('/', '_')}-design3-{variant}-none-tool-feedback"
            job.mkdir(parents=True)
            (job / "config.json").write_text(json.dumps(
                {"model": model, "task": "design3", "variant": variant,
                 "prompt": tasks.load("design3", variant).prompt}))
            runs = (model, variant) != ("maker/two", "robot")
            write_attempt(job / "sample-00", 1, reply=REPLY, program=ref if runs else None,
                          ok=runs and variant == "caveman", category="timing")
    cells = gamesheet.load_cells(exp)
    assert [(c["model"], c["variant"], c["view"]["state"]) for c in cells] == [
        ("maker/one", "caveman", "passed"), ("maker/one", "robot", "fails_check"),
        ("maker/two", "caveman", "passed"), ("maker/two", "robot", "no_rom")]
    assert cells[0]["idea"].startswith("Make a game where a caveman")
    assert gamesheet.main([str(exp)]) == 0
    png = (exp / "games.png").read_bytes()
    assert png.startswith(b"\x89PNG")
    assert int.from_bytes(png[16:20]) == gamesheet.PAD + 2 * (gamesheet.SHOT_W + gamesheet.PAD)


def test_wrap():
    from tbd.eval.gamesheet import wrap
    assert wrap("one two three", 7, 2) == ["one two", "three"]
    assert wrap("one two three four five", 7, 2) == ["one two", "thre..."]


def test_sample_view_shows_the_last_graded_attempt_when_there_is_no_rom(tmp_path):
    """An attempt the time limit cut short has a folder but no record."""
    sample = tmp_path / "sample-00"
    first = write_attempt(sample, 1, reply=REPLY)
    (sample / "attempt-2").mkdir()
    view = games.sample_view(sample)
    assert (view["state"], view["attempt"], view["category"]) == ("no_rom", first,
                                                                  "assemble_error")
