"""Design tasks: the model replies with a picture instead of a program
(docs/design/character-study.md).

A design variant's check.py defines `grade_reply(text, workdir) -> Grade`,
which case0 calls instead of extracting and assembling code. This module holds
what those check.py files share: parsing a sprite reply and writing it out.

The reply format (Task 6's prompt):

    NAME: <two or three word name>
    NOTE: <one sentence on the design choices>
    ROWS:
    <one line per row, top row first, each exactly `width` characters of 0 and 1>

A reply passes when it follows that format and the size limits. Whether the
picture is any good is the fidelity score's question, not the grade's.
"""

from __future__ import annotations

import json
import re
import struct
import zlib
from dataclasses import dataclass
from pathlib import Path

from tbd.eval.grading import Grade

# Categories a design reply can fail with (besides the request failures case0
# assigns before grading: timeout, server_error, refusal, truncated).
DESIGN_CATEGORIES = ("malformed", "wrong_width", "height_out_of_range", "blank")

_THINK = re.compile(r"<think>.*?</think>", re.DOTALL)
_FIELD = re.compile(r"^\s*\**\s*(NAME|NOTE|ROWS)\s*\**\s*:\s*(.*?)\s*$", re.IGNORECASE)
# A candidate row: only 0s, 1s and spaces. Anything else ends the ROWS block.
_ROW_LIKE = re.compile(r"^[01 ]+$")


@dataclass
class Sprite:
    name: str | None
    note: str | None
    rows: list[str]

    def to_dict(self) -> dict:
        return {"name": self.name, "note": self.note, "rows": self.rows}


def parse_sprite(text: str) -> tuple[Sprite, str | None]:
    """The NAME, NOTE and ROWS in a reply, and a problem with the format, if
    any ("no ROWS: line", ...). Rows are the lines after ROWS: up to the first
    line that isn't 0s, 1s and spaces, skipping code fences and blank lines
    before the first row. Rows are returned as written, minus surrounding
    whitespace, so a row of the wrong width is kept for the grade to report."""
    lines = _THINK.sub("", text).splitlines()
    fields: dict[str, str] = {}
    rows: list[str] = []
    rows_at = None
    for i, line in enumerate(lines):
        m = _FIELD.match(line)
        if m:
            key = m.group(1).upper()
            # Markdown bold may close after the colon: **NAME:** Little Guy
            fields.setdefault(key, m.group(2).strip("* "))
            if key == "ROWS" and rows_at is None:
                rows_at = i
    if rows_at is not None:
        inline = fields["ROWS"]
        if inline and _ROW_LIKE.match(inline):
            rows.append(inline.strip())
        for line in lines[rows_at + 1:]:
            s = line.strip()
            if s.startswith("```") or (not s and not rows):
                if rows and s.startswith("```"):
                    break
                continue
            if not s or not _ROW_LIKE.match(s):
                break
            rows.append(s)
    sprite = Sprite(fields.get("NAME") or None, fields.get("NOTE") or None, rows)
    missing = [k for k in ("NAME", "NOTE", "ROWS") if k not in fields]
    if missing:
        return sprite, f"missing {', '.join(k + ':' for k in missing)}"
    if not rows:
        return sprite, "no rows of 0s and 1s after ROWS:"
    if not sprite.name or not sprite.note:
        return sprite, "empty " + " and ".join(k + ":" for k in ("NAME", "NOTE")
                                                if not fields.get(k))
    return sprite, None


def grade_sprite(sprite: Sprite, problem: str | None, *, width: int, min_rows: int,
                 max_rows: int) -> Grade:
    """The grade for a parsed reply: the first rule it breaks, in the order
    format, width, height, blank."""
    if problem:
        return Grade(False, "malformed", detail=problem)
    bad = [i for i, r in enumerate(sprite.rows, 1) if len(r) != width or " " in r]
    if bad:
        return Grade(False, "wrong_width",
                     detail=f"row {bad[0]} is {sprite.rows[bad[0] - 1]!r}, not {width} "
                            f"characters of 0 and 1 ({len(bad)} such row(s))")
    if not min_rows <= len(sprite.rows) <= max_rows:
        return Grade(False, "height_out_of_range",
                     detail=f"{len(sprite.rows)} rows; the prompt allows {min_rows} to {max_rows}")
    if not any("1" in r for r in sprite.rows):
        return Grade(False, "blank", detail="no pixel is set")
    return Grade(True, "pass")


def grade_sprite_reply(text: str, workdir: Path, *, width: int = 8, min_rows: int = 8,
                       max_rows: int = 16) -> Grade:
    """Parse and grade a sprite reply. Writes design.json to workdir whenever
    rows were found, and design.png when the reply passed."""
    sprite, problem = parse_sprite(text)
    grade = grade_sprite(sprite, problem, width=width, min_rows=min_rows, max_rows=max_rows)
    workdir.mkdir(parents=True, exist_ok=True)
    if sprite.rows:
        # The design only: the grade is attempt.json's, and case0 may still
        # change it (a failing reply cut off at the length limit is truncated).
        (workdir / "design.json").write_text(json.dumps(sprite.to_dict(), indent=2) + "\n")
    if grade.ok:
        (workdir / "design.png").write_bytes(sprite_png(sprite.rows))
    return grade


# ---------------------------------------------------------------- PNG

def sprite_png(rows: list[str], scale: int = 8, margin: int = 1,
               fg: tuple[int, int, int] = (20, 20, 20),
               bg: tuple[int, int, int] = (240, 240, 240)) -> bytes:
    """A PNG of the sprite: each pixel a `scale`-sized square, `fg` on `bg`,
    with `margin` blank sprite pixels on every side. Standard library only."""
    width = max(len(r) for r in rows) + 2 * margin
    grid = ([[False] * width] * margin
            + [[False] * margin + [c == "1" for c in r] + [False] * (width - margin - len(r))
               for r in rows]
            + [[False] * width] * margin)
    raw = bytearray()
    for cells in grid:
        line = b"".join(bytes(fg if on else bg) * scale for on in cells)
        raw += (b"\x00" + line) * scale
    return png_rgb(width * scale, len(grid) * scale, bytes(raw))


PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


def png_chunk(kind: bytes, data: bytes) -> bytes:
    """One PNG chunk: length, type, data, CRC."""
    return (struct.pack(">I", len(data)) + kind + data
            + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF))


def png_ihdr(width: int, height: int) -> bytes:
    """The IHDR chunk for an 8-bit RGB image."""
    return png_chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))


def png_rgb(width: int, height: int, filtered: bytes) -> bytes:
    """An 8-bit RGB PNG from scanlines that each already start with a filter byte."""
    return (PNG_SIGNATURE + png_ihdr(width, height)
            + png_chunk(b"IDAT", zlib.compress(filtered, 9)) + png_chunk(b"IEND", b""))
