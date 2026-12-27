"""Case 0 local eval: prompt -> model -> dasm -> racer-check -> attempt log.

One grid cell (docs/design/experiment-grid.md): a task variant, a fact
condition, a model, one-shot or tool-feedback. The task comes from
tasks/<task>/<variant>/ (tbd.eval.tasks, docs/design/task-spec.md); grading is
tbd.eval.checks and tbd.eval.grading; the model is tbd.eval.models /
claude_client. Facts (tbd.eval.facts, facts/README.md) go in the first user
message as a "Reference notes" block before the task prompt; --facts none
(the default) sends the prompt unchanged. A generic harness replaces this
runner in tbd-818.5.

    python -m tbd.eval.case0 --model llama3.1 --samples 10
    python -m tbd.eval.case0 --model qwen3.5 --task t1 --variant canonical --mode tool-feedback
    python -m tbd.eval.case0 --model qwen3.5 --facts contributed

Output, one folder per job and one per attempt. Runs are never deleted or
overwritten: an existing job folder is an error; pick a new --experiment.
The contract in full: docs/design/execution.md, "Execution contract".

    experiments/{experiment_id}/manifest.json   git SHA, run code, toolchain (image digest, DASM, racer-check)
    experiments/{experiment_id}/jobs/{job_id}/
        config.json            the cell: model, digest, options, prompt, grader, toolchain
        model_template.txt     the chat template Ollama wraps messages in
        metrics.json           status (running / completed / interrupted / failed) + results;
                               pid, host and updated_at, rewritten after every attempt
        attempts.jsonl         one line per attempt (same as each attempt.json)
        console.log            everything the job printed (stdout and stderr together)
        sample-NN/attempt-N/
            request.json       exact body sent to Ollama
            response.json      Ollama's raw reply (content, thinking, timings, done_reason)
            response.md        the reply text
            thinking.md        the model's thinking, if any
            stream.jsonl.gz    streamed chunks as received, gzipped when the attempt ends
                               (stream.jsonl while it runs, and in runs saved before 2026-12-27)
            design.json        design variants: the parsed NAME, NOTE and ROWS
            design.png         design variants: the sprite, when the reply passed
            game.json          full-game variants: the reply's name, manual and character rows
            character.png      full-game variants: the character picture, if the reply drew one
            screenshot.png     full-game variants: frame 30 of the program, if it assembled
            prog.asm           extracted program (absent if none); with --fix-syntax on,
                               the fixed program when the fixer changed it
            prog.orig.asm      the extracted program, when the fixer changed it
            assemble.json      DASM result (assemble.orig.json: the extracted program's)
            <check>.toml       each check file run (and any accepted-color re-run)
            <check>.result.json  racer-check's raw JSON
            attempt.json       the attempt record
            error.txt          if the request failed (a timeout or a server error)
"""

from __future__ import annotations

import argparse
import json
import os
import signal
import socket
import subprocess
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from tbd.eval import compact, facts, spend, tasks
from tbd.eval.checks import grade_attempt
from tbd.eval.grading import Grade, extract_code
from tbd.eval.jobrecords import compute, console_log, run_code, toolchain
from tbd.eval.models import (IDLE_TIMEOUT_S, MAX_OUTPUT_TOKENS, OLLAMA, REQUEST_TIMEOUT_S,
                             RequestFailed, model_digest, model_template, ollama_chat)
from tbd.paths import RACER_CHECK, ROOT


# ---------------------------------------------------------------- model

# A cut-off reply is often a repetition loop as long as the output cap. Echoing all of it
# back fills the context window (Ollama then silently drops the oldest tokens, prompt
# first), so the retry sees only its start. The full reply is still saved with the attempt.
TRUNCATED_ECHO_CHARS = 2000


