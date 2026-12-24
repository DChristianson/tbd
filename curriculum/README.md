# Curriculum

The curriculum tracks which models we are training, which technical tier each
one has reached, and what their runs have taught us. Before it existed, results
lived in local experiment folders and in tables written by hand in
`docs/results.md`, so nobody could see at a glance where each model stood.

Everything here is a file in git, so every change goes through a PR and keeps
its history. The published page, built from these files, is the
[leaderboard](https://dchristianson.github.io/tbd/leaderboard/).

The work that builds and runs the curriculum is tracked in the beads epic
`tbd-kip`.

## Files

| File | Edited by | What it holds |
|---|---|---|
| `models.toml` | people, by PR; status and tier only through `python -m tbd.curriculum.promote` | The roster: every model we track, its status and its current tier |
| `findings.toml` | the review loop, by PR | What a review learned from a training cycle, with evidence |
| `external.toml` | people, by PR | Results that others measured, shown beside ours and never pooled with them |
| `policy.toml` | people, by PR | The promotion bar, the stop rule, the budget caps, the scout's filters and the settings of curriculum runs |
| `standings.json`, `standings.md` | `python -m tbd.curriculum.standings` | Every roster model's scores, computed from saved runs. Never edit them by hand |

The loaders in `src/tbd/curriculum/roster.py` validate all four hand-edited files, and
`tests/test_curriculum.py` runs them on every PR, so a bad edit fails a test
before it reaches a run.

### models.toml

```toml
[[model]]
id = "qwen3.6-27b"               # lower case, digits, '.' and '-'; unique
name = "Qwen 3.6, 27B"           # as readers see it
open_weights = true
runs_as = ["qwen3.6:27b"]        # every model string saved runs record for it
status = "student"               # candidate | student | stopped | graduated
tier = 1                         # the tier it is training on, 1 to 8
since = 2026-12-01               # when it took this status
decided_by = "tbd-kip.4"         # the bead or PR that decided it
note = "optional, one line"
run = { provider = "ollama", model = "qwen3.6:27b" }   # how to run it
via.runpod = { provider = "runpod", model = "qwen3.6:27b" }  # other routes, optional
price = { input = 2.0, output = 10.0 }   # a paid model's dollars per million tokens
```

- A **candidate** is waiting for a person to approve training it.
- A **student** is training on its tier.
- A **stopped** model has stopped responding to new facts and harness changes
  at its tier, under the stop rule in `policy.toml`.
- A **graduated** model has met the promotion bar on the highest tier.

`runs_as` connects the roster to saved runs. The same model can appear under
several strings, such as `claude-haiku-5-5` through the Anthropic API and
`anthropic/claude-haiku-5.5` through OpenRouter. A string may belong to only
one model. If a saved technical run names a model string that no entry lists,
the standings command stops with an error, so that the roster cannot silently
leave a model out.

`run` says how to run the model. It is a model entry of an experiment
definition: a provider, a model string from `runs_as`, and settings the model
needs wherever it runs, such as `base_url` and `api_key_env` (the name of the
variable that holds the key, never the key). `via.<name>` tables are other
routes to the same model, such as `via.openrouter` for a Claude model whose
`run` uses the Anthropic API. Settings that depend on the experiment, such as
`max_tokens` or `samples`, belong in the definition rather than here. For
curriculum runs they come from `policy.toml`'s `[plan]` (see "Writing a run
definition" below).

`price` is what a paid model costs, in dollars per million input and output
tokens. A paid model is one whose requests are billed per token: the
Anthropic API, or OpenRouter. Every paid model needs a price, because a run
with a spending cap checks each request's most possible cost against the cap
before sending it (`tbd.eval.spend`). One price serves all of a model's
routes; the prices here are from OpenRouter's listing, which for Claude
matches Anthropic's own.

An experiment definition or `demo/pool.yaml` names a roster model instead of
repeating its entry: `{ roster: claude-opus-5.5 }`, or
`{ roster: claude-haiku-5.5, via: openrouter, max_tokens: 64000 }`. The
reference resolves to the roster's table with the settings beside it laid
over it. It can't change the provider or the model string, because that would
be a different model; add a `via` table for that. A resolved entry counts as a
per-model entry, so its settings override the definition's top-level ones.
Every job still records its full resolved settings in its `config.json`, so a
later change to the roster doesn't change what a saved run says it ran.

### findings.toml

```toml
[[finding]]
id = "N001"                       # N + digits, never reused
models = ["qwen3.6-27b"]          # roster ids
tier = 1
kind = "failure"                  # failure | success
pattern = "One sentence on what the programs did."
evidence = ["<experiment>/<run>/<job>/sample-03/attempt-2"]   # at least one
outcome = "open"                  # open | fact:F019 | bead:tbd-xxx | dropped: <reason>
```

A finding must cite saved attempts. Its outcome records what came of it: a
fact, a bead for a harness change, or the reason it was dropped.

### external.toml

Each `[[result]]` names a roster model, the source and date, the tier, the
challenges passed out of those tried, and how many samples and attempts each
challenge had. These results come from someone else's setup, so the page
shows them in their own table.

## How standings are computed

```bash
python -m tbd.curriculum.standings --experiments <path to experiments/>
```

The command reads every saved job, keeps the technical tier challenges, and
writes `standings.json` and `standings.md`. Three of its rules are choices that
a reviewer should know about:

- **Every attempt is regraded under today's checks.** A check file can change
  after a run. For example, the checks started to accept black outside the
  picture on 5 Dec 2026. Standings compare models under one set of rules, so
  the command grades each attempt's saved program again. An attempt that timed
  out or hit a server error stays failed. Regrades are cached under
  `experiments/_curriculum/`, so a second run only grades what is new.
- **Old task ids count only when the prompt is unchanged.** A run of an
  archived id, such as `t1/blue` or `t2/canonical`, counts towards the tier
  challenge whose prompt is byte for byte the same (`tier1/blue`,
  `tier1/sweep`). A run whose prompt has since changed is left out, because
  its model answered a different question.
- **Conditions are never pooled.** A condition is the mode (first try or
  retries), the number of attempts, the notes given with their snapshot, and
  whether the syntax fixer was on. Runs that share a condition are pooled even
  if other settings differ, such as the context size or the machine.

A challenge counts as passed when any of its samples passed. A condition
**meets the promotion bar** for a tier when it passes the tier's canonical
challenge and at least `min_share` of the tier's challenges. The page and
`standings.md` show each model's best condition on its current tier.

Experiment folders that match `exclude_experiments` in `policy.toml` are left
out. These are the dry runs, which check a configuration with a sample or two.

## Changing a model's status

A person decides when a model moves; a command makes the change, so that it is
made the same way every time:

```bash
python -m tbd.curriculum.promote promote qwen3.6-27b --decided-by tbd-kip.42 --pr
python -m tbd.curriculum.promote admit claude-fable-5.2 --decided-by "PR #130" --pr
python -m tbd.curriculum.promote recommend
```

`--decided-by` names the bead or PR where the person recorded the decision.
It becomes the entry's `decided_by`, so the roster always points at the
reason for a model's status.

- **promote** reads the committed `standings.json`. It moves a student up past
  every consecutive tier, from its current one, where some condition meets the
  promotion bar. A model that meets the bar on the last tier graduates. If the
  bar isn't met on the current tier, the command changes nothing and prints
  the best condition's numbers and what the bar needs.
- **admit** makes a candidate a student. A candidate can't be promoted until
  it is admitted, because a candidate is waiting for a person to approve
  training it.
- **recommend** runs the same check over every student and candidate, and
  lists who would move and to which tier, with the numbers and the commands
  to run. It changes nothing; the person decides from the list. A candidate is
  checked as if admitted and listed as needing admission first. With `--pr`,
  each change is made on origin/main, so run a candidate's `promote` after its
  `admit` PR has merged. `--json` prints the list for the review loop
  (`tbd-kip.10`), which is meant to file a decision bead for each entry.

The command refuses standings whose list of tier challenges differs from
`tasks/`; regenerate the standings first. It recomputes the bar from the
standings' per-challenge results under today's `policy.toml`, so a change to
the bar applies at once. It changes only the entry's `status`, `tier`, `since`
and `decided_by` lines. Before writing, it reloads the edited file and checks
that nothing else changed.

Without `--pr` the command edits `models.toml` in place. With `--pr` it works
on origin/main's files in a temporary worktree: it makes the change there,
commits only `models.toml` on a new branch, pushes it and opens a PR whose
body shows the numbers behind the change. The checkout it was run from is
never touched, so a failed push leaves nothing to undo.

There is no command for stopping a model yet. The stop rule counts training
cycles without a gain, and no record of training cycles exists until the
training planner and review loop are built (beads `tbd-kip.9` and
`tbd-kip.10`).

## Writing a run definition

```bash
python -m tbd.curriculum.plan claude-opus-5.5 --tier 2
python -m tbd.curriculum.plan claude-haiku-5.5 --tier 1 --unpassed
```

The command writes two experiment definitions to `experiments.d/`: the run,
`curriculum-<id>-tier<N>-<date>.yaml`, and a dry run beside it ending
`-dry.yaml`, which sends exactly one request (one sample of the canonical
challenge, with no retries) to inspect before the run's samples are spent. Run them with `python -m tbd.eval.experiment` as usual.

Every setting comes from this folder, not from whoever runs the command; the
caller chooses only the model, the tier, the route (`--via`), whether to
narrow the challenges (`--unpassed`) and the cap. That
way, two definitions for the same model and tier are the same, so their scores
can be compared. The training planner and the ladder (beads `tbd-kip.9` and
`tbd-kip.13`) are meant to write their definitions with it.

- From `models.toml`: the model's `run` table, or a `via` route with `--via`.
- From `policy.toml`:
  - `[training]` gives the samples and retries.
  - `[plan]` gives the fact condition, the mode, the seed and the temperature.
  - `[plan.provider.<provider>]` gives the settings for how the model is
    served, such as `max_tokens`. `[plan.model.<id>]` overrides them for one
    model.
  - `[budget]`'s `per_run_usd` is the spending cap. `--budget-usd` changes the
    cap and nothing else.

`--unpassed` keeps only the tier's challenges that the model hasn't passed in
every sample of a full run under this same condition, according to the
committed `standings.json`. The condition includes the fact snapshot, so when a
fact changes, every challenge runs again. That rerun is what measures whether
the fact helped.

The command checks each definition with the experiment runner's own parser
before writing it, so it never writes one the runner would reject. It never
overwrites an existing file.

## Publishing

`.github/workflows/pages.yml` builds the whole Pages site on every push to
`main` that changes `docs/`, `curriculum/` or `src/tbd/curriculum/`. It builds
`docs/` with Jekyll, as Pages did when it served that folder directly, so the
existing pages keep their URLs. It then adds the leaderboard at
`/tbd/leaderboard/` with `python -m tbd.curriculum.site`, and the page carries
the same analytics tag as the other pages. On a pull request the workflow
builds the site without deploying it. The leaderboard is built only from the
committed files in this folder, so the workflow needs no tools, secrets or
saved runs. `standings.json` holds scores, condition labels and
experiment names. It holds no prompts, replies, endpoints or keys.

## Credits

Thanks to the Atari 2600 homebrew community, whose knowledge this work builds
on, and to the projects it depends on: DASM, Stella, batari Basic, and racer
and its contributors, whose checker grades every attempt. Thanks also to
Metergraph for testing independently.
