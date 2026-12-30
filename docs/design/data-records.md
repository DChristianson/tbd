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

Saved runs are never rewritten. When a schema changes, readers handle both
the old shape and the new one. The archive maps old fields with the table
below.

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

## Credits

The rules follow long-standing practice in data engineering: keep a raw
layer exactly as received, derive everything else from it with code, and give
every derived table an owner and a schema.
