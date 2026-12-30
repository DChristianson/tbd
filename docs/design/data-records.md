# Data records: what TBD owns, and how it is saved

TBD's results (the curriculum standings and the eval reports) are computed
from the files each run saves. A planned archive will publish those files to
anyone (bead tbd-kip.18, "Archive saved runs to a custom git ref"; beads are
the project's issue tracker). The files have to be trustworthy and readable
without the code that wrote them.

This page sets the rules every file TBD writes follows. It records which
code reads each file, and which readers a planned change to the files would
move. The schema of each file, field by field (what each field is, where it
comes from, and whether and how it is derived) belongs in the archive
review page, where each field's publishing decision is made (bead
tbd-kip.18, in progress).

**Terms.** An *experiment* is one run of a YAML definition from
`experiments.d/`, by the experiment runner (`tbd.eval.experiment`). It holds
*jobs*: one model on one task with one set of settings, each run by
`tbd.eval.case0`. A job runs several *samples*, independent tries at the
task. A sample makes up to a set number of *attempts*: after a failed
attempt, the grader's feedback is sent back to the model in the same
conversation and it tries again. The grader assembles the program with DASM
(the 6502 assembler) and checks what it draws with racer-check (TBD's
emulator-based checker).

TBD talks to models through four *clients*: Anthropic's, an
OpenAI-compatible one (used for OpenRouter), Ollama's (local or self-hosted
models) and RunPod's (Ollama models on RunPod's serverless GPUs, where each
request runs on one of RunPod's *workers*). Other tools mentioned here:

- the *curriculum* is a ladder of task tiers of rising difficulty; the
  *ladder* (`tbd.curriculum.ladder`) runs a model up it, one experiment per
  stage, and *standings* record the tier each model reached;
- the *pod runner* (`tbd.eval.podrunner`) runs experiments on a rented GPU
  machine (a *pod*), and a *pod agent* (`tbd.eval.podagent`) runs jobs on a
  pod for the demo;
- the *demo* (`tbd.demo`) plays models' games live. Its *debugger* hands a
  failed game to a debugging agent, and its *design report* scores a
  finished game's character and foe;
- *regrade* (`tbd.eval.regrade`) grades saved replies again with today's
  grader;
- *describe* (`tbd.eval.describe`) asks *describer* models what a sprite
  shows and scores the match with what was asked for (*fidelity*), and
  *authorship* (`tbd.eval.authorship`) scores which model drew a sprite.

## Why this page exists

The attempt files were designed on 15 November 2026 under a single rule:
save everything, never overwrite. The day before, the first baseline runs had
been deleted by mistake, and nothing of them was kept. The rule was applied
literally: each client dumped whatever its library returned, and
each cleaned value was kept next to a raw copy. Nobody decided which fields
TBD owns, what each file's schema is, or where the one copy of each fact
lives. Clients added later copied the first ones: the RunPod client, three
days later, copied the Ollama client's spread, and added an object of its own
beside it. The result, found while reviewing the fields the archive should
publish, on 30 December 2026:

- `stream.jsonl` for Anthropic runs holds nothing exactly as the server sent
  it. Every line is the Anthropic SDK's re-serialization of an event it parsed
  (`event.model_dump()`), which can add defaults and drop fields the SDK
  doesn't know. Some lines are objects the SDK builds itself. One of them, a running `snapshot` of the
  whole text, is repeated in every event: 535,480 characters were stored for a
  4,471-character reply.
- `response.json` holds SDK objects whole (`final_message`,
  `assistant_content`). For Ollama and RunPod runs, it spreads Ollama's last chunk
  into its own root (`{**final, ...}` in `models.ollama_chat` and
  `runpod_client.runpod_chat`), so provider
  keys and TBD keys share one namespace. Ollama's own `message` is already
  silently overwritten by TBD's.
- The whole reply text is stored ten times in an Anthropic attempt folder.
  The stream holds it five times: as deltas, as text events, as a running
  snapshot, as each finished block and in the final message the SDK builds.
  `response.json` holds it three times (`message.content`, `final_message`,
  `assistant_content`), and `response.md` and `attempt.json`'s `response`
  hold the rest. The job's `attempts.jsonl` holds an eleventh. Nothing
  records which copy is the source.

None of this broke a score. It does make the files hard to trust, to publish
and to change. Bead tbd-kip.24, "Bring the attempt files in line with the
data record rules", does that work.

## The rules

