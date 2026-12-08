# Character design study (Task 6)

**Status:** plan. The task folder and the `grade_reply` hook are built
(tbd-2u0.1), and so is the catalog (tbd-2u0.3); the rest is not. The beads
are under the epic tbd-2u0. The design tasks have since moved to
`tasks/design1/` ("Design level 1" in [docs/tasks.md](../tasks.md)). Runs made
before the move use the old id `t6`, which is archived under
`tasks/archive/2026-12/t6`.

## Why

The other tasks ask a model for a program and grade whether it runs. Task 6
asks for a picture: an 8-pixel-wide, one-color Atari 2600 player sprite of a
named subject. There is no right answer, so the question is not "did it pass".
The study asks three questions instead:

1. **What does each model draw?** We sample many designs per model and subject,
   then catalog the distinct ones. This shows how varied each model's output is
   and whether different models converge on the same few drawings.
2. **Is the drawing recognizable? (fidelity)** A separately configured model
   describes the sprite without seeing the prompt. We then measure how close
   its description is to the subject that was asked for.
3. **Can you tell who drew it? (authorship)** We train a classifier on the
   catalog and measure how well it predicts which model drew a sprite it has
   not seen. Human-drawn sprites can take part as one more author.

Authorship needs a word of explanation, because it is not a quality score. It
asks whether a model's sprites carry a signature: shown a sprite with no label,
could you say which model drew it? We answer with a classifier, not a person,
so that the answer can be repeated. A classifier that does much better than
guessing has found something consistent in that model's drawings, such as a
habit of drawing heads three pixels wide. A classifier no better than guessing
means the model's sprites can't be told apart from the other models'. Either
result can be interesting. A distinctive model may have a style, or it may
keep drawing one sprite. An indistinct one may draw well, but the same way
as everyone else. The score says how distinctive a model is. Fidelity says
whether its sprites are recognizable. Neither one says whether a sprite is
good.

The decisions a reviewer should check are in the sections below. Each one says
what was chosen and why.

## The task folder

`tasks/design1/canonical/prompt.txt` holds the canonical prompt: "a
person", 8 to 16 rows, with a NAME / NOTE / ROWS reply format. Each subject is
a sibling variant:

```
tasks/design1/canonical/   a person
tasks/design1/crab/
tasks/design1/plumber/
tasks/design1/frog/
tasks/design1/robot/
    prompt.txt        canonical with the subject swapped; nothing else changes
    subject.txt       the subject in a few words; what fidelity compares to
    check.py          defines grade_reply(); shared logic lives in a helper module
    reference.txt     a well-formed reply; proves the parser accepts one
    broken/*.txt      replies that must be rejected (9-wide row, 20 rows, no ROWS:)
    human/*.txt       optional: human-drawn sprites in the same format, with NOTICE.md
```

Only the subject changes between variants. If anything else differed, a
difference between subjects could come from the wording instead of the
subject. The "plumber" prompt names an occupation, not a character. Whether
models converge on a famous video game plumber is one of the results to look
for in the catalog, so the prompt must not suggest one.

## Grading a reply

A design task has no program to assemble, so the program grader cannot be
used. The plan adds one optional hook. If a variant's `check.py` defines
`grade_reply(text, workdir) -> Grade`, case0 calls it instead of extracting
code and assembling. This keeps the task's own logic in the task folder, as
the task-spec doc requires. `grading.py` stays task-agnostic.

`grade_reply` parses NAME, NOTE and ROWS, then writes `design.json`
(`{name, note, rows}`) and `design.png` into the attempt folder. A reply passes
when it is well-formed. The failure categories are `malformed` (missing
fields), `wrong_width` (a row that is not 8 characters of 0 and 1),
`height_out_of_range` (fewer than 8 or more than 16 rows) and `blank` (no
pixel set). These categories tell us how often each model fails to follow the
format, which is a cheap result on its own. Well-formedness is the only gate,
because a pass/fail on the picture's content is what the fidelity score
measures.

The study runs one-shot only. Tool feedback ("row 3 is 9 characters") could be
added later. The study leaves it out because a retry also changes the design,
and that would mix format repair into the authorship signal.

