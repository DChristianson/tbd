# The tasks

The tasks come in two groups.

- **Technical competence:** handling well-defined programming tasks. These are grouped into eight tiers, one per skill. Each tier opens with a relatively simple canonical challenge, and a model tries the tier's other challenges only after passing it. Passing them all shows a model knows the fundamentals, not that it has mastered the machine.
- **Design:** taking creative input and turning it into a working game or game element. See [Design](#design) at the end.

# Technical competence

Every challenge asks for a complete 2600 program. We build it, run it in an emulator for 100 frames, and check what comes out. Each tier has a **canonical challenge** and others that each change one thing, such as the color or the TV standard, to show what a model really understands.

## Tier 1: Frame timing

Draw a steady screen. The TV expects 262 lines per frame, with a short signal at the top of each one. The model must get that count exactly right, every frame.

Challenges: solid red, blue, cycling colors, the European (PAL) TV standard, split left and right, split top and bottom, and rainbow colors across the screen in three patterns.

## Tier 2: Background graphics

Draw large shapes with the 2600's background graphics: a checkerboard, a flag, a gate, stripes, tiles, a word and two words. The 2600 draws the left half of the screen, then mirrors or repeats it, so the model has to plan around that.

## Tier 3: Sprite placement

Draw a small ship at an exact spot. The 2600 has only five small objects: two players, two missiles and a ball. Placing one means writing to the chip at the moment the TV beam passes that spot.

Challenges: a ball, a missile, two or four objects, flicker, moving objects, paddles and more.

## Coming later

- **Tier 4, Controller input:** move an object with the joystick, then with the paddle.
- **Tier 5, Collision detection:** notice when two objects touch, and react.
- **Tier 6, Sound:** play a single tone, then a short tune.
- **Tier 7, Text rendering:** show a number that changes, then text.
- **Tier 8, Game loop:** a paddle game, then a two-player shooter.

Tiers 4 to 8 need checks that press buttons, listen to the sound or watch over time.

## How a check works

Each task has a reference program that passes, and a list of rules the picture must follow. For example: the screen is red on lines 40 to 231, and black everywhere else. A program passes when every rule holds on every frame, from 100 different random start-up states. A program that fails only by a line or two is recorded as a near miss, but it still fails. The check is automatic: no one judges the picture by eye.

# Design

Design tasks give the model creative input, such as a subject or a theme, and ask for something that works on the 2600. There is no single right answer, so results are scored on several dimensions rather than passed or failed. Examples are fidelity to the prompt (do other AIs recognize the subject?) and authorship (can you tell which model made it?). Each level picks the dimensions that suit it. The levels are listed below.

- **Level 1, Sprite art:** a tiny sprite of a person, a crab, a plumber, a frog and a robot. Other AIs describe each sprite, and we check whether they recognize the subject. We also test whether you can tell which model drew it. [More](design/character-study.md)
- **Level 2, Sound effects and music** (planned): sounds that suit a game. Tier 6 checks only that a program plays the right notes.
- **Level 3, Game concepts** (planned): game ideas that fit the machine, carried through to a working game.

# Tiers and task folders

Each tier is a folder in `tasks/`, and each challenge is a folder inside it. The canonical challenge is always `canonical/`.

| Tier or level | Folder | Challenges | Copied from |
|---|---|---|---|
| Tier 1, Frame timing | `tasks/tier1/` | canonical, blue, cycle, pal, split-lr, split-tb, sweep, bands, sweep-bar | `t1`, and `t2` (whose `canonical` is now `sweep`) |
| Tier 2, Background graphics | `tasks/tier2/` | canonical, flag, gate, stripes, tiles, word, two-words | `t3` |
| Tier 3, Sprite placement | `tasks/tier3/` | canonical, ball, diagonal, flicker, four-objects, missile, paddles, two-colors-apart, two-colors-flicker, two-colors-sides, vertical, zones | `t4` |
| Design level 1, Sprite art | `tasks/design1/` | canonical (a person), crab, frog, plumber, robot | `t6` |

The tasks written before the tiers are kept, unchanged, in `tasks/archive/2026-12/`, under their old ids `t1` to `t7`. Experiment definitions and saved runs that use those ids still work: an id with no folder in `tasks/` is looked up in the archive. Each copy in the tier folders has the same prompt and check files as its original. `t7`, a batari Basic game, has no copy yet.
