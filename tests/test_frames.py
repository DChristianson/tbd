"""The frame renderer (tbd.eval.frames) and its palettes (tbd.eval.palette).

The first tests draw made-up frames and need no tools. The rest assemble
reference and broken programs and run racer-check, so they skip when it or
DASM isn't installed.
"""

import shutil
import struct
import tomllib
import zlib
from pathlib import Path

import pytest

from tbd.eval import frames
from tbd.eval.frames import MAGENTA, apng, draw, frames_toml, marks, picture_lines, png
from tbd.eval.palette import NTSC, PAL, rgb
from tbd.paths import RACER_CHECK

needs_tools = pytest.mark.skipif(
    not RACER_CHECK.exists() or shutil.which("dasm") is None,
    reason="racer-check not built or dasm not installed (docs/building.md)")


def decode(data: bytes) -> list[list[tuple[int, int, int]]]:
    """The pixels of an 8-bit RGB PNG with one IDAT and filter 0, as written here."""
    assert data.startswith(b"\x89PNG\r\n\x1a\n")
    chunks, i = {}, 8
    while i < len(data):
        n = struct.unpack(">I", data[i:i + 4])[0]
        chunks.setdefault(data[i + 4:i + 8], data[i + 8:i + 8 + n])
        i += 12 + n
    w, h = struct.unpack(">II", chunks[b"IHDR"][:8])
    raw = zlib.decompress(chunks[b"IDAT"])
    stride = 3 * w + 1
    assert len(raw) == stride * h
    return [[tuple(raw[y * stride + 1 + 3 * x:y * stride + 4 + 3 * x]) for x in range(w)]
            for y in range(h)]


def frame(number=2, lines=262, picture=(40, 232), color=0x42):
    """A made-up frame: `color` on every visible clock of `picture`, blank elsewhere."""
    return {"number": number, "lines": [
        [[0, 68, "blank"], [68, 160, color]] if picture[0] <= y < picture[1]
        else [[0, 228, "sync" if y < 3 else "blank"]] for y in range(lines)]}


CHECK = """rom = "build/reference.bin"

[run]
frames = 100
skip_frames = 1
zero = true
random_seeds = 100

[[input]]
from = 3
joystick0 = ["right"]

[[property]]
name = "blanking"
kind = "blank_outside"
lines = [40, 232]

[[property]]
name = "background"
kind = "constant_output"
lines = [40, 232]
clocks = [68, 228]
color = 0x42

[[property]]
name = "rock"
kind = "object"
lines = [40, 232]
rows = [0x3c]
color = 0x1e
positions = [[0, 0]]
shown = 1
frames = 2
"""


# ---------------------------------------------------------------- palettes

def test_palettes_have_an_entry_for_every_color_value():
    assert len(NTSC) == len(PAL) == 128
    assert rgb(0x00) == (0, 0, 0)
    assert rgb(0x0E) == rgb(0x0F)  # the TIA ignores the lowest bit


def test_ntsc_42_is_red_and_pal_puts_red_at_62():
    r, g, b = rgb(0x42)
    assert r > 2 * g and r > 2 * b
    r, g, b = rgb(0x62, PAL)
    assert r > 2 * g and r > b


# ---------------------------------------------------------------- simulating

def test_frames_toml_edits_only_the_run_table():
    text = frames_toml(CHECK, 30, "/abs/prog.bin")
    t = tomllib.loads(text)
    assert t["rom"] == "/abs/prog.bin"
    assert t["run"] == {"frames": 30, "zero": True, "random_seeds": 0, "skip_frames": 1}
    assert t["input"] == [{"from": 3, "joystick0": ["right"]}]
    assert t["property"][2]["frames"] == 2  # the object's own `frames`


# ---------------------------------------------------------------- drawing

def test_draw_shows_the_visible_clocks_in_the_palette():
    rows = draw(frame(), NTSC)
    assert len(rows) == 262 and len(rows[0]) == 160
    assert rows[100][0] == rows[100][159] == rgb(0x42)
    assert rows[0][0] == rows[39][0] == rows[232][0] == (0, 0, 0)


def test_png_is_two_pixels_per_clock_and_one_per_line():
    px = decode(png(draw(frame(), NTSC)))
    assert (len(px[0]), len(px)) == (320, 262)
    assert px[100][0] == px[100][1] == rgb(0x42)
    cropped = decode(png(draw(frame(), NTSC), crop=(40, 232)))
    assert len(cropped) == 192 and cropped[0][0] == rgb(0x42)


def test_draw_pads_short_frames_to_height():
    assert len(draw(frame(lines=200), NTSC, height=262)) == 262


def test_overlay_shades_outside_the_picture_and_marks_in_magenta():
    rows = draw(frame(), NTSC, picture=(40, 232), marked={(100, 70)})
    assert rows[0][0] != (0, 0, 0)          # shaded
    assert rows[100][0] == rgb(0x42)        # inside, unchanged
    assert rows[100][2] == MAGENTA          # clock 70 is visible clock 2


def test_picture_lines_prefers_blank_outside():
    assert picture_lines(CHECK) == (40, 232)
    assert picture_lines('[run]\n[[property]]\nkind = "image"\nlines = [50, 60]\n'
                         '[[property]]\nkind = "frame_length"\nlines = 262\n') == (50, 60)
    assert picture_lines("[run]\n") is None


