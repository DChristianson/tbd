# The tasks

The tasks come in two groups.

- **Technical competence:** handling well-defined programming tasks. These are grouped into eight tiers, one per skill. Each tier opens with a relatively simple canonical challenge, and a model tries the tier's other challenges only after passing it. Passing them all shows a model knows the fundamentals, not that it has mastered the machine.
- **Design:** taking creative input and turning it into a working game or game element. See [Design](#design) at the end.

# Technical competence

Every challenge asks for a complete 2600 program. We build it, run it in an emulator for 100 frames, and check what comes out. Each tier has a **canonical challenge** and others that each change one thing, such as the color or the TV standard, to show what a model really understands.

## Tier 1: Maintain a stable picture

Draw a steady screen. The TV expects 262 lines per frame, with a short signal at the top of each one. The model must get that count exactly right, every frame.

Challenges: solid red, blue, cycling colors, the European (PAL) TV standard, split left and right, split top and bottom, and rainbow colors across the screen in three patterns.

## Tier 2: Playfield

Draw large shapes with the 2600's background graphics: a checkerboard, a flag, a gate, stripes, tiles and words. The 2600 draws the left half of the screen, then mirrors or repeats it, so the model has to plan around that.

## Tier 3: Objects

Draw a small ship at an exact spot. The 2600 has only five small objects: two players, two missiles and a ball. Placing one means writing to the chip at the moment the TV beam passes that spot.

Challenges: a ball, a missile, two or four objects, flicker, moving objects, paddles and more.

## Coming later

- **Tier 4, Input:** move an object with the joystick or paddle.
- **Tier 5, Collision:** notice when two objects touch, and react.
- **Tier 6, Sound:** play a given tone, then a short tune.
- **Tier 7, Text and numbers:** draw numbers that change.
- **Tier 8, Simple games:** Pong and a two-player shooter.

Tiers 4 to 8 need checks that press buttons, listen to the sound or watch over time.

## How a check works

Each task has a reference program that passes, and a list of rules the picture must follow. For example: the screen is red on lines 40 to 231, and black everywhere else. A program passes when every rule holds on every frame, from 100 different random start-up states. The check is automatic: no one judges the picture by eye.

# Design

Design tasks give the model creative input, such as a subject or a theme, and ask for something that works on the 2600. There is no single right answer, so results are scored on several dimensions rather than passed or failed. Examples are fidelity to the prompt (do other AIs recognize the subject?) and authorship (can you tell which model made it?). Each level picks the dimensions that suit it. The levels are listed below.

- **Level 1, Sprite art:** a tiny sprite of a person, a crab, a plumber, a frog and a robot. Other AIs describe each sprite, and we check whether they recognize the subject. We also test whether you can tell which model drew it. [More](design/character-study.md)
- **Level 2, Sound effects and music** (planned): sounds that suit a game. Tier 6 checks only that a program plays the right notes.
- **Level 3, Game concepts** (planned): game ideas that fit the machine, carried through to a working game.

# Tiers and task folders

The folders in `tasks/` still use the old numbers: Tier 1 is `t1` and `t2`, Tier 2 is `t3`, and Tier 3 is `t4`. The character study is in `t6`.
