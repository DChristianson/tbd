# TBD: the TIA Benchmark Dojo

TBD asks AI models to write Atari 2600 programs, then runs each program in a cycle-accurate simulator to check what it draws. The 2600 can't store a picture: a program draws each line of the screen as the TV shows it, so a program either holds a steady picture on every frame or it doesn't.

## Reports

- **[Tier 1 results](results.md):** can a model hold a steady 262-line frame and fill it with the colors asked for? Scores for frontier and open models, with and without reference notes and retries.
- **[Design report](reports/design1/):** seven models each drew 50 sprites of five subjects. Can a classifier tell which model drew a sprite, and can another model tell what it shows?

The code, the tasks and every saved run's method are in the [repository](https://github.com/DChristianson/tbd).

## Credits

TBD stands on other people's work, and we thank them: DASM, the assembler every program is built with; racer and its contributors, for racer-check, which checks every frame; Stella, the reference emulator; 6502.ts and its Stellerator emulator; the Atari 2600 homebrew community and the AtariAge forums, whose documents taught everyone who writes for this machine; and Metergraph and other independent testers, whose model comparisons helped choose the models we run.