def feedback(asm_rec: dict | None, grade: Grade, design: bool = False) -> str:
    if design:
        # A design variant's reply: the only feedback is on the format.
        what = ("Your reply hit the output length limit before it was complete."
                if grade.category == "truncated" else
                "There was no design in your reply." if grade.category == "refusal" else
                f"Your reply didn't follow the format: {grade.detail}.")
        return f"{what}\n\nReply again in exactly the format asked for."
    if grade.category == "truncated":
        what = ("Your reply hit the output length limit before the program was complete, "
                "so there was no complete ```asm code block to assemble.")
    elif grade.category == "refusal":
        what = "There was no program in your reply."
    elif grade.category == "no_code":
        what = "I couldn't find a complete program in a single ```asm code block."
    elif grade.category == "assemble_error":
        what = "DASM reported errors:\n" + "\n".join(asm_rec["errors"][:10])
    else:
        what = f"It assembled, but running it in an emulator failed: {grade.detail}"
    return f"{what}\n\nFix it and reply with the complete program in a single ```asm code block."


def echoed_reply(resp: dict, text: str, grade: Grade):
    """The assistant turn sent back on a retry: the reply as given, unless it was cut off."""
    if grade.category == "truncated" and len(text) > TRUNCATED_ECHO_CHARS:
        return text[:TRUNCATED_ECHO_CHARS] + "\n[... reply cut off at the output length limit]"
    return resp.get("assistant_content") or text


# ---------------------------------------------------------------- run

def git_sha() -> str:
    """The checkout's commit; in an image built without .git, the TBD_GIT_SHA it was
    built with (docker/worker.Dockerfile's GIT_SHA build argument)."""
    try:
        sha = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True,
                             text=True).stdout.strip()
    except OSError:
        sha = ""
    return sha or os.environ.get("TBD_GIT_SHA", "")


# Attempts that end the sample: the request failed, so there is no reply to give feedback on.
REQUEST_FAILED = ("timeout", "server_error")


