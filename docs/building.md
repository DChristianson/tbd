# Building TBD

How to build DASM, racer-check and, optionally, stella-core and batari Basic, in the dev container or on a Mac. This page was moved from the README.

## In the dev container (recommended)

Open the folder in VS Code and choose **Reopen in Container**. The image
installs DASM 2.20.14.1, batari Basic 1.9 (in `/opt/batari-basic`, found
through `TBD_BATARI`), Rust 1.100.0, Python and CMake, and `post-create.sh`
then builds:

- a Python venv at `~/venv` with `tbd` installed (`.[test]`)
- `racer-check` into `vendor/racer/target-linux/` (found through `TBD_RACER_CHECK`)
- optionally, `stella-core` into `stella-core/build-linux/` (found through
  `TBD_STELLA_CORE`). Set `TBD_SKIP_STELLA=1` to skip it; a failed Stella
  build only prints a warning. Build it later with
  `bash .devcontainer/build-stella.sh`.

For the Claude API, also install the eval extra: `pip install -e '.[eval]'`.
Details, including the safety setup: [.devcontainer/README.md](../.devcontainer/README.md).

For the authorship score (`python -m tbd.eval.authorship`), install the study
extra, numpy and scikit-learn: `pip install -e '.[study]'`. Its tests skip without it.

## On a Mac, without the container

Needs Homebrew, Python 3.11+ and Rust (`rustup`).

```sh
brew install dasm

python3 -m venv .venv && source .venv/bin/activate
pip install -e '.[test,eval]'

cargo build --release --manifest-path vendor/racer/Cargo.toml
```

Optional, for the Stella cross-checks (needs CMake and a C++20 compiler, the
Xcode command-line tools):

```sh
brew install cmake
cmake -S stella-core -B stella-core/build -DCMAKE_BUILD_TYPE=Debug
cmake --build stella-core/build -j8
```

Optional, for batari Basic programs (needs the Xcode command-line tools,
which include flex). It builds into `build/batari-basic/`, where `tbd` looks
by default; set `TBD_BATARI` to use another folder:

```sh
bash .devcontainer/build-batari.sh build/batari-basic
```

The Mac and the container build into different folders (`build/` and
`target/` on the Mac, `build-linux/` and `target-linux/` in the container),
so both can share one checkout.

## Check the build

```sh
pytest -q
```

All tests should pass. Tests that need `stella-core`, `racer-check` or batari Basic
are skipped, with a message, if those aren't built; without Stella, that's the
Stella cross-checks only.

CI runs the same suite on every pull request and push to `main`
(`.github/workflows/tests.yml`), with DASM and racer-check built and without
Stella.