1. **Raw is raw.** What crosses a boundary (a model server's reply, a tool's
   output) is stored once, as received, by TBD code: the bytes the server or
   tool sent, before any library parses them. For a streamed reply, that means
   the lines of the stream itself (for Anthropic, the server-sent event lines),
   not a library's event objects. A library's own objects don't go into a raw
   file. If one is worth keeping, it goes to a file of its own, named as that
   library's output.
2. **TBD owns its records.** Every other file TBD writes has a declared
   schema: each field's name, type and meaning, and the code that writes it.
   Outside data enters only through an explicit field-by-field mapping, under
   names TBD chooses. Never spread a foreign dict (`{**x}`), never save a
   library object whole (`model_dump()`), and never pass a provider's object
   through whole under a TBD name. A provider field TBD needs (a token count,
   a cost) is mapped on its own. The rest stays in the raw file.
3. **One copy of each fact.** Every other place derives from it, by code that
   can regenerate it. The file's schema says so: each derived field names the
   file and path it comes from. A whole file kept for a reader's convenience
   (`response.md` for reading, the job's `attempts.jsonl` log) is listed in the
   schema as derived, with its source.
4. **Normalize at the boundary.** Nothing machine-specific enters a record.
   That means local paths, the names and addresses of machines TBD runs on,
   process ids, and RunPod's job, worker and endpoint ids or URLs. Names of
   public services (`openrouter.ai`) and TBD's own ids (experiment, job,
   sample, model) are not machine-specific. Tool output already goes through
   `tbd.tools.output.relative`, and the same rule applies to every other
   boundary.
5. **Tests enforce the schemas.** A test fails when code writes a field the
   schema doesn't declare, so a new field is a decision, not an accident. This
   applies to TBD's records. Raw files are exempt, because they hold what was
   received; their schema says only where they come from.

No file an attempt or a job recorded is changed once the job has finished.
Resuming an unfinished job appends to its files. The one
exception is the compact command (`tbd.eval.compact`), which gzips each
attempt's stream. Later tools may add files beside them without changing
them: regrade adds `regrade-<stamp>/` folders, the demo adds a design
report, and other outputs derived from an experiment are written into its
folder. "Who reads each file" lists them all.

From now on, a layout change must not make a reader handle two layouts
unless the difference is trivial. Any other case is decided on its own,
before the work starts. The section "What a layout change would move" lists
the cases known today. Readers that already handle older runs keep their
fallbacks: for streams saved before compaction, for config keys older jobs
lack, and for task ids whose folders moved to `tasks/archive/`.

## Who reads each file

Every file an experiment writes, who writes it, how it is written, and the
code that reads it afterwards, as of 30 December 2026 (commit 31d9cf7). The
writer's own tests are not counted as readers. "During the run" means the
file is read while the experiment is still going. "Saved runs" means it is
read later. "Both" means both.

