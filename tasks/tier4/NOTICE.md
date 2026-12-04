# Tier 4 references

These challenges come from [racer](https://github.com/DChristianson/racer)
(private, same author), commit `9cc7b1d8550427d224f52958ca83abaadacee4fb`.
They are racer's input series, the first tbd tasks whose check files script
the controllers:

| Variant | From | What it draws |
|---|---|---|
| `canonical/reference.asm` | `reference/input-6a.asm` | a ship moved by joystick 0, held inside the picture |
| `two-joysticks/reference.asm` | `reference/input-7a.asm` | two ships, each moved by its own joystick |

The code is unchanged. Only the first paragraph of each header was
rewritten; the rest of the comments are racer's. They refer to racer's files
by racer's names (`frame-0a` is its stable-frame reference, `sweep-1c` its
color sweep, and `objects-2c` is `tasks/tier3/diagonal/`) and to its design
sketches, milestones, decisions and target-model facts (`RIOT-IO-2` and the
like), which are not in tbd.

Each check file starts from racer's `.check.toml` for the reference, with
the VSYNC properties used across tbd: a graded `vsync_span`, which allows 2
to 4 lines of sync, and racer's 3-line `vsync`, reported but not graded. The
run settings are racer's: 590 frames, which the input script needs, and
racer's 5 random power-on states as well as the zeroed one. The script
itself, the `[[input]]` entries, is racer's and is the same for every run.

Each ship's position on every frame is graded. Those positions follow from
the script and from the rule that the joysticks are read once a frame, after
the picture, so a move made with frame n's input shows on frame n + 1. The
prompt states that rule, because a program that reads the joystick before
the picture moves each ship a frame early and fails. `broken/` holds such a
program for each variant.

Racer's properties for when the reference writes each register are kept but
reported, not graded. As in Tier 3, tbd adds one property, `background`:
every clock that no ship covers must be black. It skips the first 8 visible
clocks of each line, which an HMOVE blanks.

Both programs were written in Claude Code sessions with racer's checker
available and a person steering. They show the task can be passed; they are
not eval data.