def run_job(args, sample: int, job_dir: Path, log, on_attempt=None) -> dict:
    """One sample. on_attempt() is called after each attempt is logged (the heartbeat)."""
    seed = args.seed + sample
    server_errors = 0
    messages = [{"role": "user", "content": first_message(args)}]
    budget = 1 if args.mode == "one-shot" else 1 + args.retries
    for attempt_no in range(1, budget + 1):
        ceiling = None
        if getattr(args, "budget_usd", None) is not None:
            # Send the request only if its most possible cost fits in the cap,
            # beside what is spent and what other jobs have in flight; then
            # hold that amount until the attempt's real cost is logged.
            ceiling = (spend.request_ceiling(args.price, messages, effective_max_tokens(args))
                       if args.price else 0.0)
            with spend.locked(args.ledger.exp_dir):
                spend.check(args.ledger, args.budget_usd, ceiling, own=job_dir)  # BudgetReached
                if ceiling:
                    spend.reserve(job_dir, ceiling, args.timeout)
        t0 = time.monotonic()
        workdir = job_dir / f"sample-{sample:02d}" / f"attempt-{attempt_no}"
        try:
            resp = chat(args, messages, seed, workdir)
        except RequestFailed as e:   # a timeout or a server error
            resp = {**e.partial, "error": str(e), "error_category": e.category}
            workdir.mkdir(parents=True, exist_ok=True)
            (workdir / "error.txt").write_text(resp["error"] + "\n")
        wall_ms = int((time.monotonic() - t0) * 1000)
        text = resp.get("message", {}).get("content", "")
        thinking = resp.get("message", {}).get("thinking", "")
        code = extract_code(text)
        fix_rec = None
        empty = {"ok": False, "errors": [], "warnings": []}
        if "error" in resp:
            asm_rec, grade = empty, Grade(False, resp["error_category"], detail=resp["error"])
            workdir.mkdir(parents=True, exist_ok=True)
        elif resp.get("done_reason") == "refusal":
            asm_rec, grade = empty, Grade(False, "refusal")
            workdir.mkdir(parents=True, exist_ok=True)
        elif args.spec.is_design:
            # A picture, not a program: the variant grades the reply itself.
            code, asm_rec = None, None
            grade = args.spec.grade_reply(text, workdir)
            if not grade.ok and resp.get("done_reason") in ("length", "max_tokens"):
                grade = Grade(False, "truncated", detail=grade.detail)
        elif code is None and resp.get("done_reason") in ("length", "max_tokens"):
            asm_rec, grade = empty, Grade(False, "truncated")
            workdir.mkdir(parents=True, exist_ok=True)
        elif code is None:
            asm_rec, grade = {"ok": False, "errors": [], "warnings": []}, Grade(False, "no_code")
            workdir.mkdir(parents=True, exist_ok=True)
        else:
            asm_rec, grade, fix_rec = grade_attempt(args.spec, code, workdir, args.random_seeds,
                                                    args.fix_syntax == "on")
        # The variant's own files for the attempt, if its check.py has the
        # hook (a full-game variant's name, manual and screenshot). A hook
        # that fails is recorded, and the attempt keeps its grade.
        extra = None
        if text and "error" not in resp:
            try:
                extra = args.spec.after_attempt(text, workdir)
            except Exception as e:   # noqa: BLE001 -- the hook is a variant's own code
                extra = {"error": f"{type(e).__name__}: {e}"[:300]}
        record = {
            "sample": sample, "seed": seed, "attempt_no": attempt_no,
            "prompt": messages[-1]["content"], "response": text, "thinking": thinking,
            "done_reason": resp.get("done_reason"), "code": code,
            "fact_ids_in_context": list(args.fact_ids), "assemble": asm_rec, "grade": grade.to_dict(),
            # With --fix-syntax on and a program: assembled as written / after the
            # fix, and the rules that fired (tbd.eval.fixer.assemble_with_fixer).
            "fix": fix_rec,
            # What the variant's after_attempt hook returned; None without one.
            "after_attempt": extra,
            "tokens": {"prompt": resp.get("prompt_eval_count"), "output": resp.get("eval_count"),
                       "chunks_received": resp.get("chunks"),
                       "tokens_per_s": round(resp["eval_count"] / (resp["eval_duration"] / 1e9), 1)
                       if resp.get("eval_duration") else None},
            "wall_ms": wall_ms,
            "provider": args.provider, "requested_model": args.model,
            "served_model": resp.get("served_model", args.model),
            "fallback_ran": resp.get("fallback_ran", False), "cost_usd": resp.get("cost_usd"),
            # Whether this provider records each attempt's cost (tbd.eval.spend).
            "metered": spend.metered(args.provider, getattr(args, "base_url", None)),
            # The most this request could cost (tbd.eval.spend), counted in its
            # place if it recorded no cost; None when the run had no cap.
            "cost_ceiling_usd": ceiling or None,
            # openai-compat: the provider's usage as reported (tokens, and cost on
            # OpenRouter) and the provider a gateway routed the request to.
            "usage": resp.get("usage"), "served_provider": resp.get("served_provider"),
        }
        (workdir / "attempt.json").write_text(json.dumps(record, indent=2))
        log.write(json.dumps(record) + "\n")
        log.flush()
        spend.release(job_dir)   # the attempt's cost is in the log now
        try:   # nothing reads the stream once the attempt has ended (tbd.eval.compact)
            compact.compress_stream(workdir)
        except (compact.CompactError, OSError) as e:
            print(f"  stream.jsonl left uncompressed: {e}", flush=True)
        print(f"  sample {sample} attempt {attempt_no}: {grade.category}"
              + (f" ({grade.detail[:100]})" if grade.detail else ""), flush=True)
        server_errors += grade.category == "server_error"
        if on_attempt:
            on_attempt()
        if attempt_no == 1:
            # How attempt 1 went, kept whatever later attempts do: a sample that
            # passes on a retry still counts under its first category and near miss.
            first = "pass" if grade.ok else grade.category
            first_near = grade.near_miss
        if grade.category in REQUEST_FAILED:
            return {"passed": False, "attempts": attempt_no, "first_category": first,
                    "near_miss": first_near, "server_errors": server_errors}
        if grade.ok:
            return {"passed": True, "attempts": attempt_no, "first_category": first,
                    "near_miss": first_near, "server_errors": server_errors}
        messages += [{"role": "assistant", "content": echoed_reply(resp, text, grade)},
                     {"role": "user", "content": feedback(asm_rec, grade, args.spec.is_design)}]
    return {"passed": False, "attempts": budget, "first_category": first,
            "near_miss": first_near, "server_errors": server_errors}


