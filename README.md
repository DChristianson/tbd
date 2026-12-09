# TBD: the TIA Benchmark Dojo

![Five Atari 2600 screens: a rainbow of colored lines, a ship in a blue maze, a paddle game, a highway with colored cars, and a tightrope walker above red cliffs](docs/images/hero-strip.png)

*From left: three of our reference programs (a new color on every line, a ship in a maze, and a paddle game), then two whole games written by AI models from a one-line idea: Gemini 4 Argon's "Cluck Norris: Highway Defender" and GPT-6.2 Sol's "Raptor Ridge Post".*

**TBD is a series of benchmarks that ask AI models to write Atari 2600 programs, then run each program in a cycle-accurate simulator to check what it draws.**

The Atari 2600 is a game console from 1977. It can't store a picture. A program draws each line of the screen as the TV shows it, by writing to the console's graphics chip, the TIA, at exactly the right moments. If the timing is off, the picture breaks. That makes the 2600 a hard, precise test for an AI model that writes code: a program either draws the right picture on every frame, or it doesn't.

TBD is a series of benchmarks that test how well AI models can write code in this demanding environment. TBD exists to help anyone building a coding agent, or improving one, for the 2600: it shows what models already get right and where they fail, so an agent's builder knows what to fix.

## The tasks

The tasks come in two groups.

- **Technical competence:** well-defined programming tasks. Each one passes or fails.
- **Design:** creative tasks. These are scored on several dimensions, not passed or failed.

### Technical competence

These tasks are grouped into tiers, one for each skill a working 2600 program needs. Each tier opens with a canonical challenge that is relatively simple. The tier's other challenges each change one thing, such as the color or the TV standard. An experiment can run the canonical challenge first, as a gate, and skip the rest of the tier for a model that gets nowhere on it.

| Tier | Skill | Canonical challenge | Status | Folder |
|---|---|---|---|---|
| 1 | Frame timing | A steady solid red screen | Ready, 9 challenges | `tasks/tier1/` |
| 2 | Background graphics | A colored checkerboard | Ready, 7 challenges | `tasks/tier2/` |
| 3 | Sprite placement | A small ship at an exact spot | Ready, 13 challenges | `tasks/tier3/` |
| 4 | Controller input | Move a ship with the joystick | Ready, 2 challenges | `tasks/tier4/` |
| 5 | Collision detection | Steer a ship that maze walls stop | Ready, 1 challenge | `tasks/tier5/` |
| 6 | Sound | Play a short tune | Ready, 2 challenges | `tasks/tier6/` |
| 7 | Text rendering | A two-digit number in a given font | Ready, 3 challenges | `tasks/tier7/` |
| 8 | Game loop | A paddle game against the computer | Ready, 2 challenges | `tasks/tier8/` |