`tests/test_tasks.py` treats a design variant differently from a program
variant. A design variant needs `reference.txt` instead of `reference.asm`.
The test checks that the reference passes `grade_reply`, that every
`broken/*.txt` fails it, and that every `human/*.txt` passes it.

## Running it

The experiment definition format does not change:

```yaml
experiment: t6-character-study
models: [...]                  # every model we can reach
facts: [none]
tasks: [{ id: design1, variants: all }]
modes: [one-shot]
samples: 50
seed: 42
temperature: 0.7
```

The sample count is the main cost knob. The authorship classifier needs enough
examples per model. With 50 per subject, each model gets 250 across the five
subjects. That is small for a classifier but large enough to compare against
chance. Before the full run, a run with `samples: 1` sends one real request per
job, so the user can inspect the request and reply before any more samples are
spent. Every other task does the same.

## The catalog

`python -m tbd.eval.catalog experiments/t6-character-study` reads every
`design.json` and writes `experiments/<exp>/catalog/` (or the folder given
with `--out`). The catalog is a derived view. It is rebuilt from scratch each
time, and it never changes the attempts. It reads the experiment's `jobs/`
folder and also the `jobs/` folder inside each run-code folder, which is where
a pod run puts its jobs.

A model's samples can be spread over several experiments, such as a first run
and the top-ups that add more samples later. The catalog, the authorship score
and the fidelity score therefore accept several experiment folders and read
them as one set of designs. A sprite counts for the model named in its job's
`config.json`, whichever folder it is in. The folders must be named one by
one, because a wildcard would also pick up dry runs and runs made with other
settings, and their sprites would count under the same model names. With
several folders, `--out` is required, since no single experiment owns the
result. A job folder that two of the given folders both contain is refused,
because its sprites would otherwise be counted twice. Each output records the
folders it read under `sources`. The fidelity score keeps them in its
`settings.json`, so a later run into the same folder with a different list is
refused rather than mixing descriptions of two sets of sprites.

Two designs count as the same design only when their pixels match exactly,
apart from position. The match ignores blank rows above and below the figure,
and blank columns to its left. This makes a sprite drawn one pixel lower or
further right equal to the original, because the prompt fixes neither position.
Nothing else is treated as equal. A sprite that differs by a single pixel, or
one that is a mirror image, is a different design. At this resolution one pixel
can be an eye, a hand or a hat brim, so any looser rule would merge characters
that a viewer would see as different. Each attempt's `design.json` also keeps
the bitmap exactly as the model wrote it.

In practice the match crops each bitmap to the bounding box of its set pixels.
Blank columns on the right are dropped as well as those on the left. Without
that, a sprite moved one pixel right would lose a blank column on the right and
no longer match the original.

Only samples whose grade passed are catalogued, because a malformed reply has
no well-formed design to compare. Each sample contributes one design, from its
first passing attempt. The study is one-shot, so that is its only attempt.

Subjects are catalogued per task and variant. A run made under the old id `t6`
and one made under `design1` therefore get separate sections, even for the
same subject. Merging them would assume that the two prompts never differed.

The catalog can also show near neighbours: designs a few pixels apart, placed
next to each other on the contact sheet. This is only a way to browse the
catalog. Neighbours are never merged, and no score or metric uses them. Two
designs are neighbours when at most three pixels differ, with one shifted by
up to a pixel in each direction. The contact sheet draws a box around each
chain of neighbours.

The catalog reports two diversity metrics per model and subject. The first is
distinct designs per sample (for example 12 of 50), which is easy to read. The
second is the entropy of the model's design distribution. Entropy separates a
model that draws one design 40 times plus ten one-offs from a model that draws
five designs ten times each, although their distinct counts could be close.

The output is `index.html`, a contact sheet per subject. Each distinct design
appears once, with how often each model drew it and the names the models gave
it. The output also includes `catalog.json` for the scoring steps. PNGs are
written with the standard library (`zlib` and a hand-written PNG chunk writer),
so the catalog needs no new dependency. The PNGs are inlined in the page, so
the folder holds only those two files.

