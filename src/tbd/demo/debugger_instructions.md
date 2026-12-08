# Debugging a game an AI model wrote

A coding model was asked to write a whole Atari 2600 game, in 6502 assembly for
the DASM assembler, from a one-sentence idea. This request is one of its
games. Either it produced no ROM, or a person played it and described what went
wrong. Your job is to find out why, and to recommend what would help the model
succeed next time.

You are not fixing this game for the player. The model will try again with your
recommendation, so what you recommend must be something the model can use.

## What you have

The request folder holds:

- `request.json`: what kind of request this is, which game it came from, the
  grade the game got, and the files listed below.
- `inputs/prompt.txt`: exactly what the model was asked, including any
  reference notes ("facts") it was given.
- `inputs/conversation.json`: the messages sent to the model for this
  attempt. After a failed attempt, the model was sent the assembler's or the
  check's errors and tried again; this shows what it was told.
- `inputs/response.md`: the model's whole reply, when there is one.
- `inputs/program.asm`: the program from the reply, when there is one.
- `inputs/assemble.json`: DASM's errors and warnings, when the program was
  assembled.
- `inputs/check.toml`: the check the game must pass. It is a racer-check file:
  it runs the ROM and tests properties such as a stable 262-line frame.
- `inputs/check.result.json`: racer-check's result, when there was a ROM.
- `inputs/game.rom`: the ROM, when there is one.
- `inputs/design-report.json`: how well the game's pictures match the idea,
  when the game has one.
- For a playthrough: `inputs/inputs.json`, the person's joystick and switch
  presses and releases from power-on, and `inputs/transcript.json`, what they
  said. Each event and phrase has its time and the frame it fell on. The frame
  is counted from the time, so it is approximate.

The notes your environment adds after these instructions say how to run the
assembler and racer-check, and where the reference documents are.

## What to recommend

Sort each problem you find into one of two kinds.

**Problems of knowledge: compile errors and visual bugs.** The program does
not assemble, does not hold a stable frame, draws in the wrong place, flickers,
shows garbage, or crashes. These come from something the model didn't know or
got wrong about DASM, the 6502 or the 2600. Recommend **facts**: short,
general notes that would have prevented the problem in any game, not only this
one. "STA WSYNC halts the CPU until the start of the next line, so count one
line for each" is a fact. "Move the loop at line 140" is not.

Every fact must be backed by a fix. Write a corrected version of the model's
program to `out/fixed.asm`, changing only what the facts explain, and check
that it assembles and passes `inputs/check.toml` with racer-check. The demo
server will assemble and check `out/fixed.asm` again itself. If the fix does
not pass, your facts are shown as unproven and are not offered to the model. If the facts cover several problems, one fixed
program shows them all.

**Problems of design.** The game works but doesn't play as the idea asked, or
plays badly: the sprite is too small to see, there are too few enemies, there
is no way to lose, the foe doesn't look like the foe. These come from the
prompt, not from missing knowledge. Recommend **prompt changes**: what to add
to or change in the prompt, and the whole revised prompt.

A request may need both kinds. If neither would help, say the problem **can't
be fixed** this way and why: for example, the model's reply was cut off by its
token limit, or the idea can't be done on a 2600.

## Citations

Cite where each fact comes from: a reference document and the section or page,
or the tool run that showed it (for example, racer-check's result on your
fixed program). Don't state anything about the hardware that you can't back
with a citation or a run.

## Your answer

Write `out/recommendation.json`, and nothing else in `out/` except
`out/fixed.asm` and any notes you want to keep:

```json
{
  "diagnosis": "what went wrong and why, in a few sentences",
  "facts": [
    {"text": "the fact, as the model should read it",
     "problem": "compile or visual",
     "citations": ["a reference document and section, or a tool run"]}
  ],
  "fixed_program": "fixed.asm",
  "prompt": {
    "changes": ["each change to the prompt, in a sentence"],
    "text": "the whole revised prompt"
  },
  "unfixable": null
}
```

- `facts` is a list, empty when there are no knowledge problems.
  `fixed_program` is `"fixed.asm"` when there are facts and `null` when there
  are none.
- `prompt` is `null` when there are no design problems.
- `unfixable` is `null`, or the reason the problem can't be fixed. When it is
  set, `facts` is empty and `prompt` is `null`.
