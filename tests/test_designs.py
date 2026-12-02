"""Design replies (tbd.eval.designs) and case0's design branch: parsing NAME /
NOTE / ROWS, each failure category, the files written, and the PNG."""

import json
import struct
import zlib
from argparse import Namespace

from tbd.eval import case0, tasks
from tbd.eval.designs import grade_sprite_reply, parse_sprite, sprite_png

ROWS = ["00011000", "00111100", "00011000", "01111110",
        "00011000", "00111100", "00100100", "01100110"]
REPLY = "NAME: Little Guy\nNOTE: A simple figure.\nROWS:\n" + "\n".join(ROWS) + "\n"


def grade(text, tmp_path):
    return grade_sprite_reply(text, tmp_path)


def test_well_formed_reply_passes_and_writes_its_files(tmp_path):
    g = grade(REPLY, tmp_path)
    assert g.ok and g.category == "pass"
    design = json.loads((tmp_path / "design.json").read_text())
    assert design["name"] == "Little Guy" and design["rows"] == ROWS and design["ok"]
    assert (tmp_path / "design.png").read_bytes().startswith(b"\x89PNG")


def test_rows_in_a_code_fence_after_thinking_and_before_prose(tmp_path):
    text = ("<think>NAME: wrong\nROWS:\n11111111</think>\n**NAME:** Little Guy\n"
            "NOTE: A simple figure.\nROWS:\n```\n" + "\n".join(ROWS) + "\n```\nHope you like it!")
    sprite, problem = parse_sprite(text)
    assert problem is None and sprite.name == "Little Guy" and sprite.rows == ROWS
    assert grade(text, tmp_path).ok


def test_prose_after_the_rows_ends_them(tmp_path):
    sprite, _ = parse_sprite(REPLY + "This is a person.\n10101010\n")
    assert sprite.rows == ROWS


def test_wrong_width_names_the_row(tmp_path):
    text = REPLY.replace("01111110", "011111100")
    g = grade(text, tmp_path)
    assert g.category == "wrong_width" and "row 4" in g.detail
    assert json.loads((tmp_path / "design.json").read_text())["category"] == "wrong_width"
    assert not (tmp_path / "design.png").exists()


def test_spaced_out_row_is_the_wrong_width(tmp_path):
    assert grade(REPLY.replace("00111100", "0 0 1 1 1 1 0 0", 1), tmp_path).category == "wrong_width"


def test_height_limits(tmp_path):
    short = "NAME: a b\nNOTE: c.\nROWS:\n" + "\n".join(ROWS[:7])
    tall = "NAME: a b\nNOTE: c.\nROWS:\n" + "\n".join(ROWS * 3)
    assert grade(short, tmp_path / "s").category == "height_out_of_range"
    assert grade(tall, tmp_path / "t").category == "height_out_of_range"


def test_blank_sprite(tmp_path):
    assert grade("NAME: a b\nNOTE: c.\nROWS:\n" + "00000000\n" * 8, tmp_path).category == "blank"


def test_missing_fields_are_malformed(tmp_path):
    for i, text in enumerate((REPLY.replace("NAME: Little Guy\n", ""), REPLY.replace("ROWS:\n", ""),
                              REPLY.replace("Little Guy", ""), "I can't draw that.")):
        g = grade(text, tmp_path / str(i))
        assert g.category == "malformed", text
    # Rows found despite a missing field are kept for inspection; none, no file.
    assert (tmp_path / "0" / "design.json").exists()
    assert not (tmp_path / "1" / "design.json").exists()
    assert not (tmp_path / "3" / "design.json").exists()


def test_png_is_valid_and_scaled():
    png = sprite_png(ROWS, scale=4, margin=1)
    assert png[:8] == b"\x89PNG\r\n\x1a\n"
    width, height = struct.unpack(">II", png[16:24])
    assert (width, height) == ((8 + 2) * 4, (8 + 2) * 4)
    idat_len = struct.unpack(">I", png[33:37])[0]
    raw = zlib.decompress(png[41:41 + idat_len])
    assert len(raw) == height * (1 + width * 3)
    # Row 1 of the sprite (image row margin*scale), column 3 is set: dark.
    line = raw[(4) * (1 + width * 3) + 1:]
    assert line[(1 + 3) * 4 * 3] < 100 and line[0] > 200


def _design_args():
    spec = tasks.load("t6", "canonical")
    return Namespace(seed=1, mode="one-shot", retries=0, spec=spec, selected_facts=[],
                     fact_ids=[], provider="ollama", model="stub", random_seeds=None,
                     fix_syntax="off")


class _Log:
    def __init__(self):
        self.lines = []

    def write(self, s):
        self.lines.append(s)

    def flush(self):
        pass


def test_case0_grades_a_design_reply_without_assembling(tmp_path, monkeypatch):
    monkeypatch.setattr(case0, "chat", lambda *a: {"message": {"content": REPLY},
                                                   "done_reason": "stop"})
    result = case0.run_job(_design_args(), 0, tmp_path, _Log())
    assert result["passed"] and result["first_category"] == "pass"
    attempt = tmp_path / "sample-00" / "attempt-1"
    record = json.loads((attempt / "attempt.json").read_text())
    assert record["code"] is None and record["assemble"] is None
    assert (attempt / "design.json").exists() and not (attempt / "prog.asm").exists()


def test_case0_cut_off_design_reply_is_truncated(tmp_path, monkeypatch):
    monkeypatch.setattr(case0, "chat", lambda *a: {"message": {"content": "NAME: a b\nNOTE:"},
                                                   "done_reason": "length"})
    result = case0.run_job(_design_args(), 0, tmp_path, _Log())
    assert result["first_category"] == "truncated"


def test_design_feedback_is_about_the_format():
    from tbd.eval.grading import Grade
    msg = case0.feedback(None, Grade(False, "wrong_width", detail="row 4 is '0'"), design=True)
    assert "row 4" in msg and "asm" not in msg and "assembl" not in msg