Each distinct design gets a short id, the first 12 hex digits of the SHA-1 of
its cropped bitmap. The id is stable across rebuilds, so the describer can name
its result files after it. The scoring steps import the grouping from
`tbd.eval.catalog` (`load_designs`, `design_key`, `group_designs`), so they
agree with the catalog on what counts as the same design. The module docstring
lists that interface and the `catalog.json` schema.

## Fidelity score

`python -m tbd.eval.describe <exp> --describer <provider:model>` sends each
distinct design to the describer and asks what the sprite depicts, in one short
sentence. The describer never sees the prompt, the NAME or the NOTE. Those
would give the answer away. Each distinct design is described a fixed number
of times (`--repeats`, default 3), whether one sample drew it or 30. A design's
score is the mean over its repeats. The spread across repeats is reported
separately as the describer's own inconsistency. Keeping that spread apart
stops a describer that answers differently each time from looking like a model
whose drawings are hard to recognize. Because only exact matches are merged,
no two different drawings ever share a description.

Each model's score is the mean over all of its samples, not over its distinct
designs. A design drawn 30 times counts 30 times. This weighting means that
deduplicating saves requests without shrinking the sample. Confidence intervals
come from resampling the attempts.

The describer receives the sprite as an image by default (the PNG, scaled up
with square pixels). An image is closest to what "recognizable" means. A
text-rows mode (`--as rows`) exists for describers without vision, and as an
ablation. A model reading 0s and 1s may recognize a shape that it would miss in
the picture, or the reverse.

The describer can be any model on the providers the experiments already use.
No one provider is assumed. Each provider can take an image:

- **Ollama** accepts base64 images in a message's `images` field on `/api/chat`
  for vision models such as `gemma3`, `qwen2.5vl`, `llama3.2-vision` and
  `llava`.
- **RunPod** passes messages through unchanged to an Ollama worker, so the same
  field works, as long as the endpoint serves a vision model.
- **Anthropic** takes an image content block in the message.

The model clients gain an optional image argument, and each one sends it in
its provider's own form. A text-only model can still be a describer through
`--as rows`. A describer should not be one of the models being scored, because
it may recognize its own drawings more easily. For the same reason, it is
better if it is not from the same family as a scored model.

The first run scores llama3.1 (Meta), gpt-oss (OpenAI), gemma4 (Google) and
qwen3.5 (Alibaba). So the describers and the judge come from other families:

| Role | Model | Family | Why |
|---|---|---|---|
| Describer | `anthropic:claude-haiku-5-5` | Anthropic | strong image understanding, and cheap enough to describe every design |
| Describer | `ollama:mistral-small3.2` | Mistral | an open vision model, so one describer runs on our own hardware |
| Judge | `ollama:phi4` | Microsoft | a text model from a third family, so neither describer's wording is favoured |
| Embedding | `ollama:nomic-embed-text` | Nomic | small and local; Anthropic has no embeddings API |

An earlier draft proposed `gemma3:12b` and `llama3.2-vision:11b`. They were
dropped because gemma4 and llama3.1 joined the scored models, from the same
families. `mistral-small3.2` is 24B, which swaps on a 16 GB Mac, so run it on a
GPU pod or a RunPod endpoint. Haiku takes no temperature or seed, so its
repeats differ only through sampling. `moondream` (1.8B) can be added later
as a deliberately weak describer, to show how much the describer's ability
matters.

Small vision models are poor at tiny images. The PNG sent to them is scaled up
with nearest-neighbour scaling to about 256 pixels tall, so each sprite pixel
becomes a sharp block. It is drawn dark on a plain light background with a
margin around the sprite. The image settings are recorded with each describer
result, because a change to them could change the scores.

The study uses several describers, at least two from different model families.
A single describer's taste would otherwise become part of every fidelity
score. `--describer` can be given more than once. Each describer gets its own
repeats, embedding scores and human calibration. The judge described below is
one fixed model, shared by all describers, so that differences between
describers are not mixed with differences between judges. The report shows
fidelity per describer first. The headline score is the mean across describers,
and it is shown only next to the per-describer scores. A model that ranks high
with one describer and low with another has drawn something only one of them
can read. That disagreement is a result in itself, so the report lists the
designs on which the describers disagree most. Each describer's human
calibration is shown beside its scores, so a weak describer can be discounted
on evidence rather than by choice.