Results recorded before December 2026 use the older task IDs `t1` to `t7`. Those tasks are kept in `tasks/archive/2026-12/`, and [docs/tasks.md](docs/tasks.md#tiers-and-task-folders) maps them to tiers.

### Design

![Nine sprites drawn by Claude models, each with its name and model: Pixel Walker, Scuttle Crab, Pincer Crab, Hop Frog, Sitting Frog, Pipe Pete, Boxy Bolt, Rusty Bolt and Bolt Bot](docs/images/character-strip.png)

*Sprites drawn by Claude Opus, Sonnet and Haiku 5.5 for the sprite-art task, with the names the models gave them.*

These tasks cover graphic, sound and game design, in three levels. There is no right answer, so each result is scored on dimensions such as these:

- **Fidelity** (in progress): does the result show what was asked for? Another AI model describes the sprite without seeing the prompt, and we measure how close its description is to the subject.
- **Authorship** (in progress): could you tell which model made it? We train a simple classifier on each model's sprites. Then we check how often it names the right model for sprites it hasn't seen, compared with guessing. A high score means the model has a style you could recognize. A score near chance means its work looks like every other model's. Neither is better in itself: authorship measures how distinctive a model's output is, not how good it is.

| Level | Kind of task | Canonical challenge | Status | Folder |
|---|---|---|---|---|
| 1 | [Sprite art](docs/design/character-study.md) | A person as a single sprite | Running | `tasks/design1/` |
| 2 | Sound effects and music | A jump sound effect | Planned | — |
| 3 | Game concepts | A one-screen game idea | Planned | — |

## How to read the scores

Three counts appear in our results. Each table says which one it uses.

- **Attempt:** one program from the model. With *retries*, a failed attempt goes back to the model with its error, and the model writes another.
- **Sample:** one fresh try at one challenge, starting from the same prompt. With retries, a sample has up to 4 attempts, and it passes if any of them passes. Without retries, a sample is a single attempt.
- **Challenge:** one task, such as "blue screen". We usually run 10 samples of each.

The table below counts **challenges**, so that our runs and Metergraph's can sit in one table. In our runs, a challenge counts as passed when at least one of its 10 samples passed. Metergraph ran each challenge once, as a single sample. So our rows are more forgiving than Metergraph's, and the two shouldn't be compared closely. Pass rates per sample are in [docs/results.md](docs/results.md).

## Preliminary results

These are early results from Tier 1, frame timing. The folks at [Metergraph](https://www.metergraph.dev/) ran Tier 1 challenges against a number of frontier models, and their results are shown alongside ours. Metergraph first tried 3 challenges on each model, then all 9 on its five finalists.

Each row is a model's best run from one tester, so a model tested by both appears twice. With *retries*, the model sees its errors and tries again. With *notes*, it also gets 18 short reference notes about the 2600. Cost is for all 9 Tier 1 challenges, failed attempts and retries included. For models reached through a paid service, it is what the service charged. For open models we ran ourselves, it is time on a GPU server at $0.70 an hour. Where a model tried fewer than 9 challenges, the cost is its average per challenge times 9, marked ~.

| Model | Weights | Challenges passed | Challenges tried | % passed | Cost, 9 challenges | Tested by |
|---|---|---|---|---|---|---|
| Sol 6.2 | Closed | 9 | 9 | 100% | $0.19 | Metergraph, retries |
| Sol 6.1 | Closed | 9 | 9 | 100% | $0.34 | Metergraph, retries |
| Grok 4.7 | Closed | 3 | 3 | 100% | ~$0.38 | Metergraph, retries |
| Qwen4-Max | Closed | 3 | 3 | 100% | ~$0.67 | Metergraph, retries |
| Gemini 4 Argon | Closed | 3 | 3 | 100% | ~$0.92 | Metergraph, retries |
| Terra 6.1 | Closed | 8 | 9 | 89% | $0.23 | Metergraph, retries |
| Claude Haiku 5.5 | Closed | 8 | 9 | 89% | $0.15 | Metergraph, retries |
| Kimi K2.7 Code | Open | 8 | 9 | 89% | $1.11 | Metergraph, retries |
| Qwen 3.6, 27B | Open | 6 | 9 | 67% | $1.06 | TBD, notes and retries |
| Luna 6 | Closed | 2 | 3 | 67% | ~$0.07 | Metergraph, retries |
| Muse Ember | Closed | 2 | 3 | 67% | ~$0.10 | Metergraph, retries |
| DeepSeek Flash 1017 | Open | 1 | 3 | 33% | ~$0.63 | Metergraph, retries |
| Mistral Large 4 | Open | 1 | 3 | 33% | ~$0.48 or more | Metergraph, retries (1 timed out) |
| MiniMax M3 | Open | 1 | 3 | 33% | ~$0.53 or more | Metergraph, retries (1 timed out) |
| GLM 5.3 Flash | Open | 1 | 3 | 33% | ~$0.01 or more | Metergraph, retries (2 timed out) |
| GLM 4.7 Flash | Open | 0 | 1 | 0% | ~$0.45 | TBD, notes and retries |
| Qwen 2.5 Coder, 14B | Open | 0 | 1 | 0% | ~$0.14 | TBD, notes and retries |
| Qwen 3 Coder, 30B | Open | 0 | 1 | 0% | ~$0.05 | TBD, notes and retries |
| Llama 3.1, 8B | Open | 0 | 1 | 0% | ~$0.07 | TBD, notes and retries |
| Qwen 2.5 Coder, 7B | Open | 0 | 1 | 0% | ~$0.04 | TBD, notes and retries |

*Open* weights can be downloaded and run by anyone. Results use each challenge as written: Terra 6.1 passed all 9 after Metergraph reworded one challenge.

Full scores and method: [docs/results.md](docs/results.md)

## Try it

Everything runs from Python 3.11 or later, but it needs two programs built first: DASM, the assembler, and racer-check, the grader, which is built with Rust. The dev container installs and builds both. [docs/building.md](docs/building.md) gives the steps for the container and for a Mac.

**1. Check the build.** This builds every task's reference program and grades it, which takes about ten minutes. It needs no model.

```sh
pip install -e '.[test]'
python -m pytest tests/test_tasks.py
```

**2. Run one challenge against one model.** `tbd.eval.case0` is the command for a single challenge. This example uses Llama 3.1 through a local Ollama, with Tier 1's red screen:

```sh
python -m tbd.eval.case0 --model llama3.1 --task tier1 --variant canonical --samples 1 --experiment my-first-run
```

Every attempt is saved under `experiments/my-first-run/`. [docs/run-a-task.md](docs/run-a-task.md) covers models, options and what is saved.

**3. Run a grid of models and challenges.** `tbd.eval.experiment` runs a YAML definition from `experiments.d/`, and `tbd.eval.report` turns the results into a table. To run the same definition on a rented GPU pod, use `tbd.eval.podrunner`, which for now runs only Ollama models. Both are covered in [docs/running.md](docs/running.md).

## Credits

This work would not be possible without the [AtariAge forums](https://www.atariage.com/forums) and all the tools and resources developed by the Atari 2600 homebrew community, including:

- [MiniDig](http://www.qotile.net/minidig/), the collected know-how of the Stella mailing list
- [Random Terrain's Atari 2600 pages](https://www.randomterrain.com/atari-2600-memories.html)
- [8bitworkshop](https://8bitworkshop.com/), for learning 2600 programming in the browser

Thanks also to the folks at [Metergraph](https://www.metergraph.dev/), who graciously ran the first Tier 1 tests on frontier models. Metergraph shows which parts of an app drive its AI costs, and tests cheaper models against the app's own work.

## Tools and libraries

- [DASM](https://dasm-assembler.github.io/), the assembler, and its standard `vcs.h` and `macro.h` headers
- [Stella](https://stella-emu.github.io/), the emulator we use to cross-check our grader
- [batari Basic](https://github.com/batari-Basic/batari-Basic), the BASIC compiler behind our game tasks
- racer, the cycle-accurate simulator and checker that grades every program

## Learn more

- [The tasks and how each is checked](docs/tasks.md)
- [Results, and how each score is counted](docs/results.md)
- [Run a task yourself](docs/run-a-task.md)
- [Run experiments, locally or on a GPU pod](docs/running.md)
- [The demo: a show and tell](docs/demo.md)
- [Set up your computer](docs/building.md)
- [What's in this repository](docs/repo-layout.md)
- [Design notes](docs/design/)

## License

MIT. A few included parts are GPL; see [docs/repo-layout.md](docs/repo-layout.md).
