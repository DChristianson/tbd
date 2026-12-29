"""Render a program's frames as PNG and animated PNG, as the grader sees them
(docs/plan/visuals.md, step 1).

`racer-check --frames` runs a check file's `[run]` (and its `[[input]]`
script, if any) and prints each frame as lines of runs `[start, length,
signal]`, where the signal is a TIA color value, "blank" or "sync". This
module draws those frames, so a picture shows exactly what was graded.

    python -m tbd.eval.frames tier1/canonical --out /tmp/t1
    python -m tbd.eval.frames tier1/sweep --program broken/late-write.asm --check --out /tmp/s
    python -m tbd.eval.frames experiments/<exp>/jobs/<job>/sample-00/attempt-1 --check --out /tmp/a

A frame is drawn 160 visible clocks wide (clocks 68-227) and one image row
per line, for every line of the frame, sync and vertical blank included. Each
clock is 2 pixels wide, because a 2600 pixel on a TV is about 1.6 times as
wide as it is tall. Blank and sync are black.

With `--check`, the check's picture is outlined: lines outside it are shaded
grey, and every clock that broke a graded rule is magenta. See `marks` for
which rules can mark every clock and which mark only the first failure that
racer-check reports.

Only the zero power-on state is drawn: random power-on states differ only
before the program clears memory.
"""

from __future__ import annotations

import argparse
import json
import re
import struct
import subprocess
import sys
import tempfile
import tomllib
import zlib
from dataclasses import dataclass, field
from pathlib import Path

from tbd.eval.designs import PNG_SIGNATURE, png_chunk, png_ihdr, png_rgb
from tbd.eval.palette import PALETTES
from tbd.paths import HEADERS, RACER_CHECK
from tbd.tools.output import relative

VISIBLE = 68          # first visible color clock
WIDTH = 160           # visible clocks per line
CLOCKS = 228          # color clocks per line
XSCALE = 2            # image pixels per clock
BLACK = (0, 0, 0)
SHADE = (72, 72, 72)  # mixed into lines outside the picture
MAGENTA = (255, 0, 255)
# A frame longer than this is drawn with the PAL palette: NTSC frames are
# 262 lines and PAL frames 312, so the midpoint separates them.
PAL_LINES = 287

Frame = list[list[list]]  # lines, each a list of runs [start, length, signal]
Pixels = list[list[tuple[int, int, int]]]  # rows of WIDTH (r, g, b)


# ---------------------------------------------------------------- simulating

def frames_toml(check_toml: str, frames: int, rom: str) -> str:
    """`check_toml` set up for --frames: `rom` as its ROM, and its [run]
    table changed to run `frames` frames from the zero power-on state only.
    skip_frames and the [[input]] script are kept, so a scripted session
    plays as it does when graded. Only the [run] table is edited: an object
    property has a `frames` key of its own."""
    text = re.sub(r'(?m)^rom\s*=\s*"[^"]*"\s*$', lambda _: f'rom = {json.dumps(rom)}', check_toml)
    m = re.search(r"(?ms)^\[run\]\s*$(.*?)(?=^\[|\Z)", text)
    if m is None:
        raise ValueError("check file has no [run] table")
    body = re.sub(r"(?m)^(frames|zero|random_seeds)\s*=.*\n?", "", m.group(1))
    body = f"\nframes = {frames}\nzero = true\nrandom_seeds = 0" + body
    return text[:m.start(1)] + body + text[m.end(1):]


def simulate(rom: Path, check_toml: str, frames: int) -> dict:
    """racer-check --frames for `rom` under `check_toml`'s [run] and input:
    the zero power-on run's {frame_lengths, frames: [{number, lines}], ...}."""
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "frames.toml"
        path.write_text(frames_toml(check_toml, frames, str(Path(rom).resolve())))
        proc = subprocess.run([str(RACER_CHECK), "--frames", path.name], cwd=tmp,
                              capture_output=True, text=True, timeout=300)
        # The ROM is named by absolute path in frames.toml; name it relative
        # to its own folder in anything kept (tbd.tools.output).
        folders = (tmp, Path(rom).parent)
        stdout = relative(proc.stdout, *folders)
        stderr = relative(proc.stderr, *folders)
    runs = [json.loads(line) for line in stdout.splitlines() if line.strip()]
    if proc.returncode != 0 or not runs:
        raise RuntimeError(f"racer-check --frames failed: {(stderr or stdout)[:500]}")
    run = runs[0]
    for i, f in enumerate(run["frames"]):
        f.setdefault("number", i + 1 + frame_skip(check_toml))
    return run


def frame_skip(check_toml: str) -> int:
    return tomllib.loads(check_toml).get("run", {}).get("skip_frames", 1)


# ---------------------------------------------------------------- overlay

