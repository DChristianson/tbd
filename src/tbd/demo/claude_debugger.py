"""The Claude Code backend of the debugging queue (tbd.demo.debug): runs
Claude Code headless (claude -p) on one request, inside the sandbox image.

The container is the boundary (bead tbd-ugo.13.2). It sees one scratch
folder, mounted at /work, holding a copy of the request (request.json,
instructions.md, inputs/) and an empty out/. It also sees, read-only at
/refs, the reference documents when the config names a folder of them.
It does not see the checkout, experiments/ or the fact store, so it can't
copy a passing program (the task's reference game, another model's game)
into its fix. The image (docker/worker.Dockerfile, stage "debugger") holds
DASM, racer-check, the standard headers and a `check` command, and nothing
of tbd. When the run ends, only out/ is copied back into the request.

Claude Code's own permission rules are a second layer. It runs with
--permission-mode dontAsk and a short list of allowed tools: reading and
writing files, and running check, dasm and racer-check. Anything else is
refused without asking.

It logs in with the token `claude setup-token` prints, passed to the
container from the worker's environment (CLAUDE_CODE_OAUTH_TOKEN by
default). The token is never written into a request or the image. --bare
is not used, because in bare mode Claude Code reads only an API key.

The config (load_backend), for example demo/debugger.yaml:

    backend: claude-code
    time_limit_s: 900
    options:
      image: tbd-debugger        the sandbox image
      model: opus
      refs: /path/to/references  optional, mounted read-only at /refs

runner "local" runs the same command directly in the scratch folder, with
no container and no isolation. It exists for tests and for trying the
plumbing; the `check` command and /refs are not there.
"""

from __future__ import annotations

import json
import os
import secrets
import shutil
import subprocess
import tempfile
import threading
from dataclasses import dataclass, field
from pathlib import Path

# The tools the agent may use; --permission-mode dontAsk refuses the rest.
ALLOWED_TOOLS = ("Read", "Write", "Edit", "Glob", "Grep",
                 "Bash(check:*)", "Bash(dasm:*)", "Bash(racer-check:*)", "Bash(ls:*)")
DISALLOWED_TOOLS = ("WebSearch", "WebFetch")
TRANSCRIPT = "transcript.jsonl"

NOTES = """Notes on your environment:
- Your working folder is /work. It holds request.json, instructions.md and
  inputs/, which you only read, and out/, where you write your answer.
- `check FILE` assembles FILE with DASM (vcs.h and macro.h are on the include
  path) into out/build/prog.bin, and runs inputs/check.toml on it with
  racer-check, printing the result as JSON. Run `check out/fixed.asm` to test
  your fix. dasm and racer-check can also be run directly.
- {refs}
- Nothing outside /work and /refs is available to you, and nothing else is
  needed."""
WITH_REFS = ("Reference documents are in /refs, each with a note of its source and\n"
             "  licence. Cite them by file name and section.")
NO_REFS = "No reference documents are available. Cite the tool runs you made."


def prompt(refs: bool) -> str:
    return ("You are the debugging agent that instructions.md describes. Read "
            "/work/instructions.md and the request, and follow the instructions.\n\n"
            + NOTES.format(refs=WITH_REFS if refs else NO_REFS))


def claude_args(model: str, refs: bool, command: list[str] | None = None) -> list[str]:
    return [*(command or ["claude"]), "-p", prompt(refs), "--model", model,
            "--output-format", "stream-json", "--verbose",
            "--permission-mode", "dontAsk",
            "--allowedTools", *ALLOWED_TOOLS, "--disallowedTools", *DISALLOWED_TOOLS,
            "--strict-mcp-config"]


def summarize(transcript: Path) -> dict:
    """The model and the result from a stream-json transcript: {"model",
    "cost_usd", "turns", "error"}. A line that isn't JSON is skipped."""
    out: dict = {"model": None, "cost_usd": None, "turns": None, "error": None}
    try:
        lines = transcript.read_text().splitlines()
    except OSError:
        return out
    for line in lines:
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if not isinstance(event, dict):
            continue
        if event.get("type") == "system" and event.get("model"):
            out["model"] = event["model"]
        elif event.get("type") == "result":
            out["cost_usd"] = event.get("total_cost_usd")
            out["turns"] = event.get("num_turns")
            if event.get("is_error"):
                out["error"] = str(event.get("result") or event.get("subtype") or "error")[:500]
    return out


def scrub(folder: Path, secret: str | None) -> None:
    """Replace `secret` with [redacted] in every file under folder."""
    if not secret or len(secret) < 8:
        return
    needle, mask = secret.encode(), b"[redacted]"
    for path in folder.rglob("*"):
        if path.is_file() and not path.is_symlink():
            data = path.read_bytes()
            if needle in data:
                path.write_bytes(data.replace(needle, mask))