def first_message(args) -> str:
    """The task prompt, after the condition's Reference notes (none: the prompt as is).
    Retries add tool feedback only; the notes stay in the first message."""
    return facts.with_facts(args.spec.prompt, args.selected_facts)


def chat(args, messages: list[dict], seed: int, workdir: Path) -> dict:
    if args.provider == "anthropic":
        from tbd.eval.claude_client import claude_chat
        return claude_chat(args.model, messages, max_tokens=effective_max_tokens(args),
                           effort=args.effort,
                           timeout_s=args.timeout, save_to=workdir)
    if args.provider == "openai-compat":
        from tbd.eval.openai_compat_client import openai_chat
        return openai_chat(args.base_url, args.model, messages, temperature=args.temperature,
                           seed=seed, max_tokens=effective_max_tokens(args),
                           api_key_env=args.api_key_env, timeout_s=args.timeout,
                           idle_timeout_s=args.idle_timeout, save_to=workdir,
                           reasoning_effort=args.reasoning_effort)
    if args.provider == "runpod":
        from tbd.eval.runpod_client import runpod_chat
        return runpod_chat(args.endpoint, args.model, messages, temperature=args.temperature,
                           seed=seed, think=args.think, max_tokens=effective_max_tokens(args),
                           num_ctx=args.num_ctx, timeout_s=args.timeout,
                           idle_timeout_s=args.idle_timeout, save_to=workdir)
    return ollama_chat(args.model, messages, temperature=args.temperature, seed=seed,
                       think=args.think, max_tokens=effective_max_tokens(args),
                       num_ctx=args.num_ctx, num_thread=num_thread(args), timeout_s=args.timeout,
                       idle_timeout_s=args.idle_timeout, save_to=workdir)


def num_thread(args) -> int | None:
    """llama.cpp's CPU threads for an ollama request: --num-thread, else
    TBD_NUM_THREAD (the pod runner sets it from the pod's CPU quota), else None,
    which leaves it to Ollama."""
    if args.provider != "ollama":
        return None
    if args.num_thread:
        return args.num_thread
    try:
        n = int(os.environ.get("TBD_NUM_THREAD") or 0)
    except ValueError:
        return None
    return n if n > 0 else None


# Claude requests stream, so a large cap is safe and only what's used is billed;
# 4096 truncated Claude Haiku 5.5 mid-thinking. Local models keep 4096.
ANTHROPIC_MAX_TOKENS = 64000
# The same reasoning for openai-compat, which also streams and bills only what
# is generated, but lower: some models behind these APIs cap output near 32K
# (Kimi at 32,768), and a gateway may reject a request above a model's cap.
OPENAI_COMPAT_MAX_TOKENS = 32000


def model_host(args) -> str | None:
    """Where the model was served: the Ollama URL, runpod:<endpoint id>, or an
    OpenAI-compatible base URL (without credentials)."""
    if args.provider == "openai-compat":
        from tbd.eval.openai_compat_client import host
        return host(args.base_url)
    if args.provider == "runpod":
        return f"runpod:{args.endpoint}"
    if args.provider == "ollama":
        from urllib.parse import urlsplit
        u = urlsplit(OLLAMA)  # drop any credentials in the URL
        return f"{u.scheme}://{u.hostname}" + (f":{u.port}" if u.port else "")
    return None