def _properties(check_toml: str) -> dict[str, dict]:
    props = tomllib.loads(check_toml).get("property", [])
    return {p.get("name") or p["kind"]: p for p in props}


def _range(v) -> tuple[int, int] | None:
    return (v[0], v[1]) if isinstance(v, list) and len(v) == 2 else None


def picture_lines(check_toml: str) -> tuple[int, int] | None:
    """The lines the check expects a picture on: its blank_outside
    property's, or else the span of every property's `lines` range."""
    ranges = []
    for p in _properties(check_toml).values():
        r = _range(p.get("lines"))
        if r and p["kind"] == "blank_outside":
            return r
        if r:
            ranges.append(r)
    return (min(a for a, _ in ranges), max(b for _, b in ranges)) if ranges else None


def _line_signals(line: list) -> list:
    """The signal on each of a line's CLOCKS clocks ("blank" past its end)."""
    out = ["blank"] * CLOCKS
    for start, length, signal in line:
        out[start:start + length] = [signal] * length
    return out[:CLOCKS]


def _required(p: dict, n: int) -> list | None:
    """For an output property, the colors line `lines[0] + n` must show
    across its `clocks`; None for any other kind, and for an image with
    objects in front of it (`behind`), whose rule depends on those objects."""
    kind = p["kind"]
    c0, c1 = _range(p.get("clocks")) or (VISIBLE, CLOCKS)
    if kind == "constant_output":
        return [p["color"]] * (c1 - c0)
    if kind == "output_by_line":
        return [(p["start"] + p["step"] * n) % 256] * (c1 - c0)
    if kind == "output_colors":
        return [p["colors"][n]] * (c1 - c0) if n < len(p["colors"]) else None
    if kind == "image" and not p.get("behind"):
        for row in p["rows"]:
            if n < row["lines"]:
                return [color for color, length in row["runs"] for _ in range(length)]
            n -= row["lines"]
    return None


def marks(frame: dict, check_toml: str, report: dict | None, failed) -> set[tuple[int, int]]:
    """The (line, clock) of every visible clock in `frame` that broke a
    property in `failed` (the graded failures, so accepted colors and
    informational properties are not marked).

    Kinds whose rule is a color for each clock (constant_output,
    output_by_line, output_colors, image) and blank_outside are checked here
    clock by clock. For any other kind, racer-check reports only the first
    failure, so only that is marked: on the frame it names, the run of clocks
    that holds the failing clock, or the whole line if it names no clock."""
    props = _properties(check_toml)
    lines = frame["lines"]
    out: set[tuple[int, int]] = set()
    first = {}
    for run in (report or {}).get("unexpected", []):
        if run.get("power_on") == "zero":
            first = {f["property"]: f for f in run.get("failures", [])}
    for name in failed:
        p = props.get(name, {})
        kind = p.get("kind")
        span = _range(p.get("lines"))
        if span and _required(p, 0) is not None:
            c0 = (_range(p.get("clocks")) or (VISIBLE, CLOCKS))[0]
            for y in range(span[0], min(span[1], len(lines))):
                shown = _line_signals(lines[y])
                for i, color in enumerate(_required(p, y - span[0]) or []):
                    x = c0 + i
                    if x >= VISIBLE and shown[x] != color:
                        out.add((y, x))
        elif kind == "blank_outside" and span:
            for y, line in enumerate(lines):
                if span[0] <= y < span[1]:
                    continue
                for start, length, signal in line:
                    if isinstance(signal, int):
                        out.update((y, x) for x in range(max(start, VISIBLE), start + length))
        else:
            f = first.get(name)
            if not f or f.get("frame") != frame["number"] or f.get("line") is None:
                continue
            y = f["line"]
            if y >= len(lines):
                continue
            clock = f.get("clock")
            if clock is None:
                out.update((y, x) for x in range(VISIBLE, CLOCKS))
                continue
            for start, length, _ in lines[y]:
                if start <= max(clock, VISIBLE) < start + length:
                    out.update((y, x) for x in range(max(start, VISIBLE), start + length))
    return out


# ---------------------------------------------------------------- drawing

def palette_for(frame_lengths: list[int], name: str = "auto") -> tuple[int, ...]:
    if name == "auto":
        name = "pal" if frame_lengths and max(frame_lengths) > PAL_LINES else "ntsc"
    return PALETTES[name]


