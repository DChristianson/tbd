# What's in the repository

What each folder holds, and its license. This page was moved from the README. Design documents are in [design/](design/), starting with [atari-2600-synthesis-agent.md](design/atari-2600-synthesis-agent.md) and the experiment plan, [experiment-grid.md](design/experiment-grid.md). Work items are tracked in beads (`bd ready`).

| Path | What it is | License |
|---|---|---|
| `src/tbd/tools/` | `assembler` (wraps DASM), `batari` (compiles batari Basic programs) and `emulator` (drives `stella-core`; used only by tests) | MIT |
| `src/tbd/eval/` | `grading` (extract, assemble, racer-check, categorize), `models` / `claude_client` (Ollama / Claude), `tasks` / `checks` (task specs and running their checks), `case0` (the eval CLI), `regrade`, `report` (grid report), `designs` / `catalog` (design tasks: sprite replies and the catalog of distinct designs), `authorship` (which model drew a sprite), `describe` (the fidelity score) | MIT |
| `vendor/racer/` | `racer-check`: the grader. Simulator and property checker, from racer, with one local change (see its `NOTICE.md`) | MIT |
| `stella-core/` | **Optional.** Headless Stella 7.0c core: a reference emulator for cross-checking the grader, not used by the eval | GPL-2.0-or-later |
| `docs/reports/design1/` | The design report on the design1 character study: one HTML page, its data file, and the scripts in `build/` that rebuild the data from the scores ([README](reports/design1/README.md)) | MIT |
| `tasks/<task>/<variant>/` | Task specs: prompt, reference program, check files, optional `check.py` ([design/task-spec.md](design/task-spec.md)). `t1/canonical` is Case 0 / Task 1 | MIT |
| `vendor/atari2600/` | DASM's `vcs.h` / `macro.h`, the standard headers every program includes | GPL-2.0-or-later |
| batari Basic (not in the repo) | **Optional.** The BASIC-to-2600 compiler for tasks whose programs are written in batari Basic. `.devcontainer/build-batari.sh` downloads release 1.9 from [batari-Basic/batari-Basic](https://github.com/batari-Basic/batari-Basic), checks its SHA-256 and builds it | Compiler: GPL-2.0. Its 6502 includes, and the code it generates: CC0. ROMs it builds belong to whoever wrote the program (its `LICENSE.txt`) |


## Licenses

MIT (see [LICENSE](../LICENSE)), except `stella-core/` (GPL-2.0-or-later) and
the vendored `vcs.h` / `macro.h` (GPL-2.0-or-later); see the `NOTICE.md`
files in those folders. batari Basic is not part of the repo: it is
downloaded and built at a pinned release, under its own licence (GPL-2.0 for
the compiler, CC0 for its includes).
