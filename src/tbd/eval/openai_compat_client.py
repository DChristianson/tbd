"""Any OpenAI-compatible chat endpoint (POST {base_url}/chat/completions):
hosted APIs, gateways such as OpenRouter, llama.cpp server and vLLM (beads
tbd-f78.20).

Same contract as models.ollama_chat: streamed, every server-sent event appended
to stream.jsonl as it arrives, response.md / thinking.md growing with it, a
wall-clock deadline that keeps the partial output, and a returned dict using
the keys the attempt record reads (prompt_eval_count, eval_count, done_reason,
message.content / message.thinking).

What this API leaves to us, and how it is handled:
- Reasoning output has no standard field. vLLM and llama.cpp send it as
  `reasoning_content` in the delta, OpenRouter as `reasoning`; either goes to
  thinking.md.
- Usage arrives in a last chunk when the request asks for it
  (stream_options.include_usage). OpenRouter adds `usage.cost` (dollars) when
  the request carries `usage: {include: true}`. That field is sent only to
  openrouter.ai, because OpenAI's own API rejects parameters it doesn't know.
- A gateway may serve a name from a different model or provider than the one
  asked for, so the reply's own `model` (and OpenRouter's `provider`) is kept
  as served_model / served_provider beside the requested name.
- The API key is read from the environment variable the model entry names
  (api_key_env) and goes only into the Authorization header. request.json is
  the request body, so the key is never written to the run folder.
"""

from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import urlsplit

from tbd.eval.models import (IDLE_TIMEOUT_S, MAX_OUTPUT_TOKENS, REQUEST_TIMEOUT_S,
                             RequestFailed, RequestTimeout, ServerError, b64, image_media_type,
                             last_user_index)

# 429 and 5xx before the stream starts are retried this many times (after a
# pause) within the deadline; after that they end the attempt as a ServerError.
HTTP_RETRIES = 2
RETRY_PAUSE_S = 5.0
RETRYABLE = {429, 500, 502, 503, 504}


class EndpointError(Exception):
    """The endpoint can't be used at all (no key in the environment, an
    unreachable or refusing server). Checked before a run folder exists; a
    failed request during the run is a models.ServerError instead."""


def api_key(api_key_env: str | None) -> str | None:
    """The key from the named environment variable. None when no variable is
    named (a self-hosted server without a key); an error when it is named but unset."""
    if not api_key_env:
        return None
    key = os.environ.get(api_key_env)
    if not key:
        raise EndpointError(f"{api_key_env} is not set in the environment")
    return key


def headers(api_key_env: str | None) -> dict:
    h = {"Content-Type": "application/json", "Accept": "text/event-stream"}
    key = api_key(api_key_env)
    if key:
        h["Authorization"] = f"Bearer {key}"
    return h


def host(base_url: str) -> str:
    """base_url without any credentials or query, for the job's record."""
    u = urlsplit(base_url)
    port = f":{u.port}" if u.port else ""
    return f"{u.scheme}://{u.hostname}{port}{u.path.rstrip('/')}"


def is_openrouter(base_url: str) -> bool:
    hostname = urlsplit(base_url).hostname or ""
    return hostname == "openrouter.ai" or hostname.endswith(".openrouter.ai")


def check_endpoint(base_url: str, api_key_env: str | None, timeout_s: float = 30) -> list[str]:
    """GET {base_url}/models: free on every server this targets. Returns the
    model ids it lists; raises EndpointError if the key is missing or the
    server can't be reached or refuses."""
    req = urllib.request.Request(f"{base_url.rstrip('/')}/models", headers=headers(api_key_env))
    try:
        with urllib.request.urlopen(req, timeout=timeout_s) as r:
            listing = json.load(r)
    except urllib.error.HTTPError as e:
        raise EndpointError(f"HTTP {e.code} from {host(base_url)}/models: {error_body(e)}") from None
    except (OSError, ValueError) as e:
        raise EndpointError(f"{host(base_url)}/models: {type(e).__name__}: {e}") from None
    data = listing.get("data") if isinstance(listing, dict) else None
    return [m.get("id") for m in data or [] if isinstance(m, dict)]


