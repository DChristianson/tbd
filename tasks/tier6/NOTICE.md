# Tier 6 references

Tier 6 asks for sound. Both challenges come from
[racer](https://github.com/DChristianson/racer) (private, same author),
commit `9cc7b1d8550427d224f52958ca83abaadacee4fb`:

| Variant | From | What it plays |
|---|---|---|
| `canonical/reference.asm` | `reference/audio-4a.asm` | a five-note tune on channel 0, repeating, over a blue screen |
| `ball-and-tune/reference.asm` | `reference/audio-4b.asm` | the same tune, with `tier3/ball`'s bouncing ball and a two-note sound on channel 1 at each bounce |

The code is unchanged. Only the first paragraph of each header was
rewritten; the rest of the comments are racer's. They refer to racer's files
by racer's names (`audio-4a` is `canonical/`, `objects-2e` is `tier3/ball`)
and to its design sketches, milestones, decisions and target-model facts
(`TIA-AUDIO-3` and the like), which are not in tbd.

Each check file starts from racer's `.check.toml` for the reference, with
the VSYNC properties used across tbd: `vsync_span`, graded, and racer's
strict 3-line `vsync`, reported but not graded. The run settings are
racer's. They run long enough to hear the 240-frame tune at least once
through, and, in `ball-and-tune/`, four bounces.

The sound is graded register by register. On every frame, each channel's
`AUDC`, `AUDF` and `AUDV`, as they stand at the end of the frame, must be
the values the check file lists. Checking the pitch alone would let many
different tunes pass. So each prompt gives the voice, every note's divider
and volume, and the frame on which each note starts and ends. It also says
what the registers hold while a channel is silent, because the check file
pins those values as well. Racer's `audio_pitch` properties, which check
that each held note sounds within 20 cents of its pitch, are kept. They
follow from the registers, so they add no rule the prompt has to state.

`ball-and-tune/` keeps the ball's properties from `tier3/ball`, including
the `background` property that tbd adds there: every clock that the ball
does not cover must be black. Racer's property for when the reference
writes the ball's enable is kept but reported, not graded.

Both were written in Claude Code sessions with racer's checker available and
a person steering. They show the task can be passed; they are not eval data.
