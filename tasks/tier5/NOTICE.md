# Tier 5 references

This challenge comes from [racer](https://github.com/DChristianson/racer)
(private, same author), commit `9cc7b1d8550427d224f52958ca83abaadacee4fb`:

| Variant | From | What it draws |
|---|---|---|
| `canonical/reference.asm` | `reference/game-7b.asm`, built as `game-7b-lookup` | a ship moved by joystick 0 through a maze whose walls stop it |

Racer builds `game-7b.asm` twice, and each build stops the ship at a wall in
its own way. The latch build reads the collision hardware after the picture
and puts the ship back, so a ship held against a wall is drawn one pixel or
line inside it. The lookup build tests each move against a table of the
walls before making it, so the ship is never drawn inside one. Each build's
check file rejects the other's positions, so a prompt has to choose one.
tbd uses the lookup build because its rule is the easier one to state: a
step is made only if the ship would not cover a wall. `broken/latch.asm` is
the latch build, which must fail.

Racer picks the build with a `-DLOOKUP=` flag on DASM's command line, and
tbd assembles with no flags. So the one change to the code is at the top of
the file: the default that applies when no flag is given is `LOOKUP = 1`
instead of `LOOKUP = 0`. Apart from that, the code is unchanged. Only the
first paragraph of the header was rewritten; the rest of the comments are
racer's. They describe both builds. They refer to racer's files by racer's
names (`frame-0a` is its stable-frame reference, `sweep-1c` its color sweep,
and `input-7a` is `tasks/tier4/two-joysticks/`), to its compiler and its
`examples/7b-maze.racer`, and to its design sketches, milestones, decisions
and target-model facts (`TIA-PF-1` and the like), which are not in tbd.

The check file starts from racer's `game-7b-lookup.check.toml`, with the
VSYNC properties used across tbd: a graded `vsync_span`, which allows 2 to 4
lines of sync, and racer's 3-line `vsync`, reported but not graded. The run
settings are racer's: 320 frames, which the input script needs, and 20
random power-on states run for 256 frames each, as well as the zeroed one.
The script, the `[[input]]` entries, is racer's: it pushes the ship up,
left, right and down into the walls around it and holds it there.

The maze is graded on every clock of the picture, and the ship's position on
every frame. Those positions follow from the script and from the rule that
the joystick is read once a frame, after the picture, so a move made with
frame n's input shows on frame n + 1. Racer's property for when the
reference writes GRP0 is kept but reported, not graded. Unlike Tiers 3 and
4, no `background` property is added, because the maze already covers every
clock.

The program was written in a Claude Code session with racer's checker
available and a person steering. It shows the task can be passed; it is not
eval data.
