# The tasks

The tasks come in two groups.

- **Technical competence:** handling well-defined programming tasks. These are grouped into eight tiers, one per skill. Each tier opens with a relatively simple canonical challenge. An experiment can run it first, as a gate, and skip the rest of the tier for a model that gets nowhere on it. Tier *N*'s challenges are in `tasks/tierN/`; see [Tiers and task folders](#tiers-and-task-folders). Passing them all shows a model knows the fundamentals, not that it has mastered the machine.
- **Design:** taking creative input and turning it into a working game or game element. See [Design](#design) at the end.

# Technical competence

Every challenge asks for a complete 2600 program. We build it, run it in an emulator for a set number of frames, and check what comes out. Each tier has a **canonical challenge** and others that each change one thing, such as the color or the TV standard, to show what a model really understands.

## Tier 1: Frame timing

Draw a steady screen. The TV expects 262 lines per frame, with a short signal at the top of each one. The model must get that count exactly right, every frame.

Challenges: solid red, blue, cycling colors, the European (PAL) TV standard, split left and right, split top and bottom, and rainbow colors across the screen in three patterns.

## Tier 2: Background graphics

Draw large shapes with the 2600's background graphics: a checkerboard, a flag, a gate, stripes, tiles, a word and two words. The 2600 draws the left half of the screen, then mirrors or repeats it, so the model has to plan around that.

## Tier 3: Sprite placement

Draw a small ship at an exact spot. The 2600 has only five small objects: two players, two missiles and a ball. Placing one means writing to the chip at the moment the TV beam passes that spot.

Challenges: a ball, a missile, two or four objects, flicker, moving objects, paddles, a ship in front of a background picture, and more.

## Tier 4: Controller input

Move a ship with the joystick. The check pushes the joystick in a fixed pattern and checks the ship's position on every frame, so the prompt says exactly how far the ship moves, where it stops, and on which frame a move shows.

Challenges: one ship on one joystick, and two ships on two joysticks.

## Tier 5: Collision detection

Steer a ship through a maze whose walls stop it. The ship must never be drawn over a wall.

## Tier 6: Sound

Play a short tune: five notes, then a rest, repeating. The check reads the sound chip's settings on every frame, so the prompt gives each note's exact setting and length.

Challenges: the tune alone, and the tune with a bouncing ball that makes a sound at each bounce.

## Tier 7: Text rendering

Draw the number 42 near the top of the screen. The prompt gives a font of ten digits, each a small grid of blocks, and says where each digit goes. The model has to turn each digit into rows of graphics. It also has to draw them only where asked: drawn with the background graphics, they would show again, repeated or mirrored, on the other half of the screen.

Challenges: the fixed number, a number that counts up every frame from 00 to 99 and starts again, and two players' scores in two colors, where a score below 10 leaves its tens place blank.

## Tier 8: Game loop

A paddle game: the player's paddle on the joystick against a computer paddle, with a ball and a hit sound. The check plays the game with a fixed pattern of joystick moves, so the prompt states every rule of play.

Challenges: against the computer, and two players on paddle controllers.

## Coming later

- **More text:** a short word in a font of letters.
- **More game challenges:** the full paddle game with scores and tunes, and a two-player shooter.

## How a check works

Each task has a reference program that passes, and a list of rules the picture must follow. For example: the screen is red on lines 40 to 231, and blanked or black everywhere else. Prompts name colors rather than giving their values, and a shade one step lighter or darker than the one in the rules also passes. Black means black exactly. A few challenges where the exact values are the point, such as the shades in Tier 1's color bands and Tier 2's words and checkerboard, still give them. A program passes when every rule holds on every frame, both from a cleared power-on state and from 100 random ones. A program that fails only by a line or two is recorded as a near miss, but it still fails. The check is automatic: no one judges the picture by eye.

How passes are counted across attempts, samples and challenges is explained in [results.md](results.md#how-scores-are-counted).

# Design

Design tasks give the model creative input, such as a subject or a theme, and ask for something that works on the 2600. There is no single right answer, so results are scored on several dimensions rather than passed or failed. Each level picks the dimensions that suit it. Level 1 uses these two:

- **Fidelity: does it show what was asked for?** (In progress.) Another AI model, the *describer*, looks at the sprite without seeing the prompt and says what it shows. We score how close that description is to the subject that was asked for. Sprites drawn by people, from the same prompt, show how well the describer can do at this size.
- **Authorship: could you tell which model made it?** (In progress.) We train a simple classifier on the sprites from every model in the run. Then we measure how often it names the right model for sprites it was not trained on, and compare that with guessing. High accuracy means the model has a recognizable style, or keeps drawing the same few sprites. Accuracy near chance means its sprites look like everyone else's. Authorship is a measure of how distinctive a model is, not of how good its drawings are.

The levels:

- **Level 1, Sprite art (`tasks/design1/`):** a tiny sprite of a person, a crab, a plumber, a frog and a robot. [More](design/character-study.md)
- **Level 2, Sound effects and music** (planned): sounds that suit a game. Tier 6 checks only that a program plays the right notes.
- **Level 3, Game concepts (`tasks/design3/`):** a whole game from a one-sentence idea, such as "a frog dodges traffic crossing a busy highway". The model replies with the game's name, a manual, a picture of the player's character and the program. Only the program is checked, and only that it assembles and holds a stable frame; how good the game is isn't scored yet. Each attempt keeps the name, the manual, the character picture and a screenshot, and `python -m tbd.eval.gamesheet` draws one image of an experiment's games.

# Tiers and task folders

Each tier is a folder in `tasks/`, and each challenge is a folder inside it. The canonical challenge is always `canonical/`.

| Tier or level | Folder | Challenges | From |
|---|---|---|---|
| Tier 1, Frame timing | `tasks/tier1/` | canonical, blue, cycle, pal, split-lr, split-tb, sweep, bands, sweep-bar | `t1`, and `t2` (whose `canonical` is now `sweep`) |
| Tier 2, Background graphics | `tasks/tier2/` | canonical, flag, gate, stripes, tiles, word, two-words | `t3` |
| Tier 3, Sprite placement | `tasks/tier3/` | canonical, ball, diagonal, flicker, four-objects, missile, paddles, two-colors-apart, two-colors-flicker, two-colors-sides, vertical, zones, ship-in-front | `t4`, and racer's objects-3a-player |
| Tier 4, Controller input | `tasks/tier4/` | canonical, two-joysticks | racer's input-6a, input-7a |
| Tier 5, Collision detection | `tasks/tier5/` | canonical | racer's game-7b |
| Tier 6, Sound | `tasks/tier6/` | canonical, ball-and-tune | racer's audio-4a, audio-4b |
| Tier 7, Text rendering | `tasks/tier7/` | canonical, counter, two-scores | written for tbd, from racer's game-6c score display |
| Tier 8, Game loop | `tasks/tier8/` | canonical, two-paddles | racer's game-6b, game-7d |
| Design level 1, Sprite art | `tasks/design1/` | canonical (a person), crab, frog, plumber, robot | `t6` |
| Design level 3, Game concepts | `tasks/design3/` | canonical (a frog and traffic), caveman, robot | written for tbd; `prompt.template.txt` makes a prompt from any idea; the demo's `prompt-foe.template.txt` also asks for a foe picture |

The tasks written before the tiers are kept, unchanged, in `tasks/archive/2026-12/`, under their old ids `t1` to `t7`. Experiment definitions and saved runs that use those ids still work: an id with no folder in `tasks/` is looked up in the archive. Each copy in the tier folders has the same prompt and check files as its original. `t7`, a batari Basic game, has no copy yet.
