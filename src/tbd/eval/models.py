"""Local models through Ollama: a streamed chat request that keeps partial
output on disk, plus the model's identity (digest, chat template).

claude_client.claude_chat has the same contract for the Anthropic API.
"""

from __future__ import annotations

import base64
import copy
import json
import os
import time
import urllib.error
import urllib.request
from pathlib import Path

OLLAMA = os.environ.get("OLLAMA_HOST", "http://127.0.0.1:11434")
# Sent with every Ollama request. RunPod's HTTP proxy answers 403 to urllib's
# default "Python-urllib/3.x", so a remote OLLAMA_HOST behind it needs a name.
USER_AGENT = "tbd"


def ollama_request(path: str, body: dict | None = None) -> urllib.request.Request:
    """A request to OLLAMA + path: a POST of `body` as JSON, or a GET without one."""
    headers = {"User-Agent": USER_AGENT}
    if body is None:
        return urllib.request.Request(f"{OLLAMA}{path}", headers=headers)
    headers["Content-Type"] = "application/json"
    return urllib.request.Request(f"{OLLAMA}{path}", data=json.dumps(body).encode(), headers=headers)
MAX_OUTPUT_TOKENS = 4096   # includes a reasoning model's thinking
REQUEST_TIMEOUT_S = 600
# Longest silence allowed from Ollama. The first byte only arrives once the
# model is loaded, and Ollama may first have to finish with and unload another
# model, so this must cover a cold load and a wait in Ollama's queue.
IDLE_TIMEOUT_S = 300


class RequestFailed(Exception):
    """The request ended without a complete reply. Carries what arrived; each
    subclass names the grade category the attempt gets (case0.run_job)."""
    category: str

    def __init__(self, message: str, partial: dict):
        super().__init__(message)
        self.partial = partial


class RequestTimeout(RequestFailed):
    """The server went silent, or the request ran past its wall-clock deadline,
    or the connection broke."""
    category = "timeout"


class ServerError(RequestFailed):
    """The model server answered with an error instead of a reply: an HTTP error
    status (Ollama sends 500 when the model fails to load), an error line in the
    stream, or a stream that ended without its final chunk. Unlike a timeout,
    this says nothing about the model."""
    category = "server_error"


def image_media_type(data: bytes) -> str:
    """The media type of an image passed to a model client, from its first
    bytes. Only the formats every provider here accepts."""
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    raise ValueError("an image for a model must be a PNG or JPEG")