def draw(frame: dict, palette: tuple[int, ...], height: int | None = None,
         picture: tuple[int, int] | None = None,
         marked: set[tuple[int, int]] = frozenset()) -> Pixels:
    """The frame as rows of WIDTH (r, g, b), one per line (padded to `height`
    with black), shaded outside `picture`, with `marked` clocks magenta."""
    colors: dict[int, tuple[int, int, int]] = {}
    def rgb(signal):
        if not isinstance(signal, int):
            return BLACK
        if signal not in colors:
            c = palette[(signal & 0xFF) >> 1]
            colors[signal] = (c >> 16, (c >> 8) & 0xFF, c & 0xFF)
        return colors[signal]

    lines = frame["lines"]
    rows: Pixels = []
    for y in range(max(height or 0, len(lines))):
        row = [BLACK] * WIDTH
        for start, length, signal in (lines[y] if y < len(lines) else []):
            a, b = max(start, VISIBLE), min(start + length, CLOCKS)
            if a < b:
                row[a - VISIBLE:b - VISIBLE] = [rgb(signal)] * (b - a)
        if picture and not picture[0] <= y < picture[1]:
            row = [((r + SHADE[0]) // 2, (g + SHADE[1]) // 2, (bl + SHADE[2]) // 2)
                   for r, g, bl in row]
        rows.append(row)
    for y, x in marked:
        if y < len(rows) and VISIBLE <= x < CLOCKS:
            rows[y][x - VISIBLE] = MAGENTA
    return rows


def _scanlines(rows: Pixels, crop: tuple[int, int] | None = None) -> bytes:
    """PNG scanlines (filter byte 0) for `rows`, each clock XSCALE pixels wide."""
    if crop:
        rows = rows[crop[0]:crop[1]]
    return b"".join(b"\x00" + b"".join(bytes(p) * XSCALE for p in row) for row in rows)


def png(rows: Pixels, crop: tuple[int, int] | None = None) -> bytes:
    data = _scanlines(rows, crop)
    return png_rgb(WIDTH * XSCALE, len(data) // (WIDTH * XSCALE * 3 + 1), data)


def apng(frames: list[Pixels], fps: int = 60, crop: tuple[int, int] | None = None) -> bytes:
    """An animated PNG playing `frames` at `fps`, looping. Identical frames
    in a row are stored once and shown for longer. All frames must have the
    same number of rows (draw's `height`)."""
    held: list[list] = []  # [scanlines, frame count]
    for rows in frames:
        data = _scanlines(rows, crop)
        if held and held[-1][0] == data:
            held[-1][1] += 1
        else:
            held.append([data, 1])
    width = WIDTH * XSCALE
    height = len(held[0][0]) // (width * 3 + 1)
    out = [PNG_SIGNATURE, png_ihdr(width, height),
           png_chunk(b"acTL", struct.pack(">II", len(held), 0))]
    seq = 0
    for i, (data, count) in enumerate(held):
        out.append(png_chunk(b"fcTL", struct.pack(">IIIIIHHBB", seq, width, height, 0, 0,
                                                  count, fps, 0, 0)))
        seq += 1
        pixels = zlib.compress(data, 9)
        if i == 0:
            out.append(png_chunk(b"IDAT", pixels))
        else:
            out.append(png_chunk(b"fdAT", struct.pack(">I", seq) + pixels))
            seq += 1
    out.append(png_chunk(b"IEND", b""))
    return b"".join(out)


# ---------------------------------------------------------------- sources

@dataclass
class Source:
    """A program to draw: its ROM, the check file that sets its [run] and
    regions, and, for --check, racer-check's report and the graded failures."""
    name: str
    rom: Path
    check_toml: str
    report: dict | None = None
    failed: list[str] = field(default_factory=list)


def from_variant(task_id: str, program: Path | None, workdir: Path, check: bool) -> Source:
    """Assemble a variant's reference (or `program`, relative to the variant
    folder) into workdir/build/prog.bin. With `check`, also grade it with the
    variant's own checks (check.py if it has one) on the zero power-on state."""
    from tbd.eval import tasks
    from tbd.eval.checks import Racer, grade_report
    from tbd.eval.grading import PROG_ROM
    from tbd.tools.assembler import assemble

    task, _, variant = task_id.partition("/")
    spec = tasks.load(task, variant or "canonical")
    if spec.is_design:
        raise SystemExit(f"{spec.id} is a design task: it has no program to draw")
    source = spec.dir / program if program else spec.reference
    asm = assemble(source, include_dirs=[HEADERS])
    if not asm.ok:
        raise SystemExit(f"{source} did not assemble: {'; '.join(asm.errors[:3])}")
    rom = workdir / PROG_ROM
    rom.parent.mkdir(parents=True, exist_ok=True)
    rom.write_bytes(asm.rom)
    out = Source(spec.id, rom, (spec.dir / "check.toml").read_text())
    if check:
        out.report = spec.check(Racer(spec.dir, workdir, random_seeds=0))
        out.failed = grade_report(spec, out.report).failed
    return out


def from_attempt(attempt: Path) -> Source:
    """A saved attempt (case0's attempt folder): its build/prog.bin, its
    saved check.toml, and the report and grade saved with it. The overlay
    therefore shows the grade the attempt got, without re-running checks."""
    from tbd.eval.grading import PROG_ROM

    rom = attempt / PROG_ROM
    if not rom.exists():
        raise SystemExit(f"{attempt} has no {PROG_ROM}: it did not assemble")
    out = Source(str(attempt), rom, (attempt / "check.toml").read_text())
    result = attempt / "check.result.json"
    if result.exists():
        out.report = json.loads(result.read_text())["report"]
    grade = json.loads((attempt / "attempt.json").read_text()).get("grade") or {}
    out.failed = [] if grade.get("ok") else list(grade.get("failed", []))
    return out


# ---------------------------------------------------------------- CLI

def _span(text: str) -> tuple[int, int]:
    a, _, b = text.partition(":")
    return int(a), int(b)


def render(src: Source, out: Path, frame_numbers: list[int], animate: int,
           overlay: bool, palette: str = "auto", crop: tuple[int, int] | None = None) -> list[Path]:
    """Write frame-NNN.png for each of `frame_numbers` (default: the first
    checked frame, or with `overlay` the first that has a mark) and, with
    `animate`, frames.apng of that many checked frames. Returns the paths."""
    skip = frame_skip(src.check_toml)
    run = simulate(src.rom, src.check_toml, max(frame_numbers + [skip + animate, skip + 1]))
    frames = run["frames"]
    if run.get("error"):
        print(f"warning: the simulator stopped: {run['error']}", file=sys.stderr)
    if not frames:
        raise SystemExit("racer-check --frames returned no checked frames")
    pal = palette_for(run.get("frame_lengths", []), palette)
    picture = picture_lines(src.check_toml) if overlay else None
    marked = {f["number"]: marks(f, src.check_toml, src.report, src.failed) if overlay else set()
              for f in frames}
    if not frame_numbers:
        hit = [f["number"] for f in frames if marked[f["number"]]]
        frame_numbers = [hit[0] if hit else frames[0]["number"]]
    height = max(len(f["lines"]) for f in frames)
    by_number = {f["number"]: f for f in frames}
    out.mkdir(parents=True, exist_ok=True)
    written = []
    for n in frame_numbers:
        if n not in by_number:
            raise SystemExit(f"no frame {n}: checked frames are {frames[0]['number']}"
                             f"-{frames[-1]['number']}")
        rows = draw(by_number[n], pal, height, picture, marked[n])
        path = out / f"frame-{n:03d}.png"
        path.write_bytes(png(rows, crop))
        written.append(path)
    if animate:
        fps = 50 if pal is PALETTES["pal"] else 60
        shown = frames[:animate]
        path = out / "frames.apng"
        path.write_bytes(apng([draw(f, pal, height, picture, marked[f["number"]]) for f in shown],
                              fps, crop))
        written.append(path)
    return written


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m tbd.eval.frames", description=__doc__.split("\n\n")[0])
    ap.add_argument("target", help="a task variant (tier1/canonical; a bare task means its "
                                   "canonical variant), or a saved attempt's folder")
    ap.add_argument("--program", type=Path,
                    help="with a variant: draw this program instead of the reference, "
                         "relative to the variant folder (e.g. broken/263-lines.asm)")
    ap.add_argument("--out", type=Path, required=True, help="folder for the images")
    ap.add_argument("--frame", type=int, action="append", default=[],
                    help="frame number to write as PNG (repeatable; frames count from 1 "
                         "at the first VSYNC)")
    ap.add_argument("--apng", type=int, default=0, metavar="N",
                    help="also write frames.apng of the first N checked frames")
    ap.add_argument("--check", action="store_true",
                    help="shade lines outside the check's picture and mark failing clocks")
    ap.add_argument("--palette", choices=("auto", "ntsc", "pal"), default="auto",
                    help="auto: PAL for frames longer than %d lines" % PAL_LINES)
    ap.add_argument("--lines", type=_span, metavar="A:B",
                    help="crop the images to lines A to B-1")
    args = ap.parse_args(argv)
    if not RACER_CHECK.exists():
        raise SystemExit(f"racer-check not built at {RACER_CHECK}: see docs/building.md")

    target = Path(args.target)
    with tempfile.TemporaryDirectory() as tmp:
        if target.is_dir() and (target / "attempt.json").exists():
            if args.program:
                raise SystemExit("--program is for a task variant, not an attempt")
            src = from_attempt(target)
        else:
            src = from_variant(args.target, args.program, Path(tmp), args.check)
        for path in render(src, args.out, args.frame, args.apng, args.check, args.palette,
                           args.lines):
            print(path)
    return 0


if __name__ == "__main__":
    sys.exit(main())