def test_marks_every_clock_of_a_failed_color_rule():
    f = frame(picture=(39, 232))  # starts a line early, and line 100 is the wrong red
    f["lines"][100] = [[0, 68, "blank"], [68, 10, 0x44], [78, 150, 0x42]]
    m = marks(f, CHECK, None, ["background", "blanking"])
    assert {(39, x) for x in range(68, 228)} <= m      # blanking
    assert {(100, x) for x in range(68, 78)} <= m      # background
    assert len(m) == 160 + 10
    assert marks(f, CHECK, None, ["blanking"]) == {(39, x) for x in range(68, 228)}
    assert marks(f, CHECK, None, []) == set()


def test_marks_image_and_output_colors_clock_by_clock():
    check = ('[run]\n[[property]]\nname = "image"\nkind = "image"\nlines = [40, 42]\n'
             'clocks = [68, 228]\nrows = [{ lines = 2, runs = [[0x42, 80], [0x00, 80]] }]\n'
             '[[property]]\nname = "bands"\nkind = "output_colors"\nlines = [40, 42]\n'
             'clocks = [68, 228]\ncolors = [0x42, 0x10]\n')
    f = frame()
    assert marks(f, check, None, ["image"]) == {(y, x) for y in (40, 41) for x in range(148, 228)}
    assert marks(f, check, None, ["bands"]) == {(41, x) for x in range(68, 228)}


def test_other_kinds_mark_the_run_of_the_reported_failure_on_its_frame():
    f = frame()
    f["lines"][50] = [[0, 68, "blank"], [68, 20, 0x42], [88, 140, 0x1e]]
    report = {"unexpected": [{"power_on": "zero", "failures": [
        {"property": "rock", "frame": 2, "line": 50, "clock": 90}]}]}
    assert marks(f, CHECK, report, ["rock"]) == {(50, x) for x in range(88, 228)}
    assert marks({**f, "number": 3}, CHECK, report, ["rock"]) == set()


def test_apng_holds_repeated_frames_and_numbers_its_chunks():
    red, blue = draw(frame(), NTSC), draw(frame(color=0x84), NTSC)
    data = apng([red, red, red, blue], fps=60)
    assert data.startswith(b"\x89PNG\r\n\x1a\n")
    chunks, i = [], 8
    while i < len(data):
        n = struct.unpack(">I", data[i:i + 4])[0]
        kind, body = data[i + 4:i + 8], data[i + 8:i + 8 + n]
        assert struct.unpack(">I", data[i + 8 + n:i + 12 + n])[0] == zlib.crc32(kind + body)
        chunks.append((kind, body))
        i += 12 + n
    kinds = [k for k, _ in chunks]
    assert kinds == [b"IHDR", b"acTL", b"fcTL", b"IDAT", b"fcTL", b"fdAT", b"IEND"]
    assert struct.unpack(">II", chunks[1][1]) == (2, 0)  # two stored frames, loop forever
    fctl = [struct.unpack(">IIIIIHHBB", b) for k, b in chunks if k == b"fcTL"]
    assert [(c[0], c[5], c[6]) for c in fctl] == [(0, 3, 60), (1, 1, 60)]
    assert struct.unpack(">I", chunks[5][1][:4])[0] == 2
    # The first frame is an ordinary PNG for viewers without APNG support.
    assert decode(data)[100][0] == rgb(0x42)


# ---------------------------------------------------------------- with racer-check

@needs_tools
def test_tier1_reference_is_a_red_screen(tmp_path):
    out = frames.render(frames.from_variant("tier1/canonical", None, tmp_path, False),
                        tmp_path / "out", [], 0, overlay=False)
    assert [p.name for p in out] == ["frame-002.png"]
    px = decode(out[0].read_bytes())
    assert len(px) == 262
    red, black = rgb(0x42), (0, 0, 0)
    assert all(set(row) == {red if 40 <= y < 232 else black} for y, row in enumerate(px))


@needs_tools
def test_late_write_is_marked_where_the_old_color_shows(tmp_path):
    """tier1/sweep's broken late-write.asm writes COLUBK at clock 75, so each
    picture line shows the previous line's color on clocks 68-74."""
    src = frames.from_variant("tier1/sweep", Path("broken/late-write.asm"), tmp_path, True)
    assert src.failed == ["sweep"]
    out = frames.render(src, tmp_path / "out", [], 0, overlay=True)
    px = decode(out[0].read_bytes())
    for y in range(41, 232):  # line 40 follows a black line, so it shows no old color
        assert set(px[y][:14]) == {MAGENTA}, y   # clocks 68-74
        assert MAGENTA not in px[y][14:], y
    assert px[0][0] != (0, 0, 0)                  # shaded: outside the picture


@needs_tools
def test_cli_writes_pngs_and_an_apng(tmp_path, capsys):
    assert frames.main(["tier1/pal", "--out", str(tmp_path), "--frame", "3",
                        "--apng", "4"]) == 0
    assert sorted(p.name for p in tmp_path.iterdir()) == ["frame-003.png", "frames.apng"]
    px = decode((tmp_path / "frame-003.png").read_bytes())
    assert len(px) == 312
    assert px[150][0] == rgb(0x62, PAL)          # auto: a 312-line frame is PAL