def effective_max_tokens(args) -> int:
    if args.max_tokens:
        return args.max_tokens
    return {"anthropic": ANTHROPIC_MAX_TOKENS,
            "openai-compat": OPENAI_COMPAT_MAX_TOKENS}.get(args.provider, MAX_OUTPUT_TOKENS)


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--provider", choices=("ollama", "anthropic", "runpod", "openai-compat"),
                   default="ollama",
                   help="runpod: Ollama on a RunPod serverless endpoint (--endpoint); "
                        "openai-compat: POST {--base-url}/chat/completions")
    p.add_argument("--base-url", default=None,
                   help="openai-compat only: the API root, e.g. https://openrouter.ai/api/v1 "
                        "or http://127.0.0.1:8080/v1")
    p.add_argument("--api-key-env", default=None,
                   help="openai-compat only: the environment variable holding the API key "
                        "(unset: no key is sent). The key itself is never recorded.")
    p.add_argument("--runtime-record", default=None,
                   help="openai-compat only: a JSON file a self-hosted server writes at "
                        "start (runtime, quantization, weights_hash), recorded in config.json")
    p.add_argument("--reasoning-effort", default=None,
                   help="openai-compat only: how hard the model reasons (e.g. low, medium, "
                        "high), sent as OpenRouter's reasoning.effort or OpenAI's "
                        "reasoning_effort (unset: the server's default)")
    p.add_argument("--endpoint", default=None,
                   help="runpod only: the serverless endpoint id (default: TBD_RUNPOD_ENDPOINT "
                        "from the environment or .env.runpod)")
    p.add_argument("--model", required=True)
    p.add_argument("--effort", choices=("low", "medium", "high", "xhigh", "max"), default="high",
                   help="anthropic only: thinking depth (claude-opus-5-5 defaults to medium)")
    p.add_argument("--task", default="tier1")
    p.add_argument("--variant", default="canonical")
    p.add_argument("--samples", type=int, default=10)
    p.add_argument("--facts", choices=tuple(facts.CONDITIONS), default="none",
                   help="fact condition: which facts/ entries go in the first message")
    p.add_argument("--mode", choices=("one-shot", "tool-feedback"), default="one-shot")
    p.add_argument("--retries", type=int, default=3, help="tool-feedback retries after the first")
    p.add_argument("--budget-usd", type=float, default=None,
                   help="stop before any attempt once the whole experiment's recorded spending "
                        "reaches this many dollars (tbd.eval.spend); the job ends 'stopped'")
    p.add_argument("--temperature", type=float, default=0.7)
    p.add_argument("--max-tokens", type=int, default=None,
                   help=f"output cap, including thinking (default: {ANTHROPIC_MAX_TOKENS} for "
                        f"anthropic, {OPENAI_COMPAT_MAX_TOKENS} for openai-compat, "
                        f"{MAX_OUTPUT_TOKENS} for ollama and runpod)")
    p.add_argument("--num-ctx", type=int, default=None,
                   help="context window (default: max(16384, max-tokens + 4096))")
    p.add_argument("--num-thread", type=int, default=None,
                   help="ollama only: CPU threads for llama.cpp (default: TBD_NUM_THREAD, "
                        "else Ollama's choice, which counts the host's CPUs, not a "
                        "container's quota)")
    p.add_argument("--timeout", type=float, default=REQUEST_TIMEOUT_S,
                   help="wall-clock seconds per request; output so far is kept")
    p.add_argument("--idle-timeout", type=float, default=IDLE_TIMEOUT_S,
                   help="ollama only: longest silence from the server, including the wait "
                        "for the first token while the model loads (capped at --timeout)")
    p.add_argument("--seed", type=int, default=42)
    p.add_argument("--random-seeds", type=int, default=None,
                   help="random power-on states each check runs, instead of the check "
                        "file's random_seeds (fewer grade faster; regrade.py can redo "
                        "saved attempts with the full count)")
    p.add_argument("--fix-syntax", choices=("on", "off"), default="off",
                   help="rewrite a program DASM rejects toward DASM syntax and grade that "
                        "(tbd.eval.fixer); the model's program is kept as prog.orig.asm")
    p.add_argument("--think", choices=("on", "off", "default"), default="default",
                   help="Ollama think flag for reasoning models")
    p.add_argument("--experiment", default=None)
    p.add_argument("--out", type=Path, default=ROOT / "experiments")
    return p


