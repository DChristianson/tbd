"""Full-game tasks: the model replies with a whole game of its own design
(design level 3, tasks/design3/).

The reply format (tasks/design3/prompt.template.txt; the demo's
prompt-foe.template.txt adds the FOE: picture):

    NAME: <the game's name>
    MANUAL:
    <a few sentences>
    CHARACTER:
    <8 to 16 lines, top row first, each 8 characters of 0 and 1>
    FOE:
    <the same, for the main thing the player avoids or fights>
    ```asm
    <the complete program>
    ```

The program is graded like any other (tbd.eval.checks), so retries, tool
feedback, the syntax fixer and facts work as they do for the tiers. This
module holds what the variants' check.py files share: reading the name, the
manual, the character picture and the foe picture out of a reply, and saving
them, with a screenshot of the program, beside the attempt. None of them is
graded. Only the demo's template (prompt-foe.template.txt, FOE_TEMPLATE) asks
for the foe. The fixed variants (canonical, caveman, robot) are the shared
template filled in and don't, so a reply without a foe is not missing
anything they asked for.
A retry's reply usually holds only the program, because the retry message
asks only for that; a reader takes each field from the sample's latest
attempt that gave it (latest_fields).

A variant is a prompt: fill_template(idea) puts any one-sentence game idea
into the shared template.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path

from tbd.eval import frames
from tbd.eval.designs import sprite_png
from tbd.eval.grading import PROG_ROM, extract_code
from tbd.paths import TASKS

TEMPLATE = TASKS / "design3" / "prompt.template.txt"
# The template with FOE: added, for the demo's games (tbd.demo.runs).
FOE_TEMPLATE = TASKS / "design3" / "prompt-foe.template.txt"
PLACEHOLDER = "{idea}"
# The frame drawn as the game's screenshot, counted from 1 as racer-check does.
SCREENSHOT_FRAME = 30
FIELDS = ("name", "manual", "character", "foe")
PICTURES = ("character", "foe")
# The fields every full-game prompt asks for; FOE: came later (see above).
REQUIRED = ("name", "manual", "character")

_THINK = re.compile(r"<think>.*?</think>", re.DOTALL)
# A field label at the start of a line, allowing Markdown around it:
# "NAME: x", "**MANUAL:**", "## CHARACTER:".
_FIELD = re.compile(r"^\s*[#>*\s]*(NAME|MANUAL|CHARACTER|FOE)\s*\**\s*:\s*(.*?)\s*$", re.IGNORECASE)
_ROW = re.compile(r"^[01]+$")


def fill_template(idea: str, template: Path = TEMPLATE) -> str:
    """The task's prompt for a game idea, a sentence used as written."""
    return template.read_text().replace(PLACEHOLDER, idea.strip())


@dataclass
class Game:
    name: str | None = None
    manual: str | None = None
    character: list[str] = field(default_factory=list)   # rows of 0 and 1, top first
    foe: list[str] = field(default_factory=list)          # the same, for the foe

    def to_dict(self) -> dict:
        return {"name": self.name, "manual": self.manual, "character": self.character or None,
                "foe": self.foe or None}


def _picture_follows(rest: str, after: list[str]) -> bool:
    """A FOE: label is the foe picture's only when a row of 0 and 1 comes
    next (on its line, or the first line after it that isn't blank or a code
    fence). The fixed variants don't ask for a foe, so a manual line that
    begins "Foe:" must not end their manual."""
    if rest.strip("* "):
        return bool(_ROW.match(rest.strip("* ")))
    for line in after:
        s = line.strip()
        if s and not s.startswith("```"):
            return bool(_ROW.match(s))
    return False


def parse_game(text: str) -> Game:
    """The NAME, MANUAL, CHARACTER and FOE in a reply; each is None (or no
    rows) when the reply doesn't give it. The program's code block is set aside
    first, so a label inside a comment isn't read as a field. The manual is
    the text after MANUAL: up to the next label. A picture (the character,
    the foe) is the lines of 0 and 1 after its label, up to the first other
    line; a code fence around them is skipped."""
    text = _THINK.sub("", text)
    code = extract_code(text)
    if code:
        text = text.replace(code, "")
    values: dict[str, list[str]] = {}
    current = None
    lines = text.splitlines()
    for i, line in enumerate(lines):
        m = _FIELD.match(line)
        if m and m.group(1).lower() == "foe" and not _picture_follows(m.group(2), lines[i + 1:]):
            m = None   # "Foe: the cars" in a manual is prose, not the FOE: picture
        if m:
            current = m.group(1).lower()
            if current in values:      # a repeated label: keep the first
                current = None
                continue
            values[current] = [m.group(2).strip("* ")] if m.group(2).strip("* ") else []
        elif current:
            values[current].append(line)
    game = Game()
    if values.get("name"):
        game.name = values["name"][0].strip().strip('"') or None
    if "manual" in values:
        lines = [l.rstrip() for l in values["manual"] if not l.strip().startswith("```")]
        game.manual = "\n".join(lines).strip() or None
    for name in PICTURES:
        rows = getattr(game, name)
        for line in values.get(name, []):
            s = line.strip()
            if _ROW.match(s):
                rows.append(s)
            elif rows or (s and not s.startswith("```")):
                break
    return game


