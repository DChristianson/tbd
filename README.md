# TBD: the TIAxAI Benchmark Dojo

**How well can AI write working Atari 2600 programs?**

TBD measures how well AI models write programs for the Atari 2600, a game console from 1977. The 2600 can't store a picture. A program draws each line of the screen as the TV shows it, by writing to the console's graphics chip, the TIA, at exactly the right moments. If the timing is off, the picture breaks. Working within those limits makes coding for the 2600 as much a creative endeavor as a technical challenge.

## The tasks

The tasks come in two groups.

- **Technical competence:** handling well-defined programming tasks.
- **Design:** taking creative input and turning it into a working game or game element.

### Technical competence

These tasks are grouped into tiers, one for each skill a working 2600 program needs. Each tier opens with a canonical challenge that is relatively simple. A model tries a tier's other challenges only after passing its canonical one.

| Tier | Task Types | Canonical challenge | Status |
|---|---|---|---|
| 1 | Frame timing | A steady solid red screen | Ready, 9 challenges |
| 2 | Background graphics | A colored checkerboard | Ready, 7 challenges |
| 3 | Sprite placement | A small ship at an exact spot | Ready, 12 challenges |
| 4 | Controller input | Move an object with the joystick | Planned |
| 5 | Collision detection | Detect two objects touching | Planned |
| 6 | Sound | Play a single tone | Planned |
| 7 | Text rendering | Show a changing number | Planned |
| 8 | Game loop | Pong | Planned |

### Design

These tasks cover graphic, sound and game design, in three levels. Design is subjective, so there is no single pass mark. Each result is scored on several dimensions, such as how faithful it is to the prompt and whether it can be told apart from other models' work.

| Level | Task Types | Canonical challenge | Status |
|---|---|---|---|
| 1 | [Sprite art](docs/design/character-study.md) | A person as a single sprite | Running |
| 2 | Sound effects and music | A jump sound effect | Planned |
| 3 | Game concepts | A one-screen game idea | Planned |

## Latest results

All results so far are for Tier 1. The table counts the Tier 1 challenges each model tried and passed, out of 9.

| Model | Weights | Cost | Passed | Tried | % passed | Tested by |
|---|---|---|---|---|---|---|
| Sol 6.2 | Closed | Paid | 9 | 9 | 100% | Metergraph, Dec 2026 |
| Sol 6.1 | Closed | Paid | 9 | 9 | 100% | Metergraph, Dec 2026 |
| Terra 6.1 | Closed | Paid | 9 | 9 | 100% | Metergraph, Dec 2026 (one challenge reworded) |
| Claude Haiku 5.5 | Closed | Paid | 8 | 9 | 89% | Metergraph, Dec 2026 |
| Kimi K2.7 Code | Open | Free | 8 | 9 | 89% | Metergraph, Dec 2026 |
| Qwen 3.6, 27B | Open | Free | 4 | 6 | 67% | TIAxAI, Dec 2026 |
| Claude Opus 5.5 | Closed | Paid | 1 | 1 | 100% | TIAxAI, Nov 2026 |
| Qwen 2.5 Coder, 14B | Open | Free | 0 | 1 | 0% | TIAxAI, Dec 2026 |
| Qwen 3 Coder, 30B | Open | Free | 0 | 1 | 0% | TIAxAI, Dec 2026 |
| GLM 4.7 Flash | Open | Free | 0 | 1 | 0% | TIAxAI, Dec 2026 |
| Llama 3.1, 8B | Open | Free | 0 | 1 | 0% | TIAxAI, Dec 2026 |
| Qwen 2.5 Coder, 7B | Open | Free | 0 | 1 | 0% | TIAxAI, Dec 2026 |

*Open* weights can be downloaded and run by anyone. *Free* means free to download; *Paid* means use through a paid service. Kimi K2.7 Code is free to download but needs a large server to run.

Full scores and method: [docs/results.md](docs/results.md)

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
- [Run a task yourself](docs/run-a-task.md)
- [Run experiments, locally or on a GPU pod](docs/running.md)
- [Set up your computer](docs/building.md)
- [What's in this repository](docs/repo-layout.md)
- [Design notes](docs/design/)

## License

MIT. A few included parts are GPL; see [docs/repo-layout.md](docs/repo-layout.md).