def main(argv: list[str] | None = None) -> int:
    p = build_parser()
    args = p.parse_args(argv)
    args.think = {"on": True, "off": False, "default": None}[args.think]

    try:
        args.spec = tasks.load(args.task, args.variant)
    except FileNotFoundError as e:
        p.error(str(e))

    try:
        args.selected_facts = facts.select(facts.load(), args.facts)
    except facts.FactError as e:
        p.error(f"fact store: {e}")
    if args.facts != "none" and not args.selected_facts:
        p.error(f"--facts {args.facts}: the fact store has no facts for that condition")
    args.fact_ids = [f.fact_id for f in args.selected_facts]

    if not RACER_CHECK.exists() and not args.spec.is_design:
        p.error(f"racer-check not found at {RACER_CHECK}; see vendor/racer/NOTICE.md")

    if args.provider == "anthropic":
        # The SDK only notices missing credentials when it sends a request, so
        # make one free call (model lookup) before any run folder exists.
        try:
            import anthropic
        except ImportError:
            p.error("the anthropic SDK isn't installed: pip install -e '.[eval]'")
        try:
            from tbd.eval.claude_client import make_client
            make_client(anthropic).models.retrieve(args.model)
        except (anthropic.AnthropicError, TypeError) as e:
            p.error(f"Anthropic API not usable for {args.model}: {type(e).__name__}: {e}")

    if args.provider == "runpod":
        # Check the endpoint and key before any run folder exists.
        from tbd.eval.runpod_client import ENDPOINT_ENV, RunPodError, health, setting
        args.endpoint = args.endpoint or setting(ENDPOINT_ENV)
        if not args.endpoint:
            p.error(f"--provider runpod needs --endpoint, or {ENDPOINT_ENV} in the "
                    "environment or .env.runpod")
        try:
            health(args.endpoint)
        except RunPodError as e:
            p.error(f"RunPod endpoint {args.endpoint} not usable: {e}")

    runtime_record = None
    if args.provider == "openai-compat":
        # Check the key and the server before any run folder exists. GET /models
        # costs nothing on any of the servers this provider targets.
        from tbd.eval.openai_compat_client import (EndpointError, check_endpoint,
                                                   read_runtime_record)
        if not args.base_url:
            p.error("--provider openai-compat needs --base-url")
        try:
            listed = check_endpoint(args.base_url, args.api_key_env)
        except EndpointError as e:
            p.error(f"endpoint not usable for {args.model}: {e}")
        if listed and args.model not in listed:
            print(f"warning: {model_host(args)}/models doesn't list {args.model}", flush=True)
        try:
            runtime_record = read_runtime_record(args.runtime_record)
        except (OSError, ValueError) as e:
            p.error(f"--runtime-record: {e}")

    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    exp_id = args.experiment or f"case0-{stamp}"
    exp_dir = args.out / exp_id
    job_id = f"{args.model.replace(':', '_').replace('/', '_')}-{args.task}-{args.variant}-{args.facts}-{args.mode}"
    job_dir = exp_dir / "jobs" / job_id
    # A capped paid run guards each request by its most possible cost, which
    # needs the model's price (tbd.eval.spend); check before any folder exists.
    args.price = (spend.price_for(args.provider, args.model)
                  if spend.metered(args.provider, getattr(args, "base_url", None)) else None)
    if args.budget_usd is not None and args.price is None and spend.metered(
            args.provider, getattr(args, "base_url", None)):
        p.error(f"--budget-usd: no price for {args.model}; add one to its entry in "
                "curriculum/models.toml")
    if job_dir.exists():
        p.error(f"{job_dir} already exists; runs are never overwritten. Use a new --experiment.")
    job_dir.mkdir(parents=True)
    # Spending is counted over the whole experiment, so that jobs running side
    # by side share one cap.
    args.ledger = spend.Ledger(exp_dir)

    anthropic_run = args.provider == "anthropic"
    runpod_run = args.provider == "runpod"
    compat_run = args.provider == "openai-compat"
    record = runtime_record or {}
    config = {
        "provider": args.provider,
        "model": args.model,
        # The experiment's spending cap, if any (tbd.eval.spend).
        "budget_usd": args.budget_usd,
        # The RunPod worker doesn't expose Ollama's model list, so no digest
        # there. An OpenAI-compatible server reports none; a self-hosted one's
        # runtime record may carry its weights hash.
        "model_digest": (record.get("weights_hash") if compat_run
                         else None if anthropic_run or runpod_run else model_digest(args.model)),
        "runtime": ("anthropic-api" if anthropic_run
                    else record.get("runtime", "openai-compat") if compat_run else "ollama"),
        "model_host": model_host(args),
        # The machine that served the model: known only when Ollama serves it
        # (the pod runner sets it). For a model served elsewhere, this
        # machine's GPU would be the wrong one, so nothing is recorded.
        "compute": compute() if args.provider == "ollama" else None,
        "run_code": run_code(),
        "facts": args.facts, "fact_snapshot": facts.snapshot(args.selected_facts),
        "fact_ids": args.fact_ids, "task": args.task, "variant": args.variant,
        "mode": args.mode, "samples": args.samples,
        # Claude takes no temperature or seed; record that instead of a value we didn't send.
        "temperature": None if anthropic_run else args.temperature,
        "seed": None if anthropic_run else args.seed,
        "effort": args.effort if anthropic_run else None,
        "thinking": {"type": "adaptive", "display": "summarized"} if anthropic_run else args.think, "retries": args.retries if args.mode == "tool-feedback" else 0,
        "max_tokens": effective_max_tokens(args),
        "num_ctx": None if anthropic_run else (args.num_ctx or max(16384, effective_max_tokens(args) + 4096)),
        "num_thread": num_thread(args),
        "request_timeout_s": args.timeout,
        "idle_timeout_s": None if anthropic_run else args.idle_timeout, "prompt": args.spec.prompt,
        "grader": "grade_reply" if args.spec.is_design else "racer-check",
        "task_dir": str(args.spec.dir.relative_to(ROOT)),
        # None: each check file's own random_seeds.
        "random_seeds": args.random_seeds,
        "fix_syntax": args.fix_syntax == "on",
        "check_files": args.spec.check_files,
        "check_py": args.spec.module is not None,
        # Per job: the manifest only has the experiment's first job's toolchain.
        "toolchain": toolchain(),
    }
    if compat_run:
        # The variable's name, never its value.
        config["api_key_env"] = args.api_key_env
        config["reasoning_effort"] = args.reasoning_effort
        config["quantization"] = record.get("quantization")
        config["runtime_record"] = runtime_record
        # Not sent: the server sets its own context window, and this API has
        # no standard thinking switch.
        config["num_ctx"] = None
        config["thinking"] = None
    manifest = exp_dir / "manifest.json"
    if not manifest.exists():
        manifest.write_text(json.dumps({"experiment_id": exp_id, "created": stamp,
                                        "git_sha": git_sha(), "run_code": config["run_code"],
                                        "toolchain": config["toolchain"]},
                                       indent=2))
    (job_dir / "config.json").write_text(json.dumps(config, indent=2))
    if args.provider == "ollama":
        (job_dir / "model_template.txt").write_text(model_template(args.model))
    with console_log(job_dir):
        return run_cell(args, exp_id, job_id, job_dir)