This covers experiments run by `tbd.eval.experiment`. Demo run folders
(`experiments/<run>/` with `run.json`, `live/`, `agents/` and `debug/`) have
a layout of their own (`live/` holds what pod agents send while a game
runs, `agents/` each agent's finished results) and are not covered here. The demo does add one file
inside a job folder it holds: `design-report.json` in the sample folder,
written atomically by `demo/report.py`. `runs.run_state` checks that it
exists so the page can link it, `report.Reporter.ensure` copies it between
`live/` and `agents/`, and `debug._copy_inputs` copies it for the debugging
agent.

Some readers also accept a second job layout,
`experiments/<exp>/<run code>/jobs/<job>/`. case0 always writes
`<exp>/jobs/<job>/`. The second layout comes from the pod runner
(`tbd.eval.podrunner`), which syncs each pod launch's results under that
launch's run code (`TBD_RUN_CODE`, for example `20261201T2205Z-dc992a`).
Six saved experiments have it. `report.job_dirs` and
`catalog._game_job_dirs` read both layouts. `spend.history`,
`spend.Ledger.spent` and the ladder's dry-run check and summary look only at
`jobs/*`.

"No reader" means no code reads the file. People may still read it, and so
will the archive.

How a file is written matters when a run is killed partway:

- **once**: written one time.
- **append**: lines are only added, so a kill can cut off at most the last
  line.
- **atomic**: written to a temporary file and then renamed over the old one,
  so a reader sees the old version or the new one, never half of one.
- **overwritten**: truncated and written again in place. A kill during the
  write leaves a short or empty file (bead tbd-n6o, "response.md and thinking.md are
  overwritten in full every 20 stream events").
- **rebuilt**: the whole folder is deleted and written again. A kill partway
  leaves a partial folder.

### Experiment and job files

Paths are relative to `experiments/<experiment>/`.

| File | What it is | Written by | How | Code that reads it | Keys read | When |
|---|---|---|---|---|---|---|
| experiment.yaml | The experiment's YAML definition from `experiments.d/`, byte for byte, as first run | `experiment.record_definition` | once | `experiment.record_definition`, on a later run, to compare the definition | whole bytes | when the experiment is run again |
| experiment.<stamp>.yaml, jobs.<stamp>.json | A later, changed definition and its job list (stamp: the UTC time it was saved) | `experiment.record_definition`, when a later run's definition differs | once | no reader | | |
| jobs.json | Every job the first definition expands to, with its settings and the command line that runs it | `experiment.record_definition` | once | `ladder.experiment_status`; `podagent.jobs_status` | ladder: `job_id`; podagent: `job_id`, `model`, `task`, `variant`, `settings.samples` | during the run |
| manifest.json | TBD's git commit, the pod run code (on a pod) and the DASM and racer-check versions, recorded once per experiment | `case0.main`, first job only | once | no reader | | |
| jobs/*/config.json | The job's settings: model, task, sampling, limits, prompt, toolchain | `case0.main` | once | `report.load_job` and everything built on it; the catalog; the games sheet; compact; regrade; spend; the pod agent; the demo debugger (note 1) | see note 1 | both |
| jobs/*/model_template.txt | The chat template and default system prompt Ollama wraps messages in | `case0.main`, Ollama only | once | no reader | | |
| jobs/*/console.log | Everything the job printed | `jobrecords.console_log` | append | no reader | | |
| jobs/*/metrics.json | Job status, progress, pass counts and cost so far | `case0.write_metrics` | atomic | `report.load_job`; `experiment.job_state`, `gate_verdict`, `finish`; `ladder.experiment_status`, `_stale`; `compact.job_is_live`; `podagent.job_status` | `status`, `updated_at`, `pid`, `host`, `samples_planned`, `samples_done`, `error` | both |
| jobs/*/attempts.jsonl | One record per attempt: prompt, reply, grade, tokens, cost (the same record as each attempt.json) | `case0.run_job` | append | `report.load_job` (and everything built on it); `experiment._attempts` (gates; note 2); `case0.cost_metrics`; `spend.Ledger.spent` (the spending cap); `spend.history`; `podagent.job_status` (the demo's live progress); `ladder.dry_summary` | see note 2 | both |
| jobs/*/inflight.json | Cost ceiling of the request currently in flight | `spend.reserve`, before each request; deleted by `spend.release` after it | atomic | `spend.Ledger.spent` (the spending cap); `spend.abandon` | `usd`, `since`, `timeout_s`, `host`, `pid` | during the run |
| jobs/*/unlogged.jsonl | Cost ceilings of requests interrupted before their attempt was logged | `spend.abandon`, when a job ends mid-request | append | `spend.Ledger.spent` (the spending cap) | `cost_ceiling_usd` | during the run, and when it is resumed |
| .budget.lock (one per experiment) | Empty file locked so that jobs check the spending cap one at a time | `spend.locked` | once | used as a lock, never read | | during the run |

`ladder.experiment_status` and `podagent.jobs_status` read the first
`jobs.json`, never a stamped one.

### Attempt files

Paths are relative to `experiments/<experiment>/jobs/<job>/sample-NN/attempt-N/`.

| File | What it is | Written by | How | Code that reads it | Keys read | When |
|---|---|---|---|---|---|---|
| request.json | The request body sent to the provider | the model client | once | `debug._copy_inputs` | `$.messages` (note 4) | saved runs (demo) |
| stream.jsonl, then stream.jsonl.gz | The streamed reply, one line per event or chunk | the model client; gzipped by `compact.compress_stream` | append, then atomic | `compact.compress_stream` | whole file, to gzip and verify | end of the attempt, and the compact command |
| response.md | The reply text | the model client | **overwritten** every 20 events (RunPod: after every poll) | `regrade.regrade`; `ladder.dry_reply` (exists?); `ladder.dry_summary` (first 15 lines); `debug._copy_inputs` (copied for the debugging agent) | whole text | saved runs |
| thinking.md | The model's thinking text | the model client | **overwritten**, as response.md | no reader | | |
| response.json | The client's summary of the reply (text, stop reason, tokens, cost) plus provider fields | the model client | once | `report.attempt_timing` (note 5) | `$.eval_duration`, `$.total_duration`, `$.runpod.worker_id`, `$.runpod.delay_ms` | both |
| error.txt | Why the request failed | `case0.run_job` | once | `report_html.attempt_files` | whole text | saved runs |
| runpod_job.txt | RunPod's id for the request | `runpod_client` | once | no reader | | |
| runpod_status.json | RunPod's status for the request | `runpod_client.job_status` | **overwritten**, up to twice per attempt | no reader | | |
| vcs.h, macro.h | The standard 2600 headers the program includes | `grading.assemble_program` (copies of vendored headers) | once; **overwritten** with the same bytes when the fixer reassembles | DASM, through the program's `include` | whole text | during the run only |
| prog.asm | The program taken from the reply | `grading.assemble_program` | once (before reassembling, the fixer renames the first file to `prog.orig.asm`) | DASM; `report_html.attempt_files`; `standings.collect` (regrades it in a temporary folder); `debug._copy_inputs` | whole text | both |
| prog.orig.asm, assemble.orig.json | The program as the model wrote it, and its assembly result, before the fixer changed it | `fixer.assemble_with_fixer` (renames the first build's files) | once | no reader | | |
| assemble.json | DASM's result: ok, errors, warnings, ROM size | `grading.assemble_program` | once (before reassembling, the fixer renames the first file to `assemble.orig.json`) | `report_html.attempt_files`; `debug._copy_inputs` | `ok`, `errors`, `warnings`, `rom_bytes` | saved runs |
| build/prog.bin | The assembled ROM | `grading.assemble_program`, copying DASM's output from a temporary folder, only when assembly succeeded | once (the fixer reassembles only after a failure) | racer-check; `games.save_game_files` (screenshot); `games.sample_view` (exists?); the demo page (emulator and ROM download, through `runs.run_state`); `gamesheet.shot_pixels`; `frames.from_attempt`; `debug._copy_inputs` | whole binary | both |
| check.toml | The check racer-check ran: what the program must draw | `grading.run_racer_check`, called by `checks.Racer.run` | once | racer-check; `frames.from_attempt`; `gamesheet.shot_pixels` | whole text; see note 3 | both |
| other `*.toml` (relaxed, re-run and frames checks) | Further checks racer-check ran: a looser tier, re-runs and a frame capture | `checks.Racer` | once | racer-check | whole text | during the run only |
| check.result.json | racer-check's verdict and failures for check.toml | `grading.run_racer_check` | once | `report_html.attempt_files`; `frames.from_attempt`; `debug._copy_inputs` | `report.passed`, `.error`, `.runs`, `.runs_unexpected`, `.unexpected[].power_on`, `.failures[]` | saved runs |
| other `*.result.json` | racer-check's verdict for each further check | `grading.run_racer_check` | once | `report_html.attempt_files` (it reads every `*.result.json`) | as above | saved runs |
| frames.jsonl.gz | Per-frame emulator output racer-check recorded, which the `tier1/cycle` check inspects | `checks.Racer.frames`, used only by `tasks/tier1/cycle` | once | no reader | | |
| design.json | The sprite the model drew: name, note and pixel rows | `designs.grade_sprite_reply` | once | `catalog._read_design` (and describe, authorship) | `rows`, `name`, `note` | saved runs |
| design.png | The sprite as an image | `designs.grade_sprite_reply` | once | no reader (the catalog redraws from `rows`) | | |
| game.json | The game's name, manual, character and foe, from the reply | `games.save_game_files` | once | `games.latest_fields` (demo, design report, games sheet, catalog); `catalog._game_job_dirs` (exists?) | `name`, `manual`, `character`, `foe` | both |
| character.png, foe.png | The game's character and foe sprites | `games.save_game_files` | once | the demo page, through `games.latest_fields` and `runs.run_state` | whole image | both |
| screenshot.png | A frame of the running game | `games.save_game_files` | once | the demo page, through `runs.run_state` | whole image | both |
| attempt.json | The attempt record: prompt, reply, grade, tokens, cost | `case0.run_job` | once | `games.sample_view` (demo cells, design report, games sheet); `runs._attempts`; `debug.debuggable_attempt`, `post_playthrough`; `regrade.regrade`; `frames.from_attempt`; `compact.compact` (exists? means the attempt finished) | `grade.ok`, `grade.category`, `grade.detail`, `grade.failed` | both |
| regrade-<stamp>/ | A later regrade's files and result | `regrade.regrade` | once | no reader | | |

Whole folders are also copied and unpacked without any file being read:

- `podagent.sample_archive` packs a sample on the pod, and
  `runs.store_archive` / `runs.unpack_sample` unpack it in the demo, during
  the run.
- `podrunner` syncs the experiment folder and packs it into an archive;
  `podfetch.check_and_unpack` unpacks that archive.
- `server.folder_archive` serves the demo's "Download every file of this
  game" link.

A layout change changes what all of these carry.

### Outputs derived from an experiment

These commands write into the experiment folder by default (`--out` puts
them elsewhere).

| File | What it is | Written by | How | Code that reads it |
|---|---|---|---|---|
| games.png | One image of every game in the experiment | `gamesheet.main` | **overwritten** each time | no reader |
| catalog/ (`catalog.json`, `index.html`) | The experiment's sprites, deduplicated, with diversity measures and a contact sheet | `catalog.main` | rebuilt | `catalog._safe_out` checks `catalog.json` exists before rebuilding |
| describe/<describer>/settings.json | The settings of one describer model's run | `describe.run_describer` | once | `describe.check_settings`, on resume |
| describe/<describer>/records/*.json | That model's description of each sprite, and its fidelity score | `describe.run_describer` | atomic | `describe.load_records`, on resume and to combine |
| describe/<describer>/summary.json, describe/summary.json | Fidelity scores per describer, and all describers side by side | `describe.run_describer`, `describe.write_combined` | **overwritten** each time | `describe.write_combined` reads every describer's summary |
| authorship/, authorship-transfer/ | How well a classifier tells which model drew a sprite; `--test` trains on design sprites and scores game characters | `authorship.main`; `authorship._transfer_main` (`--test`) | rebuilt | `authorship._safe_out` checks `authorship.json` / `transfer.json` exist before rebuilding |

Notes:

1. **config.json** is the most widely read file. Its readers: `report.load_job`
   and everything built on it (report, report_html, the experiment runner,
   ladder, standings, catalog, describe, authorship);
   `catalog._game_job_dirs` and `catalog.load_game_characters`;
   `gamesheet.load_cells`; `compact.job_is_live`; `regrade.job_spec`;
   `spend.history`; `podagent.job_status`; and the demo debugger, building a
   debug request. On resume, the experiment runner compares a finished job's
   config with `experiment.expected_config`, key by key, after filling keys
   older configs lack from `CONFIG_DEFAULTS`. The
   report reads the model, task, settings and toolchain keys
   (`report.cell_key`, `job_settings`), `samples`, and `run_code`
   (`report._place`). `report.stale_reason` reads `request_timeout_s`; the
   runner, the ladder and compact use it to decide whether a job that says
   it is running has died. `podagent.job_status` reads `model`,
   `task` and `variant`; `spend.history` reads `model`, `task` and `mode`;
   `gamesheet.load_cells` reads `task`, `model`, `variant` and `prompt`; the
   demo debugger reads `facts` and `fact_ids`. Standings read `task`, `variant`,
   `model` and the condition keys (`mode`, `facts` (which facts from the
   fact store were in the prompt), `fact_snapshot`,
   `fix_syntax`, `retries`). The catalog reads `grader`, `model`, `task`,
   `variant`, `run_code` and `prompt`. Regrade reads `task` and `variant`.
2. **attempts.jsonl** holds the same record as each `attempt.json`. No
   function reads both, and each has its own readers, listed in its row.
   The demo uses both: its live progress comes from `attempts.jsonl`
   through `podagent.job_status`, and its finished cells from `attempt.json`.
   A *gate* holds back some of an experiment's jobs until the jobs it names
   have run, and skips them if no attempt there assembled (or passed).
   Keys read from `attempts.jsonl`: `sample`, `attempt_no`, `grade.ok`,
   `grade.category`, `assemble.ok` (gates, pod agent, catalog, standings);
   `cost_usd`, `cost_ceiling_usd`, `metered`, `provider` (spending cap and
   cost metrics); `tokens.output`, `wall_ms`, `requested_model` (report,
   catalog). The HTML report also shows `prompt`, `response`, `thinking`,
   `code`, `done_reason` and `grade.detail`.
   `ladder.dry_summary` reads the last line of the job's log, not the line
   for the attempt it is printing; with one dry attempt these are the same.
3. **check.toml**: `frames.from_attempt` reads the `[run]` table and every
   `[[property]]`'s drawing keys; `gamesheet.shot_pixels` passes the whole
   file to the simulator.
4. **request.json**: the demo debugger copies `$.messages` whole and takes
   its first user message as the prompt. A RunPod request nests the messages
   under `$.input.messages`, so the debugger gets no messages for a RunPod
   attempt.
5. **response.json**: `report.load_job` opens it for every caller, but only
   `report.attempt_timing` uses what it reads. `eval_duration` and
   `total_duration` come from Ollama and RunPod replies, `runpod.worker_id`
   and `runpod.delay_ms` from RunPod's. No key of an Anthropic or
   OpenAI-compatible reply is used.

## What a layout change would move

The planned work (bead tbd-kip.24) changes how some of these files are
written. Each item below is a file the planned work changes, with the
readers that would move. Items with readers need their own decision before
the work starts. Files with no reader can change without touching any code,
though the archive schema must follow.

**Separating raw from derived**

- **stream.jsonl → raw server bytes.** This changes the Anthropic client,
  whose lines are the SDK's re-serialized objects. The Ollama client already
  saves the server's lines as received. The OpenAI-compatible client saves
  each server-sent event's `data:` payload, without the prefix and the
  keep-alive lines. The RunPod client saves the output lines it takes out of
  each poll's JSON reply. Only `compact.compress_stream` reads the file, and only as
  bytes. No reader depends on its contents.
- **response.json → a declared TBD schema.** Only `report.attempt_timing`
  uses its contents, and it uses four keys:
  - `eval_duration` and `total_duration` sit at the root because the
    Ollama and RunPod clients spread Ollama's last chunk there. This is the
    spread the rules forbid.
  - `worker_id` and `delay_ms` sit under `runpod`, an object TBD's RunPod
    client builds and names itself. It follows rule 2, but `worker_id` (and
    RunPod's `job_id` beside it) is a RunPod id, which rule 4 removes. The
    report's per-worker timing table is built from `worker_id`, so that
    table moves too. To decide: drop it,
    replace it with a stable alias, or keep it as an exception.

  `attempt_timing` returns nothing for a key it can't find, so a moved key
  makes the report's timing silently go blank for old or new runs. To
  decide: what the new schema names the two Ollama durations, and whether
  the report reads saved runs' root keys. Nothing else in `response.json` is
  used, including its copies of the reply (`message`, `final_message`,
  `assistant_content`), so those can change freely.
- **response.md** is read by regrade, the ladder's dry-run check and
  summary, and the demo debugger. If it moves or is no longer written, all
  four change. `attempt.json` already holds the same text as `response`.
  To decide: keep `response.md` where it is (and fix tbd-n6o), or point the
  four readers at another source and say what they do with old runs.
- **thinking.md** has no reader.
- **request.json** is read by the demo debugger (note 4). It already gets
  nothing for RunPod attempts, whose layout differs. A new request layout
  would break it for the other providers too, unless it moves with it.

**Removing copies**

- **attempt.json and attempts.jsonl.** Both have many readers (note 2), and
  the spending cap reads `attempts.jsonl` during the run, along with
  `inflight.json` and `unlogged.jsonl`. Dropping either copy moves a whole
  group of readers, so this is the largest item.
- **vcs.h and macro.h.** DASM finds them because it runs in the attempt
  folder. The assembler wrapper already accepts include folders and passes
  them to DASM, and `frames.from_variant` already uses that with the vendored
  folder. Removing the copies means `grading.assemble_program` passes the
  vendored folder too. No reader after the run is affected.
- **response.md, thinking.md and the reply copies inside response.json** are
  covered above.

**Machine-specific values (rule 4)**

- **pid and host** in `metrics.json` and `inflight.json`. Stale-job
  detection (`report.stale_reason`, `compact.job_is_live`, `ladder._stale`)
  and the spending cap (`spend._live`) read them while the run is going. To
  decide: exempt these operational files from rule 4, or have the job strip
  the values as its last step, before it ends.
- **RunPod's endpoint id** in RunPod's `request.json` (`$.endpoint`). The
  debugger reads only `$.messages`, so no reader moves.

## Credits

The rules follow long-standing practice in data engineering: keep a raw
layer exactly as received, derive everything else from it with code, and give
every derived table an owner and a schema.
