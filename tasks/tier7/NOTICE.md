# Tier 7 references

Racer has no reference program for text on its own, so these three were
written for tbd. Each adapts the score display in racer's
`reference/game-6c.asm`, from [racer](https://github.com/DChristianson/racer)
(private, same author), commit `9cc7b1d8550427d224f52958ca83abaadacee4fb`.
game-6c is a whole paddle game, and its play screen shows both players'
scores at the top. The parts taken from it are:

- the font, a digit 3 cells wide and 5 tall, as game-6c's glyph tables
  encode it;
- the score kernel, which writes the left half's playfield in horizontal
  blank and the right half's at fixed cycles in the middle of the line;
- `ScoreSetup`, which looks up each score's rows in the font during
  vertical blank;
- the frame: its timers for vertical blank and overscan, and the clearing
  at power-on.

| Variant | What it draws | How it differs from game-6c |
|---|---|---|
| `canonical/reference.asm` | the number 42 in white | one number, in rows fixed in ROM; the right half cleared |
| `counter/reference.asm` | a number that counts frames, 00 to 99 and round again | one number, kept in decimal and added to after each frame; the right half cleared |
| `two-scores/reference.asm` | 7 in white on the left and 13 in yellow on the right | game-6c's scores with fixed values; its kernel, `ScoreSetup` and tables unchanged, including the blank glyph it uses for a tens digit of 0 |

The digits sit where game-6c puts its scores: on picture lines 4 to 23, with
the left score's tens at x = 32 and ones at x = 48, and the right score's at
x = 100 and x = 116.

The header comments are tbd's. The rest of each file's comments follow
game-6c's and use racer's names for its files and target-model facts
(`TIA-PF-5` and the like), which are not in tbd.

Each check file uses the run settings and VSYNC properties of the other
tiers. It runs 100 frames (120 for `counter`) from a zeroed power-on state and
from 100 random ones. The whole picture is graded as one `image` property:
the digits' cells in their color, and every other clock black. `counter`
has one such image for each number, each checked only on the frames that
show it (`on_frames`). Frame f, counted from 0 as the prompt counts, is
racer's frame f + 1, and 120 frames show every number and the wrap from 99
to 00. `counter/gen_check.py` writes `counter/check.toml` from the font in
`counter/prompt.txt`. To change the check, edit the script and run
`python tasks/tier7/counter/gen_check.py`. `tests/test_tier7.py` fails if the
committed file differs from what the script writes. The other two check
files, with one image each, are edited by hand. Each check file's header
says how its images are laid out.

`broken/` holds, for `canonical`, a kernel that never clears the right half,
so the 42 repeats there; for `counter`, a count kept in binary, and a count
added to before the frame that shows it; and for `two-scores`, a 0 drawn in
the left score's tens place.

The programs were written by a Claude Code agent with the vendored
racer-check available, and a person reviewed them with the pull request that
added them. They show the tasks can be passed; they are not eval data.