def read_runtime_record(path: str | Path | None) -> dict | None:
    """The record a self-hosted server writes when it starts (runtime,
    quantization, weights hash: docs/design/execution.md, "Model identity
    across runtimes"). A JSON object; None when no path is given."""
    if not path:
        return None
    record = json.loads(Path(path).read_text())
    if not isinstance(record, dict):
        raise ValueError(f"{path}: the runtime record must be a JSON object")
    return record


def with_openai_images(messages: list[dict], images: list[bytes] | None) -> list[dict]:
    """The messages with `images` as image_url parts holding data URIs, after
    the text of the last user message. A copy; the input is unchanged. Whether
    the model accepts images is up to the server."""
    if not images:
        return messages
    out = [dict(m) for m in messages]
    i = last_user_index(out)
    content = out[i].get("content")
    parts = ([{"type": "text", "text": content}] if isinstance(content, str)
             else list(content or []))
    parts += [{"type": "image_url",
               "image_url": {"url": f"data:{image_media_type(img)};base64,{b64(img)}"}}
              for img in images]
    out[i]["content"] = parts
    return out


def openai_body(base_url: str, model: str, messages: list[dict], *, temperature: float,
                seed: int, max_tokens: int = MAX_OUTPUT_TOKENS,
                images: list[bytes] | None = None, reasoning_effort: str | None = None) -> dict:
    """The request body openai_chat posts (also what a dry run prints).

    `reasoning_effort` (e.g. "low", "medium", "high") is sent only when given:
    as OpenRouter's `reasoning: {"effort": ...}`, which it translates for each
    maker, and as OpenAI's `reasoning_effort` on any other server. Without
    it the server's default applies. On OpenRouter that default can be heavy:
    Claude Haiku 5.5 spent a whole 32,000-token cap on reasoning (2026-12-06)."""
    body = {"model": model, "messages": with_openai_images(messages, images), "stream": True,
            "stream_options": {"include_usage": True},
            "temperature": temperature, "seed": seed, "max_tokens": max_tokens}
    if is_openrouter(base_url):
        body["usage"] = {"include": True}
    if reasoning_effort:
        if is_openrouter(base_url):
            body["reasoning"] = {"effort": reasoning_effort}
        else:
            body["reasoning_effort"] = reasoning_effort
    return body