def b64(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def last_user_index(messages: list[dict]) -> int:
    """Where images go: the last user message."""
    for i in range(len(messages) - 1, -1, -1):
        if messages[i].get("role") == "user":
            return i
    raise ValueError("images need a user message to go with")


def with_ollama_images(messages: list[dict], images: list[bytes] | None) -> list[dict]:
    """The messages with `images` attached in Ollama's form: base64 strings in
    the last user message's "images" field. A copy; the input is unchanged."""
    if not images:
        return messages
    for img in images:
        image_media_type(img)
    out = copy.deepcopy(messages)
    out[last_user_index(out)]["images"] = [b64(img) for img in images]
    return out


def ollama_body(model: str, messages: list[dict], *, temperature: float, seed: int,
                think: bool | None, max_tokens: int = MAX_OUTPUT_TOKENS,
                num_ctx: int | None = None, num_thread: int | None = None,
                images: list[bytes] | None = None) -> dict:
    """The /api/chat request body ollama_chat sends (also what a dry run prints)."""
    # The context window must hold the conversation plus the whole output.
    num_ctx = num_ctx or max(16384, max_tokens + 4096)
    body = {"model": model, "messages": with_ollama_images(messages, images), "stream": True,
            "options": {"temperature": temperature, "seed": seed, "num_ctx": num_ctx,
                        "num_predict": max_tokens}}
    if num_thread:
        body["options"]["num_thread"] = num_thread
    if think is not None:
        body["think"] = think
    return body


def ollama_chat(model: str, messages: list[dict], *, temperature: float, seed: int,
                think: bool | None, max_tokens: int = MAX_OUTPUT_TOKENS,
                num_ctx: int | None = None, num_thread: int | None = None,
                timeout_s: float = REQUEST_TIMEOUT_S,
                idle_timeout_s: float = IDLE_TIMEOUT_S, save_to: Path | None = None,
                images: list[bytes] | None = None) -> dict:
    """Streamed chat request. Every chunk is appended to stream.jsonl as it
    arrives, and response.md / thinking.md grow with it, so a timeout or an
    interruption keeps everything generated so far. `timeout_s` is a total
    wall-clock deadline for the whole request. `idle_timeout_s` bounds a silent
    server: the wait for any one read, including the wait for the first token
    while the model loads. `num_thread` (None: Ollama's choice) is the CPU
    threads llama.cpp uses for the request. `images` (PNG or JPEG bytes) go
    with the last user message, for a vision model."""
    body = ollama_body(model, messages, temperature=temperature, seed=seed, think=think,
                       max_tokens=max_tokens, num_ctx=num_ctx, num_thread=num_thread,
                       images=images)
    if save_to:
        save_to.mkdir(parents=True, exist_ok=True)
        (save_to / "request.json").write_text(json.dumps(body, indent=2))
    content, thinking, chunks, final = [], [], 0, None
    # Monotonic, not wall-clock: the dev container's wall clock can be stepped
    # forward by many minutes (e.g. after the Mac sleeps), which would end a
    # request that has only run for seconds.
    deadline = time.monotonic() + timeout_s

    def partial() -> dict:
        return {"message": {"role": "assistant", "content": "".join(content),
                            "thinking": "".join(thinking)},
                "chunks": chunks, "done": False}

    def flush():
        if save_to:
            (save_to / "response.md").write_text("".join(content))
            if thinking:
                (save_to / "thinking.md").write_text("".join(thinking))

    req = ollama_request("/api/chat", body)
    stream_log = open(save_to / "stream.jsonl", "a") if save_to else None
    try:
        # The socket timeout bounds a silent server; the loop enforces the deadline.
        socket_timeout = max(1.0, min(timeout_s, idle_timeout_s))
        with urllib.request.urlopen(req, timeout=socket_timeout) as r:
            for line in r:
                if stream_log:
                    stream_log.write(line.decode())
                    stream_log.flush()
                chunk = json.loads(line)
                if chunk.get("error"):
                    raise ServerError(f"Ollama: {chunk['error']} after {chunks} chunks",
                                      partial())
                chunks += 1
                msg = chunk.get("message", {})
                content.append(msg.get("content", ""))
                thinking.append(msg.get("thinking", "") or "")
                if chunks % 20 == 0:
                    flush()
                if chunk.get("done"):
                    final = chunk
                    break
                if time.monotonic() > deadline:
                    raise RequestTimeout(f"deadline of {timeout_s:g}s passed after {chunks} chunks",
                                         partial())
    except urllib.error.HTTPError as e:  # before OSError, which it subclasses
        flush()
        raise ServerError(f"HTTP {e.code} from Ollama: {error_body(e)} after {chunks} chunks",
                          partial()) from e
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
    if final is None:
        raise ServerError(f"Ollama's stream ended without a final chunk after {chunks} chunks",
                          partial())
    resp = {**final, "message": partial()["message"], "chunks": chunks}
    if save_to:
        (save_to / "response.json").write_text(json.dumps(resp, indent=2))
    return resp


def error_body(e: urllib.error.HTTPError) -> str:
    """The message in an HTTP error reply: Ollama's {"error": ...}, else the raw text."""
    try:
        text = e.read().decode(errors="replace")
    except OSError:
        return e.reason or ""
    try:
        return str(json.loads(text).get("error") or text)[:500]
    except (ValueError, AttributeError):
        return text[:500]


def model_template(model: str) -> str:
    """The chat template Ollama wraps the messages in (and any default system prompt)."""
    req = ollama_request("/api/show", {"model": model})
    with urllib.request.urlopen(req, timeout=30) as r:
        info = json.load(r)
    return f"# TEMPLATE\n{info.get('template', '')}\n\n# SYSTEM (model default)\n{info.get('system', '')}\n"


def model_digest(model: str) -> str | None:
    with urllib.request.urlopen(ollama_request("/api/tags"), timeout=30) as r:
        for m in json.load(r)["models"]:
            if m["name"] == model or m["name"] == f"{model}:latest":
                return m["digest"]
    return None


def ollama_embed(model: str, texts: list[str], timeout_s: float = REQUEST_TIMEOUT_S) -> list[list[float]]:
    """One embedding per text, from Ollama's /api/embed. Raises ServerError on
    an HTTP error or a reply without one embedding per text, RequestTimeout
    when the server can't be reached in time."""
    body = embed_body(model, texts)
    req = ollama_request("/api/embed", body)
    try:
        with urllib.request.urlopen(req, timeout=timeout_s) as r:
            reply = json.load(r)
    except urllib.error.HTTPError as e:
        raise ServerError(f"HTTP {e.code} from Ollama /api/embed: {error_body(e)}", {}) from e
    except (TimeoutError, OSError) as e:
        raise RequestTimeout(f"Ollama /api/embed: {type(e).__name__}: {e}", {}) from e
    vectors = reply.get("embeddings") if isinstance(reply, dict) else None
    if not isinstance(vectors, list) or len(vectors) != len(texts):
        raise ServerError(f"Ollama /api/embed returned {str(reply)[:200]}", {})
    return vectors


def embed_body(model: str, texts: list[str]) -> dict:
    """The /api/embed request body ollama_embed sends."""
    return {"model": model, "input": list(texts)}