Scoring embeds the description and the variant's `subject.txt` with an
embedding model and takes their cosine similarity. The embedding model is
Ollama's `/api/embed` (for example `nomic-embed-text`), which runs locally.
Anthropic has no embeddings API. `subject.txt` is used instead of the prompt
because the prompt is mostly format instructions, and those would dominate the
embedding.

Raw cosine similarity has no fixed scale, so the score is reported next to two
baselines that are computed the same way:

- random bitmaps with the same height and pixel density, as the floor;
- the human-drawn sprites, as a reference point.

A second score uses the same descriptions. An LLM judge sees the description
and picks the subject it matches from the five subjects plus "none of these".
The result is a confusion matrix, which is easier to interpret than a cosine.
The judge's answer also checks the embedding score: if the two disagree a lot,
the embedding is the suspect.

The matrix is built separately for each describer and each author. For a
given describer, the human sprites' matrix calibrates that describer and the
shared judge together. It answers a narrow question:
given a sprite that a person drew of that subject, can the describer and judge
recover the subject at this resolution? If human frogs mostly come back as
"frog", a model whose frogs don't has drawn an unrecognizable frog. If human
frogs also fail, the describer is the limit, and that subject's model scores
say little. The human result is not a ceiling, because a model could draw a
clearer frog than our human artists did. It also depends on how good the human
sprites are, so they should be drawn to be recognizable, not to be clever.

Two more checks help read the matrix. Random bitmaps should come back mostly as
"none of these". If they don't, the judge is guessing. Some confusions are
expected from the subjects themselves. A plumber is a person, so plumber
sprites read as "a person" are partly right, and that cell should be
read apart from a frog read as a robot.

Results are saved under `experiments/<exp>/describe/<describer-id>/`, with
one record per design and repeat (the request, the reply, the embedding model and the
score). A different describer gets a different folder, so describers can be
compared and none of them overwrites another.

### Decisions made in the implementation

`tbd.eval.describe` settles the points this plan left open as follows. The
module docstring has the command line and the output layout.

- **What the describer sees.** It gets the design's cropped bitmap (its
  catalog key), centred in the 8-pixel sprite width. A design drawn at
  different positions is one catalog entry, so it needs one picture. The PNG
  has a margin of two sprite pixels, and its scale is the whole number that
  brings it closest to 256 pixels tall. The prompt says only that the image is
  a tiny one-color pixel-art sprite and asks for one short sentence on what it
  depicts. It does not mention games or characters, because either word would
  hint at an answer.
- **Rows mode is its own describer.** `--as rows` writes to a folder ending in
  `-rows`. It is an ablation, so its results sit beside the image results
  instead of replacing them.
- **Repeats differ by seed.** Repeat k uses the base seed plus k − 1, at
  temperature 0.7. With one seed, a local model would give the same answer
  three times, and the spread would always be zero. Anthropic models take no
  seed, so their repeats are independent draws.
- **The judge.** It is a required option with no default. It runs at
  temperature 0 with a fixed seed. Its options are the distinct `subject.txt`
  texts of the experiment's subjects, numbered in a fixed order, then "none of
  these". Its answer is read from the first number in the reply. The order is
  the same for every question, so a judge that favours the first option would
  bias every author alike.
- **Embeddings.** The description is embedded as written, with no task prefix.
  Each record keeps its cosine against every subject, not only its own.
- **Random baseline.** Each subject gets 20 random bitmaps by default
  (`--random`). Each one copies the height and set-pixel count of a model
  sprite of that subject, picked with a seeded random choice, and places the
  pixels uniformly. Their author is `random`.
- **Human baseline.** Human sprites that fail to parse are skipped with a
  warning. When there are none, the summary simply has no `human` author.
- **Confusion matrices.** A cell counts sample × repeat, so a design drawn 30
  times and described 3 times adds 90.
- **Confidence intervals.** They are percentile bootstraps with 2,000
  resamples of an author's samples, and the seed is fixed.
