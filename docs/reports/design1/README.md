# Design report: the design1 character study

Seven AI models each drew 50 Atari 2600 player sprites of five subjects: a person, a crab, a frog, a plumber and a robot. This report asks two questions about those sprites:

- **Authorship:** can a classifier tell which model drew a sprite from its pixels alone?
- **Fidelity:** can another model, shown only the pixels, tell what the sprite shows?

Open `index.html` through a web server, because the page loads `data.json` with `fetch`. For example, run `python -m http.server -d docs/reports/design1` and browse to http://localhost:8000. The page has an introduction, a summary, an authorship page, a fidelity page, one page per subject, and a Method page. The Method page lists the nine experiment runs and the exact commands, and gives a brief for an AI assistant that wants to repeat the study.

## Rebuilding the data

`data.json` is built from the scores in `experiments/design1-all/`: the catalog, the authorship score and the three describe runs. The Method page gives the commands that make them. Then, from the repository root:

```
docs/reports/design1/build/build.sh
```

This runs the scripts in `build/` in order, and each one adds its part to `data.json`:

1. `report_data.py` starts the file with the catalog and authorship results.
2. `fidelity_data.py` adds the fidelity results.
3. `dims.py` adds the size analysis, which asks whether a sprite's dimensions alone name its artist.
4. `featured.py` adds the featured examples.
5. `words.py` adds the word counts.
6. `topwords.py` adds each describer's most frequent words.
7. `robustness.py` adds three checks on the headlines: authorship on a subject the classifier has never seen, and fidelity counted two other ways (person, plumber and robot as one humanlike answer, and each distinct design once).

A rebuild from the same scores gives the same file, byte for byte. `experiments/` is not in the repository, so a fresh checkout has to run the experiments and scores first.

`data.json` holds the describers' descriptions of the example sprites. Those are model output, kept so that the pages can show what each describer said.

## Credits

Thanks to the Atari 2600 homebrew community and the [AtariAge forums](https://www.atariage.com/forums), whose knowledge of the 8-pixel player graphic shaped every prompt in this study. The report runs on the tools credited in the [main README](../../../README.md): DASM, racer and Stella among them. The fidelity score uses open models served by [Ollama](https://ollama.com/): Phi-4 (Microsoft), Mistral Small 3.2 (Mistral AI) and nomic-embed-text (Nomic). The artists and describers were reached through the Anthropic API and [OpenRouter](https://openrouter.ai/).
