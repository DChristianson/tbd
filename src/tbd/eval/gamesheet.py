"""One image of an experiment's games: each game's screenshot with its name
under it, a row for each game idea and a column for each model.

    python -m tbd.eval.gamesheet experiments/<exp> [--out FILE] [--sample N] [--models A,B,C]

Reads a full-game experiment (tasks/design3/, tbd.eval.games) and writes
experiments/<exp>/games.png. Each cell shows one sample of one job (sample 0
unless --sample): the screenshot of the attempt tbd.eval.games.sample_view
picks, the game's name, and its state: PASSED, RUNS BUT FAILS THE CHECK, or
NO ROM with the last attempt's failure category. The screenshot is drawn
again from the saved ROM by the grader's simulator, so the sheet needs
racer-check. A cell with no ROM is an empty square.

The image is derived: it is rebuilt on every run, and nothing under the
attempts is written. Text is drawn in a built-in 5x7 font, capitals only, so
this needs no image library.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from tbd.eval import frames, games, report
from tbd.eval.designs import png_rgb
from tbd.eval.grading import PROG_ROM

# The classic 5x7 font, ASCII 0x20-0x5A: five column bytes a glyph, bit 0 the top row.
_FONT = bytes.fromhex(
    "0000000000" "00005F0000" "0007000700" "147F147F14" "242A7F2A12" "2313086462" "3649552250"
    "0005030000" "001C224100" "0041221C00" "14083E0814" "08083E0808" "0050300000" "0808080808"
    "0060600000" "2010080402" "3E5149453E" "00427F4000" "4261514946" "2141454B31" "1814127F10"
    "2745454539" "3C4A494930" "0171090503" "3649494936" "064949291E" "0036360000" "0056360000"
    "0814224100" "1414141414" "0041221408" "0201510906" "324979413E" "7E1111117E" "7F49494936"
    "3E41414122" "7F4141221C" "7F49494941" "7F09090901" "3E4149497A" "7F0808087F" "00417F4100"
    "2040413F01" "7F08142241" "7F40404040" "7F020C027F" "7F0408107F" "3E4141413E" "7F09090906"
    "3E4151215E" "7F09192946" "4649494931" "01017F0101" "3F4040403F" "1F2040201F" "3F4038403F"
    "6314081463" "0708700807" "6151494543")
GLYPH_W, GLYPH_H = 6, 8   # a glyph's cell, with one blank column and row

BG = (16, 16, 24)
EMPTY = (40, 40, 52)
WHITE = (236, 236, 236)
DIM = (150, 150, 165)
STATE_COLORS = {games.PASSED: (96, 220, 120), games.FAILS_CHECK: (240, 200, 70),
                games.NO_ROM: (240, 100, 90)}
SHOT_W, SHOT_H = frames.WIDTH * frames.XSCALE, 262
PAD = 16
SCALE = 2                 # text size: each font pixel is SCALE image pixels
CAPTION_H = 3 * GLYPH_H * SCALE + 8   # two lines of name, one of state


class Canvas:
    def __init__(self, width: int, height: int, color=BG):
        self.width, self.height = width, height
        self.rows = [[color] * width for _ in range(height)]

    def rect(self, x: int, y: int, w: int, h: int, color) -> None:
        for row in self.rows[max(y, 0):y + h]:
            row[max(x, 0):x + w] = [color] * (min(x + w, self.width) - max(x, 0))

    def paste(self, pixels: list[list[tuple]], x: int, y: int, xscale: int = 1) -> None:
        for dy, src in enumerate(pixels):
            if y + dy < self.height:
                wide = [p for p in src for _ in range(xscale)]
                self.rows[y + dy][x:x + len(wide)] = wide[:self.width - x]

    def text(self, s: str, x: int, y: int, color=WHITE, scale: int = SCALE) -> None:
        for i, ch in enumerate(s.upper()):
            code = ord(ch) - 0x20
            if not 0 <= code < len(_FONT) // 5:
                code = ord("?") - 0x20
            for col in range(5):
                bits = _FONT[code * 5 + col]
                for row in range(7):
                    if bits >> row & 1:
                        self.rect(x + (i * GLYPH_W + col) * scale, y + row * scale,
                                  scale, scale, color)

    def png(self) -> bytes:
        return png_rgb(self.width, self.height,
                       b"".join(b"\x00" + b"".join(map(bytes, row)) for row in self.rows))


def wrap(s: str, width: int, lines: int) -> list[str]:
    """`s` on at most `lines` lines of `width` characters, broken at spaces;
    what doesn't fit is cut and ends in "...". """
    out, line = [], ""
    for word in s.split():
        if len(line) + len(word) + bool(line) <= width:
            line += (" " if line else "") + word
        else:
            out.append(line)
            line = word
    out.append(line)
    out = [l[:width] for l in out if l]
    if len(out) > lines:
        out = out[:lines]
        out[-1] = out[-1][:width - 3].rstrip() + "..."
    return out