def run_cell(args, exp_id: str, job_id: str, job_dir: Path) -> int:
    """Run the job's samples, keeping metrics.json current. Returns 1, with the
    job "failed", when the model server failed every attempt (no_reply)."""
    print(f"{exp_id}/{job_id}: {args.samples} samples -> {job_dir}", flush=True)
    t0 = time.monotonic()
    results: list[dict] = []
    status, error = "running", None
    write_metrics(job_dir, args, results, status, t0)
    try:
        with sigterm_as_interrupt(), open(job_dir / "attempts.jsonl", "a") as log:
            for s in range(args.samples):
                results.append(run_job(args, s, job_dir, log,
                                       lambda: write_metrics(job_dir, args, results, status, t0)))
                write_metrics(job_dir, args, results, status, t0)
        error = no_reply(results)
        status = "failed" if error else "completed"
    except spend.BudgetReached as e:
        # Not a failure: the run did what its cap asked. The attempts made stay.
        status, error = "stopped", str(e)
        print(f"{exp_id}/{job_id}: stopped, {e}", flush=True)
    except KeyboardInterrupt:   # Ctrl-C, or SIGTERM via sigterm_as_interrupt
        status = "interrupted"
        raise
    except BaseException as e:
        status = "failed"
        error = f"{type(e).__name__}: {e}"
        raise
    finally:
        spend.abandon(job_dir)   # a request cut short is counted at its most possible cost
        metrics = write_metrics(job_dir, args, results, status, t0, error)
        print(json.dumps(metrics, indent=2))
    return {"failed": 1, "stopped": STOPPED_EXIT}.get(status, 0)


