# Running a task

How to run one task against one model with `tbd.eval.case0`, and what it saves. Before any of these commands work, DASM and racer-check must be built: see [building.md](building.md).

## Which command to use

| You want to | Command | Guide |
|---|---|---|
| Check that the build works, with no model | `python -m pytest tests/test_tasks.py` | [building.md](building.md) |
| Run one challenge against one model | `python -m tbd.eval.case0` | this page |
| Run a grid of models and challenges from a YAML definition | `python -m tbd.eval.experiment` | [running.md](running.md) |
| Run that grid on a rented RunPod GPU | `python -m tbd.eval.podrunner` | [running.md](running.md) |
| Turn saved results into a table or an HTML page | `python -m tbd.eval.report` | [running.md](running.md) |
| Grade saved replies again after the grader changes | `python -m tbd.eval.regrade` | [below](#re-grading-saved-attempts) |

The command is called `case0` because the first task, the red screen, was once called Case 0. It runs any task.

## Run one challenge

```sh
python -m tbd.eval.case0 --model llama3.1 --samples 1 --experiment my-first-run
```

`--task` and `--variant` pick the task (default `tier1` / `canonical`, from
`tasks/tier1/canonical/`; old ids such as `t1` still work, see
[tasks.md](tasks.md)). Each sample sends the variant's `prompt.txt` as a single user message (no system
prompt, no other context unless `--facts` adds reference notes), pulls the program out of the reply, assembles it,
and checks it with `racer-check`.

## Models

**Local, through Ollama.** Ollama runs on the Mac, where it gets the GPU. The
container reaches it at `OLLAMA_HOST` (`http://host.docker.internal:11434`);
Ollama has to listen beyond localhost for that (`OLLAMA_HOST=0.0.0.0 ollama
serve`). Models over about 10 GB swap badly on a 16 GB Mac.

```sh
python -m tbd.eval.case0 --model qwen3.5 --think off --max-tokens 8192 --samples 2 --experiment qwen-try
```

**Claude, through the Anthropic API.** Set `TBD_ANTHROPIC_API_KEY`, not
`ANTHROPIC_API_KEY`: Claude Code in the container also reads the latter and
would switch to your key. To pass it into the container, export it on the Mac
and reopen the container.

```sh
python -m tbd.eval.case0 --provider anthropic --model claude-opus-5-5 --samples 5 --experiment claude-try
```

Claude takes no temperature or seed; thinking is on, with depth set by
`--effort` (default `high`). Each attempt records its cost.

## Options

| Option | Default | Meaning |
|---|---|---|
| `--samples N` | 10 | samples (independent requests) |
| `--facts` | `none` | `contributed`, `discovered`, `both` or `agent`: put that condition's facts from `facts/` before the prompt as a "Reference notes" block (see facts/README.md) |
| `--mode` | `one-shot` | or `tool-feedback`: on failure, the assembler or checker message goes back to the model, up to `--retries` (3) more attempts |
| `--max-tokens` | 4096 (Ollama), 64000 (Claude) | output cap, thinking included |
| `--timeout` | 600 | wall-clock seconds per request; output so far is kept |
| `--temperature`, `--seed` | 0.7, 42 | Ollama only; sample *n* uses seed + *n* |
| `--think on/off` | model default | Ollama reasoning models |
| `--effort` | `high` | Claude only |
| `--experiment` | timestamped | output folder name; must be new |

## Output

Runs are never overwritten or deleted. An existing experiment name is an
error.

```
experiments/<experiment>/manifest.json            git commit the run started from
experiments/<experiment>/jobs/<model>-tier1-canonical-none-<mode>/
    config.json          every setting, the prompt, the model's digest or ID
    metrics.json         status (running/completed/interrupted/failed), pass rate, near misses
    attempts.jsonl       one record per attempt
    sample-NN/attempt-N/
        request.json     exact request sent
        stream.jsonl.gz  every streamed chunk as it arrived, gzipped when the attempt ends
                         (python -m tbd.eval.compact does the same for older runs)
        response.json    the raw reply; response.md / thinking.md: its text
        prog.asm         the program extracted from the reply
        assemble.json    DASM's result
        check.*          the strict check file run and racer-check's JSON
                         (check-<property>-0xNN.*: re-run at an accepted color)
        relaxed.check.*  the relaxed tier, when the strict one failed
        attempt.json     the attempt record and its grade
```

## Grading

Each attempt gets one category: `pass`, `timing` or `output_mismatch` (ran
but failed a property), `assemble_error`, `no_code`, `truncated`, `timeout`,
`refusal`, `crash`, or `unsupported_opcode`.

- **Strict check**
  ([check.toml](../tasks/tier1/canonical/check.toml)):
  262-line frames; VSYNC starting on line 0 for 2 to 4 lines; nothing shown
  outside lines 40-231; every visible clock on those lines red. Red means
  `$42` to `$46`. A VSYNC of exactly 3 lines from the start of line 0 is also
  checked, but only recorded.
- **Relaxed tier**
  ([relaxed.check.toml](../tasks/tier1/canonical/relaxed.check.toml)):
  run when the strict check fails. 260-264 lines, and the 192-line red picture
  may start on lines 38-42. Failing strict and passing this is a **near
  miss**.

Every check runs from a zeroed power-on state and from 100 random ones.

## Re-grading saved attempts

When the grader changes, saved replies can be graded again without asking
the model again:

```sh
python -m tbd.eval.regrade experiments/<experiment>/jobs/<job>/sample-00/attempt-1
```

The new grade goes in a new `regrade-<time>/` folder inside the attempt,
with the grader's git commit. The original record isn't changed.