- **Resume and settings.** Each record is written once, after all three of its
  requests succeed. A rerun skips the records it finds, so raising `--repeats`
  sends only the new repeats. A failed request saves nothing, and the next run
  retries it. `settings.json` holds everything that would change a result,
  including the judge's options. A run with other settings is refused, and
  `--tag` starts a separate folder. A new subject in the experiment changes
  the options, so it also needs a new folder.
- **Checks before spending.** Before the first request, the run checks that
  Ollama has every Ollama model it needs (describers, judge and embedding
  model) and that the Anthropic API accepts its key. Without the check, a
  judge that isn't pulled fails after every describe request, and an
  Anthropic describer is billed for each of those requests while no record
  is saved. For the same reason, a describer stops after 5 failures in a row.
  An Anthropic error reply fails one request instead of the whole run.
- **A small first run.** `--limit N` describes only the N most-drawn designs,
  so the user can check a few real replies before the full run. `--dry-run`
  prints the requests and sends nothing.
- **Several records at once.** By default the run describes one record (a
  describe, an embed and a judge request) and waits for it to finish, so the
  GPU sits idle between requests. In the first fidelity run, on
  `t6-character-study`, each record took about 2 seconds with Mistral and
  about 4 with Haiku. `--parallel N` keeps up to N records in flight. Ollama
  answers requests together only when the server is started with
  `OLLAMA_NUM_PARALLEL` of at least N. A new record starts only when one
  finishes, so a stop never sends anything beyond the records already under
  way. Those records still finish and are saved if they succeed, after a stop
  for 5 failures in a row and after an unexpected error or Ctrl-C alike,
  because they may be billed. Ctrl-C therefore returns only once they finish.
  A record's seeds come from its repeat number, not from the order in which
  records finish, so the order changes nothing in it. A server that batches
  requests can still round its arithmetic slightly differently, so each record
  notes the `parallel` it was sent with. `--parallel` is not part of
  `settings.json`, so a run can resume with a different value.
- **Across describers.** `describe/summary.json` is rebuilt from every
  describer's summary on each run. It has the per-describer scores, their
  mean, and the 20 designs whose mean cosine differs most between describers.

## Authorship score

The authorship test stands on its own. It needs only the experiment's designs
and the catalog's grouping of exact duplicates. It does not wait for the
describers, the fidelity score or the human sprites. The first version
classifies among the models only. Human sprites join as one more author when
they exist, and the report then shows the results with and without them.

`python -m tbd.eval.authorship <exp>` trains a classifier to predict the author
(each model, plus `human` when there are human sprites) from the bitmap alone.
Each sprite is used as the model wrote it, top row first, and padded with
blank rows at the bottom to 8 × 16, giving 128 binary features. The classifier
does not get the position-normalized bitmap that the catalog uses. Where a
model places its figure, such as leaving a blank row on top, can be part of
its style. A second run on normalized bitmaps shows how much of the accuracy
comes from placement alone. The first classifier is logistic
regression. It is quick to train, and a linear model on 128 binary pixels is a
reasonable baseline at this data size. A small CNN is a follow-up if the linear
model beats chance only slightly.

Models repeat themselves, so a random split would put copies of the same
bitmap in both training and test, and the classifier would only have to
memorize them. To avoid this, the split is grouped by distinct design: all
copies of an exact design go to the same fold (grouped k-fold
cross-validation). Every sample is still used, duplicates included. Designs that differ by a pixel or two may still land
in different folds, and that is intended. A model that keeps drawing small
variations of the same figure has a recognizable style, and that style is what
this score measures. The report gives accuracy against chance (1 / number of
authors) and against always guessing the most common author, a per-author
confusion matrix, and the accuracy per subject. The per-subject results show
whether a model has a recognizable style or only a recognizable frog.

By default one classifier is trained on every subject at once. It never sees
which subject a sprite shows, so it has to find a style that holds across
subjects, and its per-subject accuracy is that one classifier's result on each
subject. `--per-subject` adds a classifier trained and tested on one subject
at a time, and the report sets the two side by side. The comparison shows how
much of a model's signature is a general style and how much is the way it
draws one particular subject. On design1's seven models, the classifier
trained on all subjects named the artist 70% of the time. The per-subject
classifiers scored 79% to 89%, which is higher on every subject, even though
each has a fifth of the data to learn from.

