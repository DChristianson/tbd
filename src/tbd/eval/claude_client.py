"""Claude through the Anthropic Messages API, for tbd.eval (beads tbd-1nx.6).

Same contract as models.ollama_chat: streamed, every event appended to
stream.jsonl as it arrives, response.md / thinking.md growing with it, a
wall-clock deadline that keeps the partial output, and a returned dict using
the same keys the attempt record reads (prompt_eval_count, eval_count,
done_reason, message.content / message.thinking).

What differs from a local model, and is recorded rather than hidden:
- No temperature or seed: current Claude models reject sampling parameters,
  so samples are independent draws and can't be regenerated from a seed.
- Thinking is always on for claude-opus-5-5 (adaptive); depth is set with
  `effort`. We ask for the summarized display so the thinking is saved.
- Server-side refusal fallback is on ("default" routing). If a fallback ever
  serves an answer, `served_model` and `fallback_ran` say so, because the
  grid row is the requested model.

Credentials: TBD_ANTHROPIC_API_KEY if set, else the SDK's usual sources
(ANTHROPIC_API_KEY, ANTHROPIC_AUTH_TOKEN, an `ant auth login` profile). The
separate name exists because Claude Code in the dev container also reads
ANTHROPIC_API_KEY, and setting that would move Claude Code onto the key too.
Nothing is stored here or written to the run folder.
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path

from tbd.eval.models import RequestTimeout, b64, image_media_type, last_user_index

DEFAULT_MODEL = "claude-opus-5-5"
FALLBACK_BETA = "server-side-fallback-2026-07-01"
KEY_ENV = "TBD_ANTHROPIC_API_KEY"


def make_client(anthropic, **kw):
    key = os.environ.get(KEY_ENV)
    return anthropic.Anthropic(api_key=key, **kw) if key else anthropic.Anthropic(**kw)

# $ per million tokens (input, output), Anthropic first-party API, from the
# claude-api skill's model table cached 2026-11-03; the 5.6 models from
# OpenRouter's listing on 2026-12-22, which gives the same prices as for 5.5.
# Thinking is billed as output and is included in usage.output_tokens.
PRICES = {
    "claude-fable-5-2": (8.00, 40.00),
    "claude-opus-5-6": (4.00, 20.00),
    "claude-opus-5-5": (4.00, 20.00),
    "claude-sonnet-5-6": (2.00, 10.00),
    "claude-sonnet-5-5": (2.00, 10.00),
    "claude-haiku-5-5": (0.10, 0.50),
}


def cost_usd(model: str, input_tokens: int, output_tokens: int) -> float | None:
    price = PRICES.get(model)
    if price is None:
        return None
    return round(input_tokens / 1e6 * price[0] + output_tokens / 1e6 * price[1], 6)


def with_claude_images(messages: list[dict], images: list[bytes] | None) -> list[dict]:
    """The messages with `images` as base64 image content blocks, placed before
    the text of the last user message. A copy; the input is unchanged."""
    if not images:
        return messages
    out = [dict(m) for m in messages]
    i = last_user_index(out)
    content = out[i].get("content")
    text = ([{"type": "text", "text": content}] if isinstance(content, str)
            else list(content or []))
    blocks = [{"type": "image", "source": {"type": "base64", "media_type": image_media_type(img),
                                           "data": b64(img)}} for img in images]
    out[i]["content"] = blocks + text
    return out


def claude_body(model: str, messages: list[dict], *, max_tokens: int, effort: str,
                images: list[bytes] | None = None) -> dict:
    """The request claude_chat streams (also what a dry run prints)."""
    return {
        "model": model,
        "max_tokens": max_tokens,
        "messages": with_claude_images(messages, images),
        "thinking": {"type": "adaptive", "display": "summarized"},
        "output_config": {"effort": effort},
        "fallbacks": "default",
        "betas": [FALLBACK_BETA],
    }


def claude_chat(model: str, messages: list[dict], *, max_tokens: int, effort: str,
                timeout_s: float, save_to: Path | None,
                images: list[bytes] | None = None) -> dict:
    """One streamed request. Past the deadline it raises RequestTimeout,
    carrying the partial output. `images` (PNG or JPEG bytes) go with the last
    user message as image content blocks."""
    import anthropic  # optional dependency: pip install -e '.[eval]'
    import httpx2 as httpx  # the HTTP library under the anthropic SDK

    body = claude_body(model, messages, max_tokens=max_tokens, effort=effort, images=images)
    if save_to:
        save_to.mkdir(parents=True, exist_ok=True)
        (save_to / "request.json").write_text(json.dumps(body, indent=2))

    content, thinking, events = [], [], 0
    deadline = time.monotonic() + timeout_s

    def partial() -> dict:
        return {"message": {"role": "assistant", "content": "".join(content),
                            "thinking": "".join(thinking)},
                "chunks": events, "done": False}

    def flush():
        if save_to:
            (save_to / "response.md").write_text("".join(content))
            if thinking:
                (save_to / "thinking.md").write_text("".join(thinking))

    client = make_client(anthropic, max_retries=2)
    stream_log = open(save_to / "stream.jsonl", "a") if save_to else None
    try:
        with client.with_options(timeout=timeout_s).beta.messages.stream(**body) as stream:
            for event in stream:
                if stream_log:
                    stream_log.write(json.dumps(event.model_dump(mode="json")) + "\n")
                    stream_log.flush()
                events += 1
                if event.type == "content_block_delta":
                    if event.delta.type == "text_delta":
                        content.append(event.delta.text)
                    elif event.delta.type == "thinking_delta":
                        thinking.append(event.delta.thinking)
                if events % 20 == 0:
                    flush()
                if time.monotonic() > deadline:
                    flush()
                    raise RequestTimeout(f"deadline of {timeout_s:g}s passed after {events} events",
                                        partial())
            final = stream.get_final_message()
    except (anthropic.APITimeoutError, anthropic.APIConnectionError,
            httpx.NetworkError, httpx.RemoteProtocolError, httpx.TimeoutException) as e:
        # A connection that drops partway through a streamed reply surfaces from the
        # HTTP library itself (e.g. httpx2.RemoteProtocolError), not as an Anthropic
        # error: it is a failed request all the same. Only transient transport errors
        # are caught; a configuration error (an unsupported protocol, a proxy error)
        # still stops the run.
        flush()
        raise RequestTimeout(f"{type(e).__name__}: {e} after {events} events", partial()) from e
    finally:
        if stream_log:
            stream_log.close()
    flush()

    usage = final.usage
    fallback_ran = any(getattr(it, "type", None) == "fallback_message"
                       for it in (getattr(usage, "iterations", None) or []))
    resp = {
        "message": partial()["message"],
        "done": True,
        "done_reason": final.stop_reason,
        "prompt_eval_count": usage.input_tokens,
        "eval_count": usage.output_tokens,
        "requested_model": model,
        "served_model": final.model,
        "fallback_ran": fallback_ran,
        "cost_usd": cost_usd(final.model, usage.input_tokens, usage.output_tokens),
        "chunks": events,
        # Passed back unchanged on a retry (tool-feedback mode): thinking
        # blocks must not be edited out of the history.
        "assistant_content": [b.model_dump(mode="json") for b in final.content],
        "final_message": final.model_dump(mode="json"),
    }
    if save_to:
        (save_to / "response.json").write_text(json.dumps(resp, indent=2))
    return resp