# case0's exit status for a job its budget stopped: distinct from a failure (1),
# for a caller that doesn't read metrics.json. tbd.eval.experiment reads the
# status in metrics.json instead.
STOPPED_EXIT = 3


def no_reply(results: list[dict]) -> str | None:
    """Why the job measured nothing, when every attempt was a server error (the
    model never loaded, say); else None. One good attempt is enough for None:
    the report flags the server errors in a job that has some."""
    attempts = sum(r["attempts"] for r in results)
    if attempts and sum(r.get("server_errors", 0) for r in results) == attempts:
        return (f"every attempt ({attempts}) was a server error: the model server failed "
                "instead of replying; see each attempt's error.txt")
    return None


class Terminated(KeyboardInterrupt):
    """SIGTERM (e.g. a shell timeout): ends the job like Ctrl-C, as "interrupted"."""


@contextmanager
def sigterm_as_interrupt():
    """Raise Terminated on SIGTERM while the block runs; restore the old handler after.

    SIGKILL can't be caught; readers spot that job by its stale heartbeat
    (tbd.eval.report.stale_reason)."""
    def handler(signum, frame):
        raise Terminated(f"signal {signum}")
    try:
        previous = signal.signal(signal.SIGTERM, handler)
    except ValueError:   # not the main thread: leave signals alone
        yield
        return
    try:
        yield
    finally:
        signal.signal(signal.SIGTERM, previous)


def cost_metrics(job_dir: Path, passed: int) -> dict:
    """What the job's logged attempts cost, from attempts.jsonl so that a sample
    cut short by the budget is counted too. cost_usd is None when no attempt
    recorded a cost (an unmetered provider); cost_unknown_attempts counts
    metered attempts without one."""
    s = spend.Spent()
    try:
        lines = (job_dir / "attempts.jsonl").read_text().splitlines()
    except OSError:
        lines = []
    priced = 0
    for line in lines:
        try:
            rec = json.loads(line) if line.strip() else None
        except json.JSONDecodeError:   # never let a bad line stop metrics.json
            continue
        if rec is not None:
            s.add(rec)
            for key in ("cost_usd", "cost_ceiling_usd"):
                v = rec.get(key)
                if isinstance(v, (int, float)) and not isinstance(v, bool):
                    priced += 1
                    break
    cost = round(s.usd, 6) if priced else None
    return {"cost_usd": cost, "cost_unknown_attempts": s.unknown,
            "cost_per_pass_usd": round(cost / passed, 6) if cost is not None and passed else None}


def write_metrics(job_dir: Path, args, results: list[dict], status: str, t0: float,
                  error: str | None = None) -> dict:
    done = len(results)
    passed = sum(r["passed"] for r in results)
    firsts: dict[str, int] = {}
    for r in results:
        firsts[r["first_category"]] = firsts.get(r["first_category"], 0) + 1
    metrics = {
        "status": status, "error": error, "samples_planned": args.samples, "samples_done": done,
        "passed": passed, "pass_rate": passed / done if done else None,
        "pass_at_1_first_attempt": (sum(r["first_category"] == "pass" for r in results) / done
                                    if done else None),
        "first_attempt_categories": firsts,
        "near_misses": sum(bool(r.get("near_miss")) for r in results),
        "attempts_total": sum(r["attempts"] for r in results),
        "server_errors": sum(r.get("server_errors", 0) for r in results),
        "wall_s": round(time.monotonic() - t0, 1),
        **cost_metrics(job_dir, passed),
        # Heartbeat: a "running" job whose updated_at stops moving, or whose pid is
        # gone, was killed without the chance to say so (tbd.eval.report.stale_reason).
        "pid": os.getpid(), "host": socket.gethostname(),
        "updated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }
    # Write then rename, so a reader (the grid report) never sees a half-written file.
    tmp = job_dir / "metrics.json.tmp"
    tmp.write_text(json.dumps(metrics, indent=2))
    os.replace(tmp, job_dir / "metrics.json")
    return metrics


if __name__ == "__main__":
    raise SystemExit(main())