The classifier sees only the bitmap. NAME and NOTE probably identify a model
more easily than the drawing does, so a text-based classifier would answer a
different question. It can be added later as a separate score.

This step adds numpy and scikit-learn as a new optional extra, `study`, so the
base install stays light. CI installs the extra, so the authorship tests run
there instead of skipping.

Decisions made while building it (`src/tbd/eval/authorship.py` holds the
details and the output schema):

- **Too little data is a result, not an error.** An author with fewer than
  `--min-per-author` samples (default 10) is left out of a run, and the report
  lists it. With fewer than two authors left, or fewer than two distinct
  designs, the run is reported as too little data, with the reason and no
  score. Ten samples per author is a floor that makes a test fold meaningful,
  not a power calculation. The dry run, with five samples for most models,
  stops here.
- **Fewer designs than folds.** The run then uses one fold per distinct design
  and records how many folds it used.
- **Folds are stratified by author as well as grouped.** Grouped folds alone
  can leave an author with almost no examples in some training folds. Splitting
  with scikit-learn's `StratifiedGroupKFold`, shuffled by `--seed`, keeps the
  authors balanced as far as the groups allow.
- **Groups span subjects.** The group is the design key alone, so the same
  bitmap drawn for two subjects also shares a fold.
- **Human sprites are read for the experiment's subjects only.** They come from
  `tasks/<task>/<variant>/human/*.txt`, with archived tasks such as `t6` found
  the way task ids are resolved. A sprite of a subject no model drew could be
  told apart by what it shows rather than by its style, so it is not read. A
  file that would fail the design grade is skipped and counted.
- **The normalized pass places the cropped figure top-left** and pads it to the
  same 8 × 16, so both passes have the same 128 features.

## Human examples

Human sprites are optional for the study as a whole. Authorship runs without
them. Fidelity also runs without them, but its scores then have only the
random-bitmap floor and nothing to compare against at the top. The human author
is a single class. Splitting it by artist would need more sprites per artist
than we are likely to have.

### Drawn for the project (the main source)

People we know draw sprites from the exact prompt of each variant, about 10 per
subject. They go in `tasks/design1/<variant>/human/*.txt` in the reply format, so
the same parser reads them, and NOTICE.md records who drew them. Drawing them
for the project solves two problems. First, there is no licensing question.
Second, they are the right calibration for fidelity, because they were drawn
to be recognized from the same prompt the models got.

### Homebrew games (optional, never redistributed)

Sprites from Atari 2600 homebrew games are a possible second source. Only
games released in 2019 or earlier qualify. The cutoff is there to make sure a
person drew each sprite, because tools that could generate pixel art became
common in 2021–2022.

A homebrew game is its author's copyrighted work, even when it is free to
download. Crediting the author does not give us permission to copy it. Using
the sprites privately for research, and publishing only scores, is a much
weaker claim on the author's work than redistributing the sprites. So this
source is set up to never redistribute them, unless a game's license allows
reuse (GPL, MIT, Creative Commons) or its author gives permission:

- The repo holds only a manifest: game, author, year, the URL of the published
  source and which sprite table to read.
- A script fetches the source and extracts the sprites into a gitignored folder
  at run time.
- The catalog and reports never show a homebrew sprite. They show only scores.

Extraction reads the `.byte` tables in assembly or the `player0:` blocks in
batari Basic. It keeps only 8-wide sprites that are 8 to 16 rows tall, and only
the first frame of each animation. Each sprite is assigned to a subject by
hand, from what the game says it is.

Models have probably seen pre-2020 homebrews in training. The catalog flags any
model design that exactly matches a human sprite and counts it per model, as
copying rather than designing.

## Open questions for the user

- **Human sprites.** Who draws them, and whether the homebrew manifest is worth
  building. Neither one blocks the authorship test.
- **Models.** Which models are in the first run. Authorship accuracy depends on
  how many authors there are, so the list should be fixed before the run.

## Beads

Epic tbd-2u0, "Character design study (Task 6)". Its children follow the sections
above: the task folder and `grade_reply` hook, the experiment, the catalog, the
describer and fidelity score, the authorship classifier and the human sprites.
