# Data records: what TBD owns, and how it is saved

Standings, the leaderboard and the reports are computed from the files each
run saves, and a planned archive (bead tbd-kip.18, "Archive saved runs to a
custom git ref") will publish those files to anyone. The files have to be trustworthy and readable without the code that
wrote them. This page sets the rules every file TBD writes follows. It also
records where the attempt files stand today, and why.

## Why this page exists

The attempt files were designed on 15 November 2026 under a single rule:
save everything, never overwrite. The day before, the first baseline runs had
been deleted by mistake, and nothing of them was kept. The rule was applied
literally: each client dumped whatever its library returned, and
each cleaned value was kept next to a raw copy. Nobody decided which fields
TBD owns, what each file's schema is, or where the one copy of each fact
lives. Clients added later copied the first ones: the RunPod client, three
days later, copied the Ollama client's spread. The result, found while
reviewing the archive schema on 30 December 2026:

- `stream.jsonl` for Anthropic runs holds nothing exactly as the server sent
  it. Every line is the Anthropic SDK's re-serialization of an event it parsed
  (`event.model_dump()`), which can add defaults and drop fields the SDK
  doesn't know. Some lines are objects the SDK builds itself. One of them, a running `snapshot` of the
  whole text, is repeated in every event: 535,480 characters were stored for a
  4,471-character reply.
- `response.json` holds SDK objects whole (`final_message`,
  `assistant_content`). For Ollama runs, it spreads the provider's last chunk
  into its own root (`{**final, ...}` in `models.ollama_chat`), so provider
  keys and TBD keys share one namespace. Ollama's own `message` is already
  silently overwritten by TBD's.
- The same reply text is stored up to six times in one attempt folder, and
  nothing records which copy is the source.

None of this broke a score. It does make the files hard to trust, to publish
and to change. Bead tbd-kip.24 brings the attempt files in line with the
rules below (bead tbd-kip.24, "Bring the attempt files in line with the data
record rules").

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
   process ids, and pod, worker and endpoint ids or URLs. Names of public
   services (`openrouter.ai`) and TBD's own ids (experiment, job, sample, model)
   are not machine-specific. Tool output goes through
   `tbd.tools.output.relative` (PR #154), and the same rule applies to every
   other boundary.
5. **Tests enforce the schemas.** A test fails when code writes a field the
   schema doesn't declare, so a new field is a decision, not an accident. This
   applies to TBD's records. Raw files are exempt, because they hold what was
   received; their schema says only where they come from.

No file an attempt or a job recorded is changed once the run ends. The one
exception is the compact command, which gzips each attempt's stream. Outputs
derived from an experiment are rebuilt in its folder; they are listed in
"Who reads each file".

From now on, a layout change must not make a reader handle two layouts
unless the difference is trivial. Any other case is decided on its own,
before the work starts. The section "What a layout change would move" lists
the cases known today. Readers that already handle older runs keep their
fallbacks, for example compressed streams, config defaults and old task ids.

The table below lists which fields copy others, so that the archive schema
can mark them as derived.

## Where the attempt files stand today

Every copy of reply content, prompt and attempt record in one attempt
folder, as of 30 December 2026. Each row was checked against saved attempts
from Anthropic, OpenRouter and Ollama runs, and against the code.

Paths are relative to one attempt folder,
`experiments/<experiment>/jobs/<job>/sample-NN/attempt-N/`. JSON paths are
JSONPath. For a `.jsonl` file, a path applies to each line, and a
`[?(...)]` filter selects lines. "Created by" names the function that writes
the log file. For Anthropic's `stream.jsonl.gz`, it also says whether a line
is the SDK's copy of a server event or an object the SDK built itself. No
line in that file is exactly as the server sent it.

| # | Log file | Created by | JSON path | File with a copy | JSON path in that file |
|---|---|---|---|---|---|
| 1 | stream.jsonl.gz | `claude_client.claude_chat` (source line: the SDK's copy of a server event; copy: built by the Anthropic SDK) | `$[?(@.type=="content_block_delta" && @.delta.type=="text_delta")].delta.text` | stream.jsonl.gz | `$[?(@.type=="text")].text` |
| 2 | stream.jsonl.gz | same as 1 | `$[?(@.type=="content_block_delta" && @.delta.type=="text_delta")].delta.text` | stream.jsonl.gz | `$[?(@.type=="text")].snapshot` |
| 3 | stream.jsonl.gz | same as 1 | `$[?(@.type=="content_block_delta" && @.delta.type=="thinking_delta")].delta.thinking` | stream.jsonl.gz | `$[?(@.type=="thinking")].thinking` |
| 4 | stream.jsonl.gz | same as 1 | `$[?(@.type=="content_block_delta" && @.delta.type=="thinking_delta")].delta.thinking` | stream.jsonl.gz | `$[?(@.type=="thinking")].snapshot` |
| 5 | stream.jsonl.gz | same as 1 | `$[?(@.type=="content_block_delta" && @.delta.type=="signature_delta")].delta.signature` | stream.jsonl.gz | `$[?(@.type=="signature")].signature` |
| 6 | stream.jsonl.gz | same as 1 | `$[?(@.type=="content_block_delta")].delta` | stream.jsonl.gz | `$[?(@.type=="content_block_stop")].content_block` |
| 7 | stream.jsonl.gz | `claude_client.claude_chat` (source and copy: built by the Anthropic SDK) | `$[?(@.type=="content_block_stop")].content_block` | stream.jsonl.gz | `$[?(@.type=="message_stop")].message` |
| 8 | stream.jsonl.gz | `claude_client.claude_chat` (the SDK's copy of a server event) | `$[?(@.type=="content_block_delta" && @.delta.type=="text_delta")].delta.text` | response.json | `$.message.content` |
| 9 | stream.jsonl.gz | `claude_client.claude_chat` (the SDK's copy of a server event) | `$[?(@.type=="content_block_delta" && @.delta.type=="text_delta")].delta.text` | response.md | (whole file; not JSON) |
| 10 | stream.jsonl.gz | `claude_client.claude_chat` (the SDK's copy of a server event) | `$[?(@.type=="content_block_delta" && @.delta.type=="thinking_delta")].delta.thinking` | response.json | `$.message.thinking` |
| 11 | stream.jsonl.gz | `claude_client.claude_chat` (the SDK's copy of a server event) | `$[?(@.type=="content_block_delta" && @.delta.type=="thinking_delta")].delta.thinking` | thinking.md | (whole file; not JSON) |
| 12 | stream.jsonl.gz | `claude_client.claude_chat` (source and copy: built by the Anthropic SDK) | `$[?(@.type=="message_stop")].message` | response.json | `$.final_message` |
| 13 | stream.jsonl.gz | `claude_client.claude_chat` (source and copy: built by the Anthropic SDK) | `$[?(@.type=="content_block_stop")].content_block` | response.json | `$.assistant_content` |
| 14 | response.json | `claude_client.claude_chat` (SDK object, copied) | `$.final_message.content` | response.json | `$.assistant_content` |
| 15 | response.json | `claude_client.claude_chat` | `$.final_message.stop_reason` | response.json | `$.done_reason` |
| 16 | response.json | `claude_client.claude_chat` | `$.final_message.model` | response.json | `$.served_model` |
| 17 | response.json | `claude_client.claude_chat` | `$.final_message.usage.input_tokens` | response.json | `$.prompt_eval_count` |
| 18 | response.json | `claude_client.claude_chat` | `$.final_message.usage.output_tokens` | response.json | `$.eval_count` |
| 19 | stream.jsonl.gz | `openai_compat_client.openai_chat` (server chunk) | `$.choices[*].delta.content` | response.json | `$.message.content` |
| 20 | stream.jsonl.gz | `openai_compat_client.openai_chat` (server chunk) | `$.choices[*].delta.content` | response.md | (whole file; not JSON) |
| 21 | stream.jsonl.gz | `openai_compat_client.openai_chat` (server chunk) | `$.choices[*].delta.reasoning` | response.json | `$.message.thinking` |
| 22 | stream.jsonl.gz | `openai_compat_client.openai_chat` (server chunk) | `$.choices[*].delta.reasoning` | thinking.md | (whole file; not JSON) |
| 23 | stream.jsonl.gz | `openai_compat_client.openai_chat` (server chunk) | `$.model` | response.json | `$.served_model` |
| 24 | stream.jsonl.gz | `openai_compat_client.openai_chat` (server chunk) | `$.provider` | response.json | `$.served_provider` |
| 25 | stream.jsonl.gz | `openai_compat_client.openai_chat` (server chunk) | `$.usage` | response.json | `$.usage` |
| 26 | stream.jsonl.gz | `openai_compat_client.openai_chat` (server chunk) | `$.system_fingerprint` | response.json | `$.system_fingerprint` |
| 27 | stream.jsonl.gz | `openai_compat_client.openai_chat` (server chunk) | `$.choices[*].finish_reason` | response.json | `$.done_reason` |
| 28 | stream.jsonl.gz | `models.ollama_chat` (server chunk) | `$.message.content` | response.json | `$.message.content` |
| 29 | stream.jsonl.gz | `models.ollama_chat` (server chunk) | `$.message.content` | response.md | (whole file; not JSON) |
| 30 | stream.jsonl.gz | `models.ollama_chat` (server chunk) | `$.message.thinking` | response.json | `$.message.thinking` |
| 31 | stream.jsonl.gz | `models.ollama_chat` (server chunk) | `$.message.thinking` | thinking.md | (whole file; not JSON) |
| 32 | stream.jsonl.gz | `models.ollama_chat` (server chunk) | `$[?(@.done==true)]` | response.json | `$` |
| 33 | response.json | `claude_chat` / `openai_chat` / `ollama_chat` | `$.message.content` | attempt.json | `$.response` |
| 34 | response.json | `claude_chat` / `openai_chat` / `ollama_chat` | `$.message.thinking` | attempt.json | `$.thinking` |
| 35 | response.json | `claude_chat` / `openai_chat` / `ollama_chat` | `$.message.content` | attempt.json | `$.code` |
| 36 | response.json | `claude_chat` / `openai_chat` / `ollama_chat` | `$.message.content` | prog.asm | (whole file; not JSON) |
| 37 | response.json | `claude_chat` / `openai_chat` / `ollama_chat` | `$.done_reason` | attempt.json | `$.done_reason` |
| 38 | response.json | `claude_chat` / `openai_chat` | `$.served_model` | attempt.json | `$.served_model` |
| 39 | response.json | `openai_chat` | `$.served_provider` | attempt.json | `$.served_provider` |
| 40 | response.json | `claude_chat` / `openai_chat` | `$.cost_usd` | attempt.json | `$.cost_usd` |
| 41 | response.json | `openai_chat` | `$.usage` | attempt.json | `$.usage` |
| 42 | response.json | `claude_chat` / `openai_chat` / `ollama_chat` | `$.prompt_eval_count` | attempt.json | `$.tokens.prompt` |
| 43 | response.json | `claude_chat` / `openai_chat` / `ollama_chat` | `$.eval_count` | attempt.json | `$.tokens.output` |
| 44 | response.json | `claude_chat` / `openai_chat` / `ollama_chat` | `$.chunks` | attempt.json | `$.tokens.chunks_received` |
| 45 | request.json | `claude_chat` / `openai_chat` / `ollama_chat` | `$.messages[-1].content` | attempt.json | `$.prompt` |
| 46 | assemble.json | `grading.assemble_program` | `$.ok` | attempt.json | `$.assemble.ok` |
| 47 | assemble.json | `grading.assemble_program` | `$.errors` | attempt.json | `$.assemble.errors` |
| 48 | assemble.json | `grading.assemble_program` | `$.warnings` | attempt.json | `$.assemble.warnings` |
| 49 | assemble.orig.json | `grading.assemble_program` (renamed by `fixer.assemble_with_fixer`) | `$.errors` | attempt.json | `$.fix.errors_as_written` |
| 50 | error.txt | `case0.run_job` | (whole file; not JSON) | attempt.json | `$.grade.detail` |
| 51 | attempt.json | `case0.run_job` | `$` | ../../attempts.jsonl | `$` |
| 52 | response.json (attempt n) | `claude_chat` | `$.assistant_content` | request.json (attempt n+1) | `$.messages[-2].content` |
| 53 | response.json (attempt n) | `openai_chat` / `ollama_chat` | `$.message.content` | request.json (attempt n+1) | `$.messages[-2].content` |
| 54 | request.json (attempt n) | `claude_chat` / `openai_chat` / `ollama_chat` | `$.messages` | request.json (attempt n+1) | `$.messages[0:-2]` |
| 55 | assemble.json (attempt n) | `grading.assemble_program` | `$.errors[0:10]` | request.json (attempt n+1) | `$.messages[-1].content` |
| 56 | attempt.json (attempt n) | `case0.run_job` | `$.grade.detail` | request.json (attempt n+1) | `$.messages[-1].content` |

Notes, by row:

- **2, 4:** each `snapshot` holds the deltas so far, joined.
- **6:** one block's deltas, assembled into the finished block.
- **7:** every finished block, with the fields from `message_start` and
  `message_delta`.
- **8–11, 19–22, 28–31:** the values from every line, joined in order.
  Rows 21–22 read `delta.reasoning_content` when the server sends that.
- **12:** the SDK's `get_final_message()`.
- **32:** every key of the last chunk except `message`, spread into the root
  of response.json, with TBD's `message` and `chunks` written over the top.
- **33–36:** the text comes from the client's buffer. A failed request
  (timeout or server error) writes no `response.json`; `response.md` and
  `thinking.md` hold the same buffer.
- **35–36:** the asm code block (`grading.extract_code`). With
  `--fix-syntax on`, `prog.asm` holds the fixed program and `prog.orig.asm`
  the extracted one.
- **38, 40:** for Ollama, `response.json` has no `served_model` or
  `cost_usd`. `attempt.json`'s `served_model` falls back to the requested model
  (`case0.run_job`), and its `cost_usd` is null. Ollama's own report of the
  model is at `response.json` `$.model`, from the spread chunk.
- **45:** with images, request.json's last content is a list of blocks;
  `attempt.json` holds the text.
- **52–53:** a truncated reply longer than `TRUNCATED_ECHO_CHARS` is sent back
  cut short, with a note (`case0.echoed_reply`).
- **55, 56:** embedded in the feedback text: DASM's errors when the program
  failed to assemble, the grade detail for any other failure.

## Who reads each file

Every file an experiment writes, who writes it, how it is written, and the
code that reads it afterwards, as of 30 December 2026 (commit 31d9cf7). The
writer's own tests are not counted as readers. "During the run" means the
file is read while the experiment is still going. "Saved runs" means it is
read later.

This covers experiments run by `tbd.eval.experiment`. Demo run folders
(`experiments/<run>/` with `run.json`, `live/`, `agents/` and `debug/`) have
a layout of their own and are not covered here. The demo does add one file
inside a job folder it holds: `design-report.json` in the sample folder,
written atomically by `demo/report.py`. `runs.run_state` checks that it
exists so the page can link it, `report.Reporter.ensure` copies it between
`live/` and `agents/`, and `debug._copy_inputs` copies it for the debugging
agent.

Some readers also accept a second job layout,
`experiments/<exp>/<run code>/jobs/<job>/` (`report.job_dirs`,
`catalog._game_job_dirs`). Others look only at `jobs/*`: `spend.history`,
`spend.Ledger.spent` and the ladder's dry-run check and summary.

"No reader" means no code reads the file. People may still read it, and so
will the archive.

How a file is written matters when a run is killed partway:

- **once**: written one time.
- **append**: lines are only added, so a kill can cut off at most the last
  line.
- **atomic**: written to a temporary file and then renamed over the old one,
  so a reader sees the old version or the new one, never half of one.
- **overwritten**: truncated and written again in place. A kill during the
  write leaves a short or empty file (bead tbd-n6o).
- **rebuilt**: the whole folder is deleted and written again. A kill partway
  leaves a partial folder.

### Experiment and job files

Paths are relative to `experiments/<experiment>/`.

| File | Written by | How | Code that reads it | Keys read | When |
|---|---|---|---|---|---|
| experiment.yaml | `experiment.record_definition` | once | `experiment.record_definition`, on a later run, to compare the definition | whole bytes | when the experiment is run again |
| experiment.<stamp>.yaml, jobs.<stamp>.json | `experiment.record_definition`, when a later run's definition differs | once | no reader | | |
| jobs.json | `experiment.record_definition` | once | `ladder.experiment_status`; `podagent.jobs_status`. Both read this first list, never a stamped one. | `job_id`; `job_id`, `model`, `task`, `variant`, `settings.samples` | during the run |
| manifest.json | `case0.main`, first job only | once | no reader | | |
| jobs/*/config.json | `case0.main` | once | `report.load_job` and everything built on it (report, report_html, experiment runner, ladder, standings, catalog, describe, authorship); `catalog._game_job_dirs`, `catalog.load_game_characters`; `gamesheet.load_cells`; `compact.job_is_live`; `regrade.job_spec`; `spend.history`; `podagent.job_status`; `debug` (building a debug request) | many; see note 1 | both |
| jobs/*/model_template.txt | `case0.main`, Ollama only | once | no reader | | |
| jobs/*/console.log | `jobrecords.console_log` | append | no reader | | |
| jobs/*/metrics.json | `case0.write_metrics` | atomic | `report.load_job`; `experiment.job_state`, `gate_verdict`, `finish`; `ladder.experiment_status`, `_stale`; `compact.job_is_live`; `podagent.job_status` | `status`, `updated_at`, `pid`, `host`, `samples_planned`, `samples_done`, `error` | both |
| jobs/*/attempts.jsonl | `case0.run_job` | append | `report.load_job` (and everything built on it); `experiment._attempts` (gates); `case0.cost_metrics`; `spend.Ledger.spent` (the spending cap); `spend.history`; `podagent.job_status` (the demo's live progress); `ladder.dry_summary` | see note 2 | both |
| jobs/*/inflight.json | `spend.reserve`, before each request; deleted by `spend.release` after it | atomic | `spend.Ledger.spent` (the spending cap); `spend.abandon` | `usd`, `since`, `timeout_s`, `host`, `pid` | during the run |
| jobs/*/unlogged.jsonl | `spend.abandon`, when a job ends mid-request | append | `spend.Ledger.spent` (the spending cap) | `cost_ceiling_usd` | during the run, and when it is resumed |
| .budget.lock (one per experiment) | `spend.locked` | once | used as a lock, never read | | during the run |

### Attempt files

Paths are relative to `experiments/<experiment>/jobs/<job>/sample-NN/attempt-N/`.

| File | Written by | How | Code that reads it | Keys read | When |
|---|---|---|---|---|---|
| request.json | the model client | once | `debug._copy_inputs` | `$.messages`, copied whole, and its first user message. A RunPod request keeps them under `$.input.messages`, so it is missed. | saved runs (demo) |
| stream.jsonl, then stream.jsonl.gz | the model client; gzipped by `compact.compress_stream` | append, then atomic | `compact.compress_stream` | whole file, to gzip and verify | end of the attempt, and the compact command |
| response.md | the model client | **overwritten** every 20 events (RunPod: after every poll) | `regrade.regrade`; `ladder.dry_reply` (exists?); `ladder.dry_summary` (first 15 lines); `debug._copy_inputs` (copied for the debugging agent) | whole text | saved runs |
| thinking.md | the model client | **overwritten**, as response.md | no reader | | |
| response.json | the model client | once | `report.load_job` opens it for every caller. Only `report.attempt_timing` uses what it reads. | `$.eval_duration`, `$.total_duration` (Ollama, RunPod); `$.runpod.worker_id`, `$.runpod.delay_ms` (RunPod). No key of an Anthropic or OpenAI-compatible reply is used. | both |
| error.txt | `case0.run_job` | once | `report_html.attempt_files` | whole text | saved runs |
| runpod_job.txt | `runpod_client` | once | no reader | | |
| runpod_status.json | `runpod_client.job_status` | **overwritten**, up to twice per attempt | no reader | | |
| vcs.h, macro.h | `grading.assemble_program` (copies of vendored headers) | once; **overwritten** with the same bytes when the fixer reassembles | DASM, through the program's `include` | whole text | during the run only |
| prog.asm | `grading.assemble_program` | once (before reassembling, the fixer renames the first file to `prog.orig.asm`) | DASM; `report_html.attempt_files`; `standings.collect` (regrades it in a temporary folder); `debug._copy_inputs` | whole text | both |
| prog.orig.asm, assemble.orig.json | `fixer.assemble_with_fixer` (renames the first build's files) | once | no reader | | |
| assemble.json | `grading.assemble_program` | once (before reassembling, the fixer renames the first file to `assemble.orig.json`) | `report_html.attempt_files`; `debug._copy_inputs` | `ok`, `errors`, `warnings`, `rom_bytes` | saved runs |
| build/prog.bin | `grading.assemble_program`, copying DASM's output from a temporary folder, only when assembly succeeded | once (the fixer reassembles only after a failure) | racer-check; `games.save_game_files` (screenshot); `games.sample_view` (exists?); the demo page (emulator and ROM download, through `runs.run_state`); `gamesheet.shot_pixels`; `frames.from_attempt`; `debug._copy_inputs` | whole binary | both |
| check.toml | `grading.run_racer_check`, called by `checks.Racer.run` | once | racer-check; `frames.from_attempt`; `gamesheet.shot_pixels` | whole text; see note 3 | both |
| other `*.toml` (relaxed, re-run and frames checks) | `checks.Racer` | once | racer-check | whole text | during the run only |
| check.result.json | `grading.run_racer_check` | once | `report_html.attempt_files`; `frames.from_attempt`; `debug._copy_inputs` | `report.passed`, `.error`, `.runs`, `.runs_unexpected`, `.unexpected[].power_on`, `.failures[]` | saved runs |
| other `*.result.json` | `grading.run_racer_check` | once | `report_html.attempt_files` (it reads every `*.result.json`) | as above | saved runs |
| frames.jsonl.gz | `checks.Racer.frames`, used only by `tasks/tier1/cycle` | once | no reader | | |
| design.json | `designs.grade_sprite_reply` | once | `catalog._read_design` (and describe, authorship) | `rows`, `name`, `note` | saved runs |
| design.png | `designs.grade_sprite_reply` | once | no reader (the catalog redraws from `rows`) | | |
| game.json | `games.save_game_files` | once | `games.latest_fields` (demo, design report, games sheet, catalog); `catalog._game_job_dirs` (exists?) | `name`, `manual`, `character`, `foe` | both |
| character.png, foe.png | `games.save_game_files` | once | the demo page, through `games.latest_fields` and `runs.run_state` | whole image | both |
| screenshot.png | `games.save_game_files` | once | the demo page, through `runs.run_state` | whole image | both |
| attempt.json | `case0.run_job` | once | `games.sample_view` (demo cells, design report, games sheet); `runs._attempts`; `debug.debuggable_attempt`, `post_playthrough`; `regrade.regrade`; `frames.from_attempt`; `compact.compact` (exists? means the attempt finished) | `grade.ok`, `grade.category`, `grade.detail`, `grade.failed` | both |
| regrade-<stamp>/ | `regrade.regrade` | once | no reader | | |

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

| File | Written by | How | Code that reads it |
|---|---|---|---|
| games.png | `gamesheet.main` | **overwritten** each time | no reader |
| catalog/ (`catalog.json`, `index.html`) | `catalog.main` | rebuilt | `catalog._safe_out` checks `catalog.json` exists before rebuilding |
| describe/<describer>/settings.json | `describe.run_describer` | once | `describe.check_settings`, on resume |
| describe/<describer>/records/*.json | `describe.run_describer` | atomic | `describe.load_records`, on resume and to combine |
| describe/<describer>/summary.json, describe/summary.json | `describe.run_describer`, `describe.write_combined` | **overwritten** each time | `describe.write_combined` reads every describer's summary |
| authorship/, authorship-transfer/ | `authorship.main`; `authorship._transfer_main` (`--test`) | rebuilt | `authorship._safe_out` checks `authorship.json` / `transfer.json` exist before rebuilding |

Notes:

1. **config.json** is the most widely read file. The experiment runner, on
   resume, compares the keys of `experiment.expected_config` that a finished
   job's config has, after filling older configs from `CONFIG_DEFAULTS`. The
   report reads the model, task, settings and toolchain keys
   (`report.cell_key`, `job_settings`), `samples`, and `run_code`
   (`report._place`). `report.stale_reason` reads `request_timeout_s`, for
   the runner, the ladder and compact. `podagent.job_status` reads `model`,
   `task` and `variant`; `spend.history` reads `model`, `task` and `mode`;
   `gamesheet.load_cells` reads `task`, `model`, `variant` and `prompt`; the
   demo debugger reads `facts` and `fact_ids`. Standings read `task`, `variant`,
   `model` and the condition keys (`mode`, `facts`, `fact_snapshot`,
   `fix_syntax`, `retries`). The catalog reads `grader`, `model`, `task`,
   `variant`, `run_code` and `prompt`. Regrade reads `task` and `variant`.
2. **attempts.jsonl** holds the same record as each `attempt.json`. No
   function reads both, and each has its own readers, listed in its row.
   The demo uses both: its live progress comes from `attempts.jsonl`
   through `podagent.job_status`, and its finished cells from `attempt.json`.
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

## What a layout change would move

The planned work (bead tbd-kip.24) changes how some of these files are
written. Each item below is a file the planned work changes, with the
readers that would move. Items with readers need their own decision before
the work starts. Files with no reader can change without touching any code,
though the archive schema must follow.

**Separating raw from derived**

- **stream.jsonl → raw server bytes.** Only `compact.compress_stream` reads
  it, and only as bytes. No reader depends on its contents.
- **response.json → a declared TBD schema.** Only `report.attempt_timing`
  uses its contents, and it uses four keys:
  - `eval_duration` and `total_duration` sit at the root because the
    client spreads Ollama's last chunk there. This is the spread the rules
    forbid.
  - `worker_id` and `delay_ms` sit under `runpod`, an object TBD's RunPod
    client builds and names itself. It follows rule 2, but `worker_id` (and
    `job_id` beside it) is a pod id, which rule 4 removes. The report's
    per-worker table reads `worker_id`, so it moves too. To decide: drop it,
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
- **request.json** is read by the demo debugger, which already misses
  RunPod's layout.

**Removing copies**

- **attempt.json and attempts.jsonl.** Both have many readers (note 2), and
  the spending cap reads the job log during the run, along with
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
  decide: exempt these operational files from rule 4, or strip the values
  once the job ends.

## Credits

The rules follow long-standing practice in data engineering: keep a raw
layer exactly as received, derive everything else from it with code, and give
every derived table an owner and a schema.