def load_cells(exp_dir: Path, sample: int = 0) -> list[dict]:
    """One cell for each full-game job of the experiment: its model, variant,
    idea (the prompt's first line) and that sample's view (games.sample_view)."""
    cells = []
    for job in report.job_dirs(exp_dir):
        try:
            cfg = json.loads((job.path / "config.json").read_text())
        except (OSError, ValueError):
            continue
        if cfg.get("task") != "design3":
            continue
        cells.append({"model": cfg["model"], "variant": cfg["variant"],
                      "idea": (cfg.get("prompt") or "").splitlines()[0] if cfg.get("prompt") else "",
                      "view": games.sample_view(job.path / f"sample-{sample:02d}")})
    return cells


def shot_pixels(attempt: Path) -> list[list[tuple]] | None:
    """The attempt's screenshot frame, drawn again from its ROM; None if it
    has no ROM or the simulator drew nothing."""
    rom = attempt / PROG_ROM
    if not rom.exists():
        return None
    try:
        run = frames.simulate(rom, (attempt / "check.toml").read_text(), games.SCREENSHOT_FRAME)
    except (RuntimeError, OSError, ValueError):
        return None
    drawn = [f for f in run["frames"] if f["lines"]]
    if not drawn:
        return None
    chosen = next((f for f in drawn if f["number"] == games.SCREENSHOT_FRAME), drawn[-1])
    return frames.draw(chosen, frames.palette_for(run.get("frame_lengths", [])), height=SHOT_H)


def state_text(view: dict) -> str:
    if view["state"] == games.PASSED:
        return "PASSED"
    if view["state"] == games.FAILS_CHECK:
        return "RUNS BUT FAILS THE CHECK"
    return "NO ROM" + (f": {view['category'].replace('_', ' ')}" if view.get("category") else "")


def render(cells: list[dict], title: str) -> bytes:
    """The sheet as a PNG: rows are variants and columns are models, each in
    the order first seen."""
    variants = list(dict.fromkeys(c["variant"] for c in cells))
    models = list(dict.fromkeys(c["model"] for c in cells))
    by = {(c["variant"], c["model"]): c for c in cells}
    cell_w = SHOT_W + PAD
    line_h = GLYPH_H * SCALE
    head_h = PAD + 2 * line_h + PAD          # title, then model names
    row_h = line_h + 6 + SHOT_H + CAPTION_H + PAD
    width = PAD + len(models) * cell_w
    chars = SHOT_W // (GLYPH_W * SCALE)
    canvas = Canvas(width, head_h + len(variants) * row_h)
    canvas.text(title, PAD, PAD, DIM)
    for mi, model in enumerate(models):
        canvas.text(model[:chars], PAD + mi * cell_w, PAD + line_h + 6)
    for vi, variant in enumerate(variants):
        y = head_h + vi * row_h
        idea = next((c["idea"] for c in cells if c["variant"] == variant and c["idea"]), variant)
        canvas.text(wrap(idea, (width - 2 * PAD) // (GLYPH_W * SCALE), 1)[0], PAD, y, DIM)
        y += line_h + 6
        for mi, model in enumerate(models):
            x = PAD + mi * cell_w
            cell = by.get((variant, model))
            canvas.rect(x, y, SHOT_W, SHOT_H, EMPTY)
            if cell is None:
                continue
            view = cell["view"]
            pixels = shot_pixels(view["attempt"]) if view["attempt"] else None
            if pixels:
                canvas.paste(pixels, x, y, frames.XSCALE)
            name = view["name"] or ("(no name)" if view["attempt"] else "(not run)")
            ty = y + SHOT_H + 6
            for line in wrap(name, chars, 2):
                canvas.text(line, x, ty)
                ty += line_h
            canvas.text(state_text(view)[:chars], x, y + SHOT_H + 6 + 2 * line_h,
                        STATE_COLORS[view["state"]])
    return canvas.png()


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("experiment", type=Path, help="an experiment folder (experiments/<exp>)")
    p.add_argument("--out", type=Path, help="the PNG to write (default <experiment>/games.png)")
    p.add_argument("--sample", type=int, default=0, help="which sample of each job (default 0)")
    p.add_argument("--models", help="only these models, comma-separated, as columns in this "
                                    "order (default: every model, sorted by job name)")
    args = p.parse_args(argv)
    cells = load_cells(args.experiment, args.sample)
    if args.models:
        order = args.models.split(",")
        cells = sorted((c for c in cells if c["model"] in order),
                       key=lambda c: order.index(c["model"]))
    if not cells:
        print(f"{args.experiment}: no full-game (design3) jobs", file=sys.stderr)
        return 1
    out = args.out or args.experiment / "games.png"
    out.write_bytes(render(cells, f"{args.experiment.name}, sample {args.sample}"))
    counts = {s: sum(c["view"]["state"] == s for c in cells)
              for s in (games.PASSED, games.FAILS_CHECK, games.NO_ROM)}
    print(f"{out}: {len(cells)} games; " + ", ".join(f"{n} {s}" for s, n in counts.items()))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
