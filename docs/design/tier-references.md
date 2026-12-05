# Racer's reference programs, by tier

The technical tasks are grouped into eight tiers (`docs/tasks.md`). Most of
their reference programs come from racer (github.com/DChristianson/racer,
private, same author), the project that tbd's grader, racer-check, comes from.
A reference program shows that a challenge can be passed. It is not eval
data. Its header comments describe the solution, so they must never appear in
a prompt.

This page assigns every program in racer's `reference/` folder to a tier.
`objects-2f` is listed twice, under Tiers 3 and 5, because it fits both. It
also marks which program could be each tier's canonical challenge, which
challenges are already in `tasks/`, and which tiers still need a program
written. It was made from racer's `main` branch. No commit there since
`9cc7b1d`, the commit tbd vendors racer-check from, changes `reference/` or
the checker, so every check file below runs on the vendored racer-check.
Tier 1's `sweep` and `sweep-bar` were imported from an earlier racer commit,
`b54543d`, as their NOTICE says.

## Before importing more

- **The grader can already script input.** A check file's `[[input]]` entries
  drive the joysticks, the console switches and the paddles, and tbd passes
  check files to racer-check unchanged. `docs/design/experiment-grid.md`
  used to say that tasks with input wait for the emulator. That applied only
  to the Stella wrapper used in tests, and this change corrects it. No tbd
  task uses `[[input]]` yet, so the first one will be the first test of it.
- **Moving and sound checks grade exact values on every frame.** An `object`
  property lists a position for every frame. `audio_registers` lists the
  sound registers for every frame. A prompt therefore has to state every
  rule: start positions, speeds, bounds, the order of updates, when input is
  read and when a move first shows, and the sound settings. A model that makes
  a different but reasonable choice fails.
- **Some properties read the reference's own memory.** `ram` and `paddle`
  properties read fixed RAM addresses. A tbd task either drops them or names
  the addresses in its prompt.
- **`write_window` properties are reported, not graded,** as in the existing
  tiers. A check file made only of them grades almost nothing.

## Tier by tier

C marks a candidate canonical challenge.

| Tier | Racer program | In tbd | Notes |
|---|---|---|---|
| 1 Frame timing | frame-0a (C) | Covered by `tier1/canonical` (red) and `tier1/blue`, written for tbd | |
| | sweep-1c | `tier1/sweep` | Color per line |
| | background-1e | `tier1/sweep-bar` | Needs a mid-line write |
| | broken-263, broken-late-write | — | Failing programs; usable as `broken/` examples |
| 2 Background graphics | playfield-3a (C) | `tier2/gate` | tbd's `tier2/canonical` checkerboard is the canonical today |
| | playfield-3b, 3c, 3d, 3e, 3e-narrow | `tiles`, `word`, `two-words`, `flag`, `stripes` | 3d's other builds were left out on purpose |
| | kernel-7c-maze | Not imported | A maze picture with no objects |
| | playfield-1d, playfield-3d-write | Not imported | Draw the same pictures as sweep-1c and 3d, so they add nothing as graded tasks |
| 3 Sprite placement | objects-2a (C) | `tier3/canonical` | |
| | objects-2b to 2j, kernel-4obj-claude | The other `tier3/` challenges | |
| | objects-3a-player | `tier3/ship-in-front` | A ship in front of the gate picture; bridges Tiers 2 and 3 |
| | kernel-7c-claude | Not imported | Its check file has only `write_window` properties, so it grades almost nothing as it is |
| 4 Controller input | input-6a (C) | `tier4/canonical` | A ship moved by joystick 0, held inside the picture |
| | input-7a | `tier4/two-joysticks` | Two ships on two joysticks |
| 5 Collision detection | game-7b (C, provisional) | `tier5/canonical` | A ship that walls stop. It has two check files, one for each way to stop the ship. Each rejects the other's behavior, so the prompt chooses one: the walls stop the ship before it enters them. It also needs Tiers 2 to 4. |
| | objects-2f | `tier3/paddles` | Decides hits from positions, not the collision hardware |
| | probe-collisions | — | Records the collision latches in RAM; a source for facts, not a task |
| 6 Sound | audio-4a (C) | `tier6/canonical` | A five-note tune on a blue screen. The prompt must give the voice, volumes and note timing, or the check could grade only pitch. |
| | audio-4b | `tier6/ball-and-tune` | The bouncing ball with the tune and a bounce sound |
| 7 Text rendering | — | `tier7/canonical`, `counter`, `two-scores` | **No racer program.** All three were written for tbd from game-6c's score display: its font, score kernel and `ScoreSetup` (`tasks/tier7/NOTICE.md`). A fixed 42, a number counting frames, and two scores in two colors. game-7c's score display and playfield-3c (`tier2/word`, a fixed word) remain source material for text. |
| 8 Game loop | game-6b (C) | `tier8/canonical` | One player against a computer paddle, with a hit sound and no score |
| | game-7d | `tier8/two-paddles` | A paddle game for two players, on two paddle controllers. Its `paddle` properties read RAM, so the import drops them; the bats' positions already show the readings. |
| | game-6c | Not imported | The full paddle game, with title, scores and tunes. Each screen is tied to exact frame numbers, so it is very hard to specify in a prompt. |
| | game-7c | Not imported | A two-player maze shooter. The hardest; it needs everything above. |
| None | probe-* (12 programs), Makefile | — | Hardware experiments for checking emulators |

## What this changes in tbd-dpu.11

tbd-dpu.11 mapped racer's remaining programs onto the old Task 5 to 8 plan
(scoreboards, a paddle game, a shooter). Under the tiers:

- **Tier 4:** input-6a, then input-7a.
- **Tier 5:** game-7b, with one of its two behaviors chosen. A simpler
  collision canonical that needs no input, such as a ball bouncing off
  playfield walls using the collision hardware, would have to be written.
- **Tier 6:** audio-4a, then audio-4b. These weren't in tbd-dpu.11's list.
- **Tier 7:** a new program, built from game-6c's score display.
- **Tier 8:** game-6b, then game-7d. game-6c and game-7c come last.
- **Not yet listed:** objects-3a-player (Tier 3) and kernel-7c-maze (Tier 2).

## Credits

The reference programs, and the timing and hardware knowledge behind them,
build on the Atari 2600 homebrew community: the AtariAge forums, the Stella
mailing list archives collected in MiniDig, and the Stella emulator. The
programs themselves were written for racer in Claude Code sessions, with
racer's checker available and a person steering.
