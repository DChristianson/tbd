# Results

Updated 5 Dec 2026. All of our runs so far are Tier 1.

The current roster and standings of every model, with all saved attempts regraded under today's checks, are on the [leaderboard](https://dchristianson.github.io/tbd/leaderboard/) and in [curriculum/standings.md](../curriculum/standings.md).

## What we measure

- **First try:** the model answers once, with no help.
- **With notes and retries:** the model also gets 18 short reference notes about the 2600. If its program fails, it sees the error and tries again, up to 4 tries in all.

## How scores are counted

Scores in these docs count one of three things. Each table says which.

| Unit | What it is | When it passes |
|---|---|---|
| **Attempt** | One program from the model. | Its program passes the challenge's check. |
| **Sample** | One fresh try at one challenge, starting from the same prompt with nothing carried over. On a first try, a sample is one attempt. With retries, it is up to 4 attempts, each one answering the previous attempt's error. | Any of its attempts passes. |
| **Challenge** | One task, such as `tier1/blue`. We usually run 10 samples of each. | At least one of its samples passes. |

The tables on this page count **samples**. A score like 30 / 90 means that 30 of 90 samples passed: 10 samples each of 9 challenges. Retries are already inside each sample, so a sample that passed on its third attempt counts once.

The README's results table counts **challenges**, so that our runs can sit next to Metergraph's. Metergraph ran one sample of each challenge. Ours count a challenge as passed if any of 10 samples passed, which is more forgiving. For example, Qwen 3.6 passed 6 of 9 challenges, but only 30 of 90 samples.

## Our runs

| Model | Open weights | Tested | Red screen, first try (samples) | With notes and retries (samples) |
|---|---|---|---|---|
| Claude Opus 5.5 | No | 15 Nov 2026 | 5 / 5 | not run yet |
| Claude Haiku 5.5 | No | 15 Nov 2026 | 4 / 5 | not run yet |
| Qwen 3.6, 27B | Yes | 1 and 4 Dec 2026 | 0 / 10 | 30 / 90 \* |
| Qwen 2.5 Coder, 14B | Yes | 1 Dec 2026 | 0 / 10 | 0 / 10 |
| Qwen 3 Coder, 30B | Yes | 1 Dec 2026 | 0 / 10 | 0 / 10 |
| GLM 4.7 Flash | Yes | 1 Dec 2026 | 0 / 10 | 0 / 10 |
| Llama 3.1, 8B | Yes | 1 Dec 2026 | 0 / 10 | 0 / 10 |
| Qwen 2.5 Coder, 7B | Yes | 1 Dec 2026 | 0 / 10 | 0 / 10 |

Qwen 3.6's 90 samples with notes and retries cover all nine Tier 1 challenges, 10 each. The last three challenges ran on 4 Dec, under their old IDs in `t2`, with the same notes, retries and seed as the first six. The other open models tried only the red screen, so theirs are 10 samples of one challenge.

\* **Regraded on 5 Dec.** The checks now accept black outside the picture, as well as VBLANK. A program that leaves those lines black looks the same on a TV, but the checks used to fail it. As graded at the time, Qwen 3.6 passed 20 of 90 samples. Regrading its saved attempts under the new rule passes 10 more samples, all on Blue, Split top and bottom, Stripes 8 lines tall and A new color on every line. No other score on this page changed. The regrade read copies of the saved attempts, so the original grades are kept with each run.

### Qwen 3.6 by Tier 1 challenge

These scores are regraded, as noted above.

| Challenge | Samples passed |
|---|---|
| Red (plain) | 5 / 10 |
| Blue | 9 / 10 |
| Cycling colors | 1 / 10 |
| Split top and bottom | 6 / 10 |
| European TV (PAL) | 0 / 10 |
| Split left and right | 0 / 10 |
| A new color on every line | 5 / 10 |
| Stripes 8 lines tall | 4 / 10 |
| A new color on every line, red on the right | 0 / 10 |

### What went wrong

- **Small models** mostly wrote programs that would not build. They kept a formatting mistake even when the notes warned about it.
- **Qwen 3.6** built most of its programs, but often turned the picture on a line or two early or late.

## Independent results

Metergraph ran nine Tier 1 problems on frontier models. Each problem got one sample of up to three attempts, so the scores below count challenges. Report dated 1 Dec 2026.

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
