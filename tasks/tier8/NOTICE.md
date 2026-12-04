# Tier 8 references

These challenges come from [racer](https://github.com/DChristianson/racer)
(private, same author), commit `9cc7b1d8550427d224f52958ca83abaadacee4fb`:

| Variant | From | What it draws |
|---|---|---|
| `canonical/reference.asm` | `reference/game-6b.asm` | one player on joystick 0 against a computer paddle, with a hit sound and no score |
| `two-paddles/reference.asm` | `reference/game-7d.asm` | the same game for two players on paddle controllers |

The code is unchanged. Only the first paragraph of each header was
rewritten; the rest of the comments are racer's. They refer to racer's files
by racer's names (`frame-0a` is its stable-frame reference, `sweep-1c` its
color sweep, `objects-2c` is `tasks/tier3/diagonal/`, `objects-2e`
(2E) is `tasks/tier3/ball/`, `objects-2f` (2F) is `tasks/tier3/paddles/`,
and 6B is `game-6b`, this tier's `canonical/`),
and to its design sketches, milestones, decisions and target-model facts
(`TIA-COLLIDE-1` and the like), which are not in tbd.

Each check file starts from racer's `.check.toml` for the reference, with
the VSYNC properties used across tbd: a graded `vsync_span`, which allows 2
to 4 lines of sync, and racer's 3-line `vsync`, reported but not graded. The
run settings are racer's: 900 frames, which the input scripts need, and 3
random power-on states as well as the zeroed one. The scripts, the
`[[input]]` entries, are racer's and are the same for every run.

Every object's position on every frame is graded, and so are the hit
sound's registers on every frame and its pitch on one of them. The prompts
state every rule those values follow: the order of the steps after each
frame, the aims of the computer's paddle, how a hit sets the ball's
vertical speed, the serve, and on which frames the sound's registers change.
As in Tiers 3 and 4, tbd adds one property, `background`: every clock that
no object covers must be black. It skips the first 8 visible clocks of each
line, which an HMOVE blanks.

`two-paddles` drops racer's two `paddle` properties. They read each
paddle's count from fixed addresses in the reference's RAM, which another
program has no reason to use. The bats' positions already show the counts,
since each bat's top is 168 less its count. The bats are graded exactly, so
the prompt says how to take a reading: release the paddles on picture line
0 and test them on every picture line at about the point of the release. A
reading is then the paddle's charge time in whole lines. The script turns
every knob to a charge time between 0.12 and 0.53 lines past a whole line,
so a test up to 8 CPU cycles after the release's point in the line, or up
to 30 before it, gives the same reading.

`broken/` holds, for `canonical`, a hit sound that lasts 4 frames, and for
`two-paddles`, paddles released a line early, which draws each bat a line
higher.

Both programs were written in Claude Code sessions with racer's checker
available and a person steering. They show the task can be passed; they are
not eval data.
