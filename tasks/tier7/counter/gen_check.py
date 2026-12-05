"""Writes check.toml for tasks/tier7/counter from the font in prompt.txt.

    python tasks/tier7/counter/gen_check.py

The check has one image property per number, 00 to 99, each checked only on
the frames that show it. tests/test_tier7.py checks that the committed
check.toml is what this script writes, so edit this script, not check.toml.
"""

from pathlib import Path

HERE = Path(__file__).resolve().parent
FRAMES = 120            # every number, and the wrap from 99 to 00
WHITE = 0x0E
TENS_PIXEL, ONES_PIXEL = 8, 12  # playfield pixels (4 clocks): x = 32 and x = 48
TOP, CELL_LINES = 4, 4          # the digits' first picture line, and each cell's height

HEAD = '''# This file checks for a stable NTSC frame showing a two-digit number that counts frames.
# Written by gen_check.py from the font in prompt.txt; edit that, not this file.
# To run it on the reference:
#   cd tasks/tier7/counter && dasm reference.asm -f3 -I../../../vendor/atari2600 -obuild/reference.bin
#   racer-check check.toml

rom = "build/reference.bin"

[run]
frames = {frames}
skip_frames = 1
zero = true
random_seeds = 100

[[property]]
kind = "frame_length"
lines = 262

# Graded: sync starts on line 0 and lasts 2-4 lines.
[[property]]
name = "vsync_span"
kind = "signal_span"
signal = "sync"
first_line = 0
min_clocks = 456
max_clocks = 912

# Not graded (see check.py): sync for exactly 3 lines from the start of line 0.
[[property]]
name = "vsync"
kind = "signal_on_lines"
signal = "sync"
first_line = 0
lines = 3

[[property]]
name = "blanking"
kind = "blank_outside"
lines = [40, 232]
allow_colors = [0x00]

# The images: on frame f, counted from 0 (racer's frame f + 1), the number f mod 100.
# Each is picture lines 0-3 black, the digits' 5 rows of 4 lines, then black;
# each row as runs of [color, clocks]. Glyphs from game-6c's font.
'''


def font(prompt: str) -> list[list[str]]:
    """The prompt's ten glyphs, each 5 rows of 3 cells ("#" or "."): the 5
    lines after the line that numbers the digits 0 to 9."""
    lines = prompt.splitlines()
    i = next(n for n, l in enumerate(lines) if l.split() == [str(d) for d in range(10)])
    rows = [l.split() for l in lines[i + 1:i + 6]]
    return [[row[d] for row in rows] for d in range(10)]


def runs(cells: list[int]) -> str:
    """One line's 40 playfield pixels as runs of [color, clocks]."""
    out: list[list[int]] = []
    for c in cells:
        if out and out[-1][0] == c:
            out[-1][1] += 4
        else:
            out.append([c, 4])
    return ", ".join(f"[0x{c:02x}, {n}]" for c, n in out)


def image(n: int, glyphs: list[list[str]]) -> str:
    rows = [f"    {{ lines = {TOP}, runs = [[0x00, 160]] }},"]
    for r in range(5):
        cells = [0] * 40
        for glyph, x in ((glyphs[n // 10], TENS_PIXEL), (glyphs[n % 10], ONES_PIXEL)):
            for c in range(3):
                if glyph[r][c] == "#":
                    cells[x + c] = WHITE
        rows.append(f"    {{ lines = {CELL_LINES}, runs = [{runs(cells)}] }},")
    rows.append(f"    {{ lines = {192 - TOP - 5 * CELL_LINES}, runs = [[0x00, 160]] }},")
    frames = [[f + 1, f + 2] for f in range(n, FRAMES, 100)]
    body = "\n".join(rows)
    return (f'\n[[property]]\nname = "number_{n:02d}"\nkind = "image"\nlines = [40, 232]\n'
            f"clocks = [68, 228]\nrows = [\n{body}\n]\non_frames = {frames}\n")


def render() -> str:
    glyphs = font((HERE / "prompt.txt").read_text())
    return HEAD.format(frames=FRAMES) + "".join(image(n, glyphs) for n in range(100))


if __name__ == "__main__":
    (HERE / "check.toml").write_text(render())