def copy_regular_files(src: Path, dest: Path, skip: tuple[str, ...] = ()) -> None:
    """Copy the plain files under src into dest, keeping their folders. A
    symlink is never followed or copied: the agent made the files, and a
    link it left would resolve on this machine, outside the container (to
    the task's reference game, say), when the server reads it."""
    for root, dirs, files in os.walk(src, followlinks=False):
        here = Path(root)
        dirs[:] = [d for d in dirs if not (here / d).is_symlink()]
        for name in files:
            path = here / name
            rel = path.relative_to(src)
            if path.is_symlink() or not path.is_file() or (here == src and name in skip):
                continue
            (dest / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(path, dest / rel)


@dataclass
class ClaudeCodeBackend:
    image: str = "tbd-debugger"
    model: str = "opus"
    refs: str | None = None
    runner: str = "docker"                 # "docker", or "local": no isolation
    token_env: str = "CLAUDE_CODE_OAUTH_TOKEN"
    docker: str = "docker"
    memory: str = "4g"
    command: list[str] | None = None       # replaces `claude`, for tests
    name: str = field(default="claude-code", init=False)
    # The containers running now (name: process), so a worker running several
    # at once can stop them all.
    _active: dict = field(default_factory=dict, init=False, repr=False)
    _lock: threading.Lock = field(default_factory=threading.Lock, init=False, repr=False)

    def __post_init__(self):
        if self.runner not in ("docker", "local"):
            raise ValueError(f"runner: docker or local, not {self.runner!r}")
        if self.refs is not None and not Path(self.refs).is_dir():
            raise ValueError(f"refs: {self.refs} is not a folder")

    def argv(self, work: Path, container: str) -> list[str]:
        args = claude_args(self.model, self.refs is not None, self.command)
        if self.runner == "local":
            return args
        mounts = ["-v", f"{work}:/work"]
        if self.refs:
            mounts += ["-v", f"{Path(self.refs).resolve()}:/refs:ro"]
        # -e NAME with no value passes the worker's own value, so the token
        # never appears in the command line.
        return [self.docker, "run", "--rm", "--name", container, "--init",
                "--cap-drop=ALL", "--security-opt", "no-new-privileges",
                "--memory", self.memory, "--pids-limit", "512",
                *mounts, "-w", "/work", "-e", self.token_env, self.image, *args]

    def run(self, request_dir: Path, out_dir: Path, time_limit_s: float) -> dict:
        if self.runner == "docker" and not os.environ.get(self.token_env):
            raise RuntimeError(f"{self.token_env} is not set: run `claude setup-token` and "
                               "export the token before starting the worker")
        with tempfile.TemporaryDirectory(prefix=".work-", dir=request_dir) as tmp:
            work = Path(tmp)
            for name in ("request.json", "instructions.md"):
                shutil.copy(request_dir / name, work / name)
            shutil.copytree(request_dir / "inputs", work / "inputs")
            (work / "out").mkdir()
            container = f"tbd-debug-{request_dir.name}-{secrets.token_hex(3)}"
            transcript = out_dir / TRANSCRIPT
            with open(transcript, "w") as stdout, open(out_dir / "stderr.txt", "w") as stderr:
                proc = subprocess.Popen(self.argv(work, container), cwd=work, stdout=stdout,
                                        stderr=stderr, stdin=subprocess.DEVNULL)
                with self._lock:
                    self._active[container] = proc
                try:
                    proc.wait(timeout=time_limit_s)
                except subprocess.TimeoutExpired:
                    self._stop(proc, container)
                    raise TimeoutError(f"the agent ran past its time limit of {time_limit_s:.0f} s")
                except BaseException:   # Ctrl-C in the worker: don't leave the container running
                    self._stop(proc, container)
                    raise
                finally:
                    with self._lock:
                        self._active.pop(container, None)
            copy_regular_files(work / "out", out_dir, skip=(TRANSCRIPT, "stderr.txt"))
            # The token is in the agent's environment, which it can read (through
            # /proc), and anything it read is in the transcript. Its value is
            # taken out of every file that comes back, because they are served.
            scrub(out_dir, os.environ.get(self.token_env))
            about = summarize(transcript)
        if proc.returncode != 0 or about["error"]:
            why = about["error"] or (out_dir / "stderr.txt").read_text()[-500:].strip()
            raise RuntimeError(f"claude exited with {proc.returncode}: {why}")
        return {"model": about["model"], "cost_usd": about["cost_usd"],
                "transcript": f"out/{TRANSCRIPT}"}

    def stop_all(self) -> None:
        """Stop every container this backend is running."""
        with self._lock:
            active = list(self._active.items())
        for container, proc in active:
            self._stop(proc, container)

    def _stop(self, proc: subprocess.Popen, container: str) -> None:
        if self.runner == "docker":   # killing the docker client leaves the container running
            try:
                subprocess.run([self.docker, "kill", container], capture_output=True, timeout=30)
            except (OSError, subprocess.SubprocessError):
                pass
        proc.kill()
        proc.wait(timeout=30)
