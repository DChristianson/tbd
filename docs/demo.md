# The demo: a show and tell

The demo lets you set up an experiment in one page and watch frontier models write whole Atari 2600 games. For each game, a model writes a name, a manual, a picture of the player's character and the foe, and a 6502 assembly program that must assemble and hold a stable 262-line frame. The games appear in a 3D cube as they finish, and each one opens to be read, played or downloaded. A game that fails goes to a debugging agent, which says what went wrong and what would help the model next time.

This page is for a one-on-one show and tell: one person at the keyboard, one watching. It walks through one run of **one idea, three models and three samples**, which makes nine games.

## What runs where

| Process | Where | What it does |
|---|---|---|
| Pod agent | dev container | Sends each game's prompt to its model, assembles and checks the program, and keeps every attempt (`tbd.eval.podagent`) |
| Demo server | dev container | Serves the page, starts runs on the agent, collects the games as they finish, and queues failures for the debugger (`tbd.demo.server`) |
| Debugging worker | the Mac (optional) | Runs Claude Code in a sandbox container on each queued failure (`python -m tbd.demo.debug work`) |

The models are hosted ones reached through OpenRouter (`demo/pool.yaml`): Sol 6.2 (OpenAI), Gemini 4 Argon (Google) and Haiku 5.5 (Anthropic). So the agent needs no GPU, and one machine runs all nine games at once. Everything is saved under `experiments/<run id>/`, and a run is never overwritten.

## Before you start

- **OpenRouter credit.** OpenRouter holds back, for every request in flight, the most that request could cost: its `max_tokens` at the model's output price. Nine games at once need less than the 27-game runs that hit HTTP 402 ("would exceed your available credits"), but check the balance anyway. Haiku's cap is 64,000 tokens.
- **Spending cap.** Each run may spend at most `budget_usd` from `demo/pool.yaml` on each agent ($10; the costliest run so far spent $2.87). A request is sent only if its most possible cost (its whole `max_tokens` at the model's output price) fits in what is left, counting the requests already in flight, so a run can't pass the cap. A game whose next request doesn't fit stops there. A viewer's run settings can't change it.
- **The key** is in `.env.openrouter` at the checkout's root, as `TBD_OPENROUTER_API_KEY`.
- **For the debugger:** the setup on the Mac is done (`docker/debugger/setup-mac.sh`), and Docker Desktop is running.

## Start it

In the dev container, start the pod agent in one terminal:

```sh
set -a; . ./.env.openrouter; set +a
export TBD_AGENT_TOKEN=<any secret>
python -m tbd.eval.podagent --workdir tmp/agent --host 127.0.0.1 --port 8765
```

Start the demo server in a second terminal. It needs the same agent token:

```sh
export TBD_AGENT_TOKEN=<the same secret>
python -m tbd.demo.server --pool demo/pool.yaml
```

Then open http://127.0.0.1:8700/. VS Code forwards the port out of the container.

To have failures debugged as they happen, start the worker on the Mac too, in the checkout:

```sh
source .venv/bin/activate
export CLAUDE_CODE_OAUTH_TOKEN=<from claude setup-token>
python -m tbd.demo.debug work --debugger demo/debugger.yaml
```

The worker takes one failure at a time by default. Each runs in its own container and starts with no memory of the ones before it.

## The run

1. **The idea.** The page offers three game ideas. Keep one and untick the other two (the checkbox is in each card's heading). An idea is a sentence made from a character, an action, a foe, a second action and a place. Pick from the menus, press Randomize, or write the sentence yourself.
2. **The models.** Leave all three model lists set, one model each.
3. **The run settings.** Samples of each game: 3. The count line should read "1 idea × 3 models × 3 samples = 9 games". Leave retries, the time limit and reference notes at their defaults (1 retry, 8 minutes, no notes) unless you want to show them.
4. **Run experiment.** The page switches to the cube.

## What to show

- **The cube.** Ideas are rows, models are columns, and the three samples go back in depth. A cell pulses while its game runs. Then it shows a picture of the game half a second in (frame 30), with a border for its result:
  - green: it passed the check;
  - yellow: it runs but fails the check;
  - red: no ROM, because the program didn't assemble or there was no program.

  Drag to turn the cube, and scroll to zoom.
- **The inspector.** Click a game to open it. It shows the game's name, its manual, the model's pictures of the character and the foe, and each attempt with its result.
  - **Play** runs the game in the browser (Stellerator, from 6502.ts). Arrows or WASD move, and Space or V fires.
  - **Download** gets the ROM, or every file of the game.
- **A playthrough for the debugger.** In the play view, "Record a playthrough for the debugger" restarts the game. As you play, say what you see, for example "the frog walks straight through the cars". "Stop and send" queues your inputs and your words. Speech recognition needs Chrome, Edge or Safari.
- **The debugger.** The left column, under the legend, lists the run's requests to the debugging agent:
  - every game with no ROM, posted as soon as it finishes;
  - every playthrough you sent.

  Open a request to see its diagnosis and what it recommends:
  - **Facts:** notes for compile errors and visual bugs. Each comes with a fixed program, which the server assembles and checks itself.
  - **Prompt changes:** for design problems.
  - **Can't be fixed:** the reason.

  A fix that replaces most of the model's program is flagged, because it may not show what the model got wrong.

## Open a saved run

Every run is listed under "Saved runs" on the first page, newest first. A saved run opens with nothing else running: the page reads it from its folder, so it needs no agent and no network.

## Stop

- Press Ctrl-C in the agent's terminal, in the server's terminal and in the worker's terminal.
- "Stop the run" on the cube page ends a run that is still going. The games that finished are kept.
- If you stop the worker while it is running a request, that request's container is stopped and the request is marked failed. It isn't run again unless you queue it again.

## Times to expect

To fill in after the first run:

| Model | Time for one game | Passed (of 3) |
|---|---|---|
| Sol 6.2 | | |
| Gemini 4 Argon | | |
| Haiku 5.5 | | |
| Debugger, one request | | |

## Credits

The demo stands on other people's work, and we thank them:

- **DASM**, the 6502 assembler every program is built with.
- **racer** and its contributors, for racer-check, which checks every game's frame.
- **6502.ts and Stellerator**, the emulator the games play in, in the browser.
- **Stella**, the reference emulator the tests check graded programs against.
- **The Atari 2600 homebrew community**, whose documents and examples taught everyone who writes for this machine. That includes the models.
- **Metergraph** and other independent testers, whose model comparisons picked the models in the pool.