def openai_chat(base_url: str, model: str, messages: list[dict], *, temperature: float,
                seed: int, max_tokens: int = MAX_OUTPUT_TOKENS, api_key_env: str | None = None,
                timeout_s: float = REQUEST_TIMEOUT_S, idle_timeout_s: float = IDLE_TIMEOUT_S,
                save_to: Path | None = None, images: list[bytes] | None = None,
                reasoning_effort: str | None = None) -> dict:
    """One streamed chat completion. `timeout_s` is a total wall-clock deadline
    for the request; `idle_timeout_s` bounds a silent server (any one read).
    Past either it raises RequestTimeout carrying the partial output. `images`
    (PNG or JPEG bytes) go with the last user message as data-URI image_url parts."""
    body = openai_body(base_url, model, messages, temperature=temperature, seed=seed,
                       max_tokens=max_tokens, images=images, reasoning_effort=reasoning_effort)
    if save_to:
        save_to.mkdir(parents=True, exist_ok=True)
        (save_to / "request.json").write_text(json.dumps(body, indent=2))

    content, thinking, chunks = [], [], 0
    finish_reason, usage, served_model, served_provider, fingerprint = None, None, None, None, None
    deadline = time.monotonic() + timeout_s

    def partial() -> dict:
        return {"message": {"role": "assistant", "content": "".join(content),
                            "thinking": "".join(thinking)},
                "chunks": chunks, "done": False, "served_model": served_model}

    def flush():
        if save_to:
            (save_to / "response.md").write_text("".join(content))
            if thinking:
                (save_to / "thinking.md").write_text("".join(thinking))

    url = f"{base_url.rstrip('/')}/chat/completions"
    req = urllib.request.Request(url, data=json.dumps(body).encode(), headers=headers(api_key_env))
    socket_timeout = max(1.0, min(timeout_s, idle_timeout_s))
    stream_log = open(save_to / "stream.jsonl", "a") if save_to else None
    try:
        r = open_stream(req, socket_timeout, deadline)
        with r:
            for raw in r:
                line = raw.decode(errors="replace").strip()
                # SSE: "data: {...}" lines; blank lines and ": comments" (OpenRouter's
                # keep-alives) carry nothing.
                if not line.startswith("data:"):
                    continue
                data = line[len("data:"):].strip()
                if data == "[DONE]":
                    break
                if stream_log:
                    stream_log.write(data + "\n")
                    stream_log.flush()
                try:
                    chunk = json.loads(data)
                except ValueError:
                    raise ServerError(f"unreadable event after {chunks} chunks: {data[:200]}",
                                      partial()) from None
                if chunk.get("error"):
                    err = chunk["error"]
                    msg = err.get("message", err) if isinstance(err, dict) else err
                    raise ServerError(f"{host(base_url)}: {msg} after {chunks} chunks", partial())
                chunks += 1
                served_model = chunk.get("model") or served_model
                served_provider = chunk.get("provider") or served_provider
                fingerprint = chunk.get("system_fingerprint") or fingerprint
                if chunk.get("usage"):
                    usage = chunk["usage"]
                for choice in chunk.get("choices") or []:
                    delta = choice.get("delta") or {}
                    content.append(delta.get("content") or "")
                    thinking.append(delta.get("reasoning_content") or delta.get("reasoning") or "")
                    finish_reason = choice.get("finish_reason") or finish_reason
                if chunks % 20 == 0:
                    flush()
                if time.monotonic() > deadline:
                    raise RequestTimeout(f"deadline of {timeout_s:g}s passed after {chunks} chunks",
                                         partial())
    except urllib.error.HTTPError as e:  # before OSError, which it subclasses
        flush()
        raise ServerError(f"HTTP {e.code} from {host(base_url)}: {error_body(e)} "
                          f"after {chunks} chunks", partial()) from e
    except (TimeoutError, OSError) as e:  # socket timeout, connection errors
        flush()
        raise RequestTimeout(f"{type(e).__name__}: {e} after {chunks} chunks", partial()) from e
    except RequestFailed:
        flush()
        raise
    finally:
        if stream_log:
            stream_log.close()
    flush()
    if finish_reason is None:
        raise ServerError(f"the stream from {host(base_url)} ended without a finish_reason "
                          f"after {chunks} chunks", partial())
    usage = usage or {}
    cost = usage.get("cost")
    resp = {
        "message": partial()["message"],
        "done": True,
        "done_reason": finish_reason,
        "prompt_eval_count": usage.get("prompt_tokens"),
        "eval_count": usage.get("completion_tokens"),
        "usage": usage or None,
        "cost_usd": float(cost) if isinstance(cost, (int, float)) else None,
        "requested_model": model,
        "served_model": served_model,
        "served_provider": served_provider,
        "system_fingerprint": fingerprint,
        "model_host": host(base_url),
        "chunks": chunks,
    }
    if save_to:
        (save_to / "response.json").write_text(json.dumps(resp, indent=2))
    return resp


def open_stream(req: urllib.request.Request, socket_timeout: float, deadline: float):
    """urlopen, retrying 429 and 5xx (honoring a short Retry-After) while the
    deadline allows. Any other HTTP error, or the last retryable one, is raised."""
    for attempt in range(HTTP_RETRIES + 1):
        try:
            return urllib.request.urlopen(req, timeout=socket_timeout)
        except urllib.error.HTTPError as e:
            if e.code not in RETRYABLE or attempt == HTTP_RETRIES:
                raise
            pause = retry_after(e)
            if pause is None:
                pause = RETRY_PAUSE_S * (attempt + 1)
            if time.monotonic() + pause > deadline:
                raise
            e.close()
            time.sleep(pause)
    raise AssertionError("unreachable")


def retry_after(e: urllib.error.HTTPError) -> float | None:
    try:
        return min(60.0, max(0.0, float(e.headers.get("Retry-After", ""))))
    except (TypeError, ValueError, AttributeError):
        return None


def error_body(e: urllib.error.HTTPError) -> str:
    """The message in an HTTP error reply: {"error": {"message": ...}}, else the raw text."""
    try:
        text = e.read().decode(errors="replace")
    except OSError:
        return e.reason or ""
    try:
        err = json.loads(text).get("error") or text
        return str(err.get("message", err) if isinstance(err, dict) else err)[:500]
    except (ValueError, AttributeError):
        return text[:500]
