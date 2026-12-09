#!/bin/sh
# Set up this Mac to run the debugging worker (python -m tbd.demo.debug work):
# DASM, a Python 3.11+ virtualenv with tbd in it, racer-check, and the
# debugging agent's sandbox image (docker/worker.Dockerfile, stage "debugger").
# Each step is skipped when it is already done, so it is safe to run again.
#
#   docker/debugger/setup-mac.sh          from anywhere in the checkout
#
# Needs Homebrew, Rust (rustup) and Docker Desktop running.
set -eu
cd "$(dirname "$0")/../.."

say() { printf '\n== %s\n' "$*"; }

docker info >/dev/null 2>&1 || { echo "Docker isn't running: start Docker Desktop first." >&2; exit 1; }
command -v cargo >/dev/null || { echo "cargo not found: install Rust with rustup (https://rustup.rs)." >&2; exit 1; }

say "DASM"
command -v dasm >/dev/null || brew install dasm
dasm 2>&1 | head -1 || true

say "Python 3.11 or later"
new_enough() { "$1" -c 'import sys; sys.exit(sys.version_info < (3, 11))' 2>/dev/null; }
py=""
for candidate in python3.13 python3.12 python3.11 python3; do
    if command -v "$candidate" >/dev/null && new_enough "$candidate"; then
        py=$candidate
        break
    fi
done
if [ -z "$py" ]; then
    brew install python@3.12
    py="$(brew --prefix python@3.12)/bin/python3.12"
fi
"$py" --version

say "the virtualenv (.venv)"
if [ -d .venv ] && ! new_enough .venv/bin/python; then
    echo ".venv was made with a Python older than 3.11; making it again"
    rm -rf .venv
fi
[ -d .venv ] || "$py" -m venv .venv
.venv/bin/python -m pip install -q --upgrade pip
.venv/bin/python -m pip install -q -e '.[test,eval]'
.venv/bin/python --version

say "racer-check"
cargo build --release --manifest-path vendor/racer/Cargo.toml

say "the sandbox image (tbd-debugger)"
docker build -f docker/worker.Dockerfile --target debugger -t tbd-debugger .

say "what the sandbox holds"
docker run --rm tbd-debugger sh -c '
    echo "/:"; ls /
    echo "/work (should be empty):"; ls -A /work
    echo "tools:"; which dasm racer-check check claude
    claude --version'

say "ready"
cat <<'EOF'
Next, in this shell:
  source .venv/bin/activate
  claude setup-token                        # prints a long-lived login token
  export CLAUDE_CODE_OAUTH_TOKEN=...
  python -m tbd.demo.debug work --debugger demo/debugger.yaml --out <folder> --once
EOF