def screenshot(rom: Path, check_toml: str, frame: int = SCREENSHOT_FRAME) -> bytes | None:
    """A PNG of the program's frame `frame` from the zero power-on state, as
    the grader's simulator draws it, with no controller input beyond the
    check file's own. If the program stopped earlier, its last frame; None
    if it drew none."""
    run = frames.simulate(rom, check_toml, frame)
    drawn = [f for f in run["frames"] if f["lines"]]
    if not drawn:
        return None
    chosen = next((f for f in drawn if f["number"] == frame), drawn[-1])
    palette = frames.palette_for(run.get("frame_lengths", []))
    return frames.png(frames.draw(chosen, palette, height=262))


def save_game_files(text: str, workdir: Path, check_toml: str) -> dict:
    """A full-game variant's after_attempt hook. Writes into the attempt
    folder: game.json (the name, the manual, and the character and foe rows;
    null for each the reply left out), character.png and foe.png for each
    picture with a pixel set, and screenshot.png when the program assembled.
    Returns what it found, which case0 keeps in the attempt record;
    "missing" lists only the fields every full-game prompt asks for."""
    workdir.mkdir(parents=True, exist_ok=True)
    game = parse_game(text)
    (workdir / "game.json").write_text(json.dumps(game.to_dict(), indent=2) + "\n")
    found = game.to_dict()
    out = {"missing": [k for k in REQUIRED if not found[k]],
           "character_png": False, "foe_png": False, "screenshot": False}
    for name in PICTURES:
        rows = getattr(game, name)
        if any("1" in row for row in rows):
            (workdir / f"{name}.png").write_bytes(sprite_png(rows))
            out[f"{name}_png"] = True
    rom = workdir / PROG_ROM
    if rom.exists():
        try:
            image = screenshot(rom, check_toml)
        except (RuntimeError, OSError, ValueError) as e:
            out["screenshot_error"] = f"{type(e).__name__}: {e}"[:300]
        else:
            if image:
                (workdir / "screenshot.png").write_bytes(image)
                out["screenshot"] = True
    return out


# A finished sample's state, for anything that shows games (the sheet below,
# the demo's pages).
PASSED, FAILS_CHECK, NO_ROM = "passed", "fails_check", "no_rom"


def sample_view(sample_dir: Path) -> dict:
    """What to show for one sample (a job's sample-NN folder): its state, the
    attempt to show, and its fields.

    state    "passed": an attempt assembled and passed the check.
             "fails_check": some attempt assembled (there is a ROM), none passed.
             "no_rom": no attempt assembled.
    attempt  the passing attempt's folder; else the last one with a ROM; else
             the last one that was graded; else the last (None if there is none).
    category that attempt's grade category ("pass", "timing", "assemble_error", ...).
    detail   that attempt's grade detail, the check's or the assembler's message.
    name, manual, character, foe, character_png, foe_png: latest_fields over
    all attempts."""
    dirs = sorted((d for d in Path(sample_dir).glob("attempt-*") if d.is_dir()),
                  key=lambda d: int(d.name.split("-")[1]))
    grades = {}
    for d in dirs:
        try:
            grades[d] = json.loads((d / "attempt.json").read_text()).get("grade") or {}
        except (OSError, ValueError):
            grades[d] = {}
    passed = [d for d in dirs if grades[d].get("ok")]
    with_rom = [d for d in dirs if (d / PROG_ROM).exists()]
    graded = [d for d in dirs if grades[d]]   # an attempt cut short has no record
    shown = (passed[0] if passed else with_rom[-1] if with_rom else
             graded[-1] if graded else dirs[-1] if dirs else None)
    grade = grades.get(shown, {})
    return {"state": PASSED if passed else FAILS_CHECK if with_rom else NO_ROM,
            "attempt": shown, "attempts": len(dirs),
            "category": "pass" if grade.get("ok") else grade.get("category"),
            "detail": grade.get("detail"), **latest_fields(dirs)}


def latest_fields(attempt_dirs: list[Path]) -> dict:
    """The name, manual, character and foe for a sample, given its attempt
    folders in order: each from the latest attempt whose game.json has it,
    with `character_png` and `foe_png` the paths of that attempt's pictures,
    if it drew them."""
    out: dict = {k: None for k in FIELDS} | {f"{k}_png": None for k in PICTURES}
    for d in attempt_dirs:
        try:
            game = json.loads((d / "game.json").read_text())
        except (OSError, ValueError):
            continue
        for k in FIELDS:
            if game.get(k):
                out[k] = game[k]
                if k in PICTURES:
                    png = d / f"{k}.png"
                    out[f"{k}_png"] = png if png.exists() else None
    return out
