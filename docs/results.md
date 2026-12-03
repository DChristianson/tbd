# Results

Updated 2 Dec 2026. All of our runs so far are Tier 1.

## What we measure

- **First try:** the model answers once, with no help.
- **With notes and retries:** the model also gets 18 short reference notes about the 2600. If its program fails, it sees the error and tries again, up to 4 tries in all.

A score like 13 / 60 means 13 of 60 attempts passed. Each attempt starts fresh.

## Our runs

| Model | Open weights | Tested | Red screen, first try | With notes and retries |
|---|---|---|---|---|
| Claude Opus 5.5 | No | 15 Nov 2026 | 5 / 5 | not run yet |
| Claude Haiku 5.5 | No | 15 Nov 2026 | 4 / 5 | not run yet |
| Qwen 3.6, 27B | Yes | 1 Dec 2026 | 0 / 10 | 13 / 60 |
| Qwen 2.5 Coder, 14B | Yes | 1 Dec 2026 | 0 / 10 | 0 / 10 |
| Qwen 3 Coder, 30B | Yes | 1 Dec 2026 | 0 / 10 | 0 / 10 |
| GLM 4.7 Flash | Yes | 1 Dec 2026 | 0 / 10 | 0 / 10 |
| Llama 3.1, 8B | Yes | 1 Dec 2026 | 0 / 10 | 0 / 10 |
| Qwen 2.5 Coder, 7B | Yes | 1 Dec 2026 | 0 / 10 | 0 / 10 |

### Qwen 3.6 by Tier 1 challenge

| Challenge | Passed |
|---|---|
| Red (plain) | 5 / 10 |
| Blue | 6 / 10 |
| Cycling colors | 1 / 10 |
| Split top and bottom | 1 / 10 |
| European TV (PAL) | 0 / 10 |
| Split left and right | 0 / 10 |

### What went wrong

- **Small models** mostly wrote programs that would not build. They kept a formatting mistake even when the notes warned about it.
- **Qwen 3.6** built most of its programs, but often turned the picture on a line or two early or late.

## Independent results

Metergraph ran nine Tier 1 problems on frontier models, once each, with up to three tries. Report dated 1 Dec 2026.

| Model | Problems passed | Cost for all nine | Time per problem |
|---|---|---|---|
| Sol 6.2 | 9 / 9 | $0.19 | 62 s |
| Sol 6.1 | 9 / 9 | $0.34 | 109 s |
| Terra 6.1 | 9 / 9 * | $0.23 | 116 s |
| Haiku 5.5 | 8 / 9 | $0.15 | 173 s |
| Kimi K2.7 Code | 8 / 9 | $1.11 | 303 s |

\* After one problem's wording was clarified.

## Coming next

Tier 1 runs with notes and retries for Claude Opus, Fable and Haiku, Qwen 3.8, Qwen 3 Coder Next and GPT-OSS 120B, and for frontier models from OpenAI, Moonshot, Z.ai and DeepSeek.

## Run it yourself

See [run-a-task.md](run-a-task.md). Every attempt is saved: the request, the reply, the program and the check results.
