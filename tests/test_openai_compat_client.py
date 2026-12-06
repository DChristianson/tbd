"""The OpenAI-compatible client against a local server that streams server-sent
events the way llama.cpp server, vLLM and OpenRouter do (no network, no cost)."""

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from tbd.eval import case0, experiment
from tbd.eval import openai_compat_client as oc
from tbd.eval.models import RequestTimeout, ServerError

KEY = "sk-test-secret-0123456789"


def delta(content=None, reasoning_content=None, reasoning=None, finish=None, model="served/m"):
    d = {k: v for k, v in (("content", content), ("reasoning_content", reasoning_content),
                           ("reasoning", reasoning)) if v is not None}
    return {"id": "c1", "object": "chat.completion.chunk", "model": model,
            "choices": [{"index": 0, "delta": d, "finish_reason": finish}]}


USAGE = {"id": "c1", "model": "served/m", "provider": "SomeHost", "choices": [],
         "usage": {"prompt_tokens": 12, "completion_tokens": 5, "total_tokens": 17,
                   "cost": 0.00042}}
NORMAL = [delta(reasoning_content="let me "), delta(reasoning_content="think"),
          delta(content="hel"), delta(content="lo"), delta(finish="stop"), USAGE]


@pytest.fixture
def server():
    """A /v1 server. `state` sets what it does: `events` (dicts, or "raw:" text
    lines) streamed with `gap` seconds between them after `delay`, `statuses`
    (HTTP codes answered first, one per request), and `seen` (requests received)."""
    state = {"events": NORMAL, "gap": 0.0, "delay": 0.0, "statuses": [], "seen": [],
             "done": True, "models": ["m"]}

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            state["seen"].append({"path": self.path, "headers": dict(self.headers)})
            body = json.dumps({"data": [{"id": m} for m in state["models"]]}).encode()
            self.send_response(200)
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            state["seen"].append({"path": self.path, "headers": dict(self.headers),
                                  "body": body})
            if state["statuses"]:
                code = state["statuses"].pop(0)
                self.send_response(code)
                self.send_header("Retry-After", "0")
                self.end_headers()
                self.wfile.write(json.dumps({"error": {"message": f"busy {code}"}}).encode())
                return
            time.sleep(state["delay"])
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            self.wfile.write(b": PROCESSING\n\n")
            for ev in state["events"]:
                line = ev[4:] if isinstance(ev, str) else "data: " + json.dumps(ev)
                self.wfile.write(line.encode() + b"\n\n")
                self.wfile.flush()
                time.sleep(state["gap"])
            if state["done"]:
                self.wfile.write(b"data: [DONE]\n\n")

        def log_message(self, *args):
            pass

    srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    state["url"] = f"http://127.0.0.1:{srv.server_port}/v1"
    yield state
    srv.shutdown()


@pytest.fixture(autouse=True)
def key(monkeypatch):
    monkeypatch.setenv("TEST_COMPAT_KEY", KEY)


def chat(server, save_to=None, **kw):
    kw.setdefault("api_key_env", "TEST_COMPAT_KEY")
    return oc.openai_chat(server["url"], "req/m", [{"role": "user", "content": "hi"}],
                          temperature=0.3, seed=7, max_tokens=999, save_to=save_to, **kw)


def test_streams_content_and_reasoning_and_saves_the_attempt(server, tmp_path):
    resp = chat(server, tmp_path, timeout_s=30)
    assert resp["message"]["content"] == "hello"
    assert resp["message"]["thinking"] == "let me think"
    assert resp["done_reason"] == "stop"
    assert (resp["prompt_eval_count"], resp["eval_count"]) == (12, 5)
    assert resp["cost_usd"] == 0.00042
    assert resp["usage"]["total_tokens"] == 17
    # Identity: the name as sent and the names the reply gives.
    assert resp["requested_model"] == "req/m"
    assert resp["served_model"] == "served/m"
    assert resp["served_provider"] == "SomeHost"
    assert (tmp_path / "response.md").read_text() == "hello"
    assert (tmp_path / "thinking.md").read_text() == "let me think"
    assert len((tmp_path / "stream.jsonl").read_text().splitlines()) == len(NORMAL)
    assert json.loads((tmp_path / "response.json").read_text())["cost_usd"] == 0.00042
    # seed, temperature and max_tokens pass through; usage is asked for.
    sent = json.loads((tmp_path / "request.json").read_text())
    assert (sent["seed"], sent["temperature"], sent["max_tokens"]) == (7, 0.3, 999)
    assert sent["stream"] is True and sent["stream_options"] == {"include_usage": True}
    assert "usage" not in sent   # only openrouter.ai gets OpenRouter's own field
    assert server["seen"][-1]["path"] == "/v1/chat/completions"


def test_the_key_goes_only_in_the_header(server, tmp_path):
    chat(server, tmp_path, timeout_s=30)
    assert server["seen"][-1]["headers"]["Authorization"] == f"Bearer {KEY}"
    for f in tmp_path.iterdir():
        assert KEY not in f.read_text(), f.name


def test_no_key_env_sends_no_authorization(server):
    chat(server, api_key_env=None, timeout_s=30)
    assert "Authorization" not in server["seen"][-1]["headers"]


def test_a_named_but_unset_key_is_an_endpoint_error(server, monkeypatch):
    monkeypatch.delenv("TEST_COMPAT_KEY")
    with pytest.raises(oc.EndpointError, match="TEST_COMPAT_KEY"):
        chat(server, timeout_s=30)


def test_openrouter_reasoning_field_and_usage_request(server, tmp_path, monkeypatch):
    monkeypatch.setattr(oc, "is_openrouter", lambda url: True)
    server["events"] = [delta(reasoning="hmm"), delta(content="ok", finish="stop"), USAGE]
    resp = chat(server, tmp_path, timeout_s=30)
    assert resp["message"]["thinking"] == "hmm"
    assert json.loads((tmp_path / "request.json").read_text())["usage"] == {"include": True}


def test_is_openrouter_and_host_drop_credentials():
    assert oc.is_openrouter("https://openrouter.ai/api/v1")
    assert not oc.is_openrouter("https://api.openai.com/v1")
    assert not oc.is_openrouter("https://openrouter.ai.example.com/v1")
    assert oc.host("https://user:pw@example.com:8443/v1/?k=s") == "https://example.com:8443/v1"


def test_429_then_success_is_retried(server, monkeypatch):
    server["statuses"] = [429, 503]
    resp = chat(server, timeout_s=30)
    assert resp["message"]["content"] == "hello"
    assert len([s for s in server["seen"] if "body" in s]) == 3


@pytest.mark.parametrize("code", [429, 500, 503])
def test_persistent_429_and_5xx_are_server_errors(server, code):
    server["statuses"] = [code] * (oc.HTTP_RETRIES + 1)
    with pytest.raises(ServerError) as e:
        chat(server, timeout_s=30)
    assert e.value.category == "server_error"
    assert f"HTTP {code}" in str(e.value) and f"busy {code}" in str(e.value)


def test_other_http_errors_are_not_retried(server):
    server["statuses"] = [401, 401]
    with pytest.raises(ServerError, match="HTTP 401"):
        chat(server, timeout_s=30)
    assert server["statuses"] == [401]


def test_deadline_keeps_the_partial_output(server, tmp_path):
    server["events"] = [delta(content=f"{i} ") for i in range(50)] + [delta(finish="stop")]
    server["gap"] = 0.05
    start = time.monotonic()
    with pytest.raises(RequestTimeout) as e:
        chat(server, tmp_path, timeout_s=0.5, idle_timeout_s=5)
    assert time.monotonic() - start < 2
    got = e.value.partial["message"]["content"]
    assert got.startswith("0 1 ") and e.value.partial["chunks"] < 50
    assert (tmp_path / "response.md").read_text() == got
    assert not (tmp_path / "response.json").exists()


def test_a_silent_server_is_a_timeout(server):
    server["delay"] = 3
    with pytest.raises(RequestTimeout) as e:
        chat(server, timeout_s=30, idle_timeout_s=1)
    assert e.value.partial["chunks"] == 0


def test_a_stream_without_finish_reason_is_a_server_error(server):
    server["events"], server["done"] = [delta(content="hal")], False
    with pytest.raises(ServerError, match="finish_reason") as e:
        chat(server, timeout_s=30)
    assert e.value.partial["message"]["content"] == "hal"


def test_an_error_event_is_a_server_error(server):
    server["events"] = [delta(content="a"), {"error": {"message": "upstream died"}}]
    with pytest.raises(ServerError, match="upstream died"):
        chat(server, timeout_s=30)


def test_length_finish_reason_is_reported_for_truncation(server):
    server["events"] = [delta(content="a", finish="length")]
    assert chat(server, timeout_s=30)["done_reason"] == "length"


def test_images_go_as_data_uri_parts_after_the_text(server):
    png = b"\x89PNG\r\n\x1a\nxyz"
    chat(server, timeout_s=30, images=[png])
    [msg] = server["seen"][-1]["body"]["messages"]
    assert msg["content"] == [
        {"type": "text", "text": "hi"},
        {"type": "image_url", "image_url": {"url": "data:image/png;base64,iVBORw0KGgp4eXo="}}]
    chat(server, timeout_s=30)   # without images: the plain string, as before
    assert server["seen"][-1]["body"]["messages"] == [{"role": "user", "content": "hi"}]


# ---------------------------------------------------------------- case0 and experiment

def compat_defn(url, **model):
    return {"experiment": "exp", "facts": ["none"], "modes": ["one-shot"],
            "tasks": [{"id": "t1", "variants": ["canonical"]}], "samples": 1,
            "models": [{"provider": "openai-compat", "model": "vendor/m", "base_url": url,
                        "api_key_env": "TEST_COMPAT_KEY", **model}]}


def test_case0_chat_dispatches_to_the_client(server, tmp_path):
    args = case0.build_parser().parse_args(
        ["--provider", "openai-compat", "--model", "m", "--base-url", server["url"],
         "--api-key-env", "TEST_COMPAT_KEY", "--temperature", "0.2", "--max-tokens", "123"])
    resp = case0.chat(args, [{"role": "user", "content": "hi"}], 99, tmp_path)
    assert resp["message"]["content"] == "hello"
    sent = server["seen"][-1]["body"]
    assert (sent["seed"], sent["temperature"], sent["max_tokens"]) == (99, 0.2, 123)


def test_definition_reaches_case0_and_config_records_identity(server, tmp_path, monkeypatch):
    monkeypatch.setattr(case0, "RACER_CHECK", Path(__file__))
    monkeypatch.setattr(case0, "toolchain", lambda: {})
    monkeypatch.setattr(case0, "run_cell", lambda *a: 0)
    record = tmp_path / "runtime.json"
    record.write_text(json.dumps({"runtime": "llamacpp", "quantization": "Q4_K_M",
                                  "weights_hash": "sha256:abc"}))
    [job] = experiment.expand(compat_defn(server["url"], runtime_record=str(record)))
    assert case0.main(job.argv("exp", tmp_path / "out")) == 0
    cfg_text = (tmp_path / "out" / "exp" / "jobs" / job.job_id / "config.json").read_text()
    cfg = json.loads(cfg_text)
    want = experiment.expected_config(job)
    assert {k: cfg[k] for k in want} == want
    assert cfg["model_host"] == server["url"]
    assert (cfg["runtime"], cfg["quantization"], cfg["model_digest"]) == (
        "llamacpp", "Q4_K_M", "sha256:abc")
    assert cfg["api_key_env"] == "TEST_COMPAT_KEY"
    assert KEY not in cfg_text
    # The preflight sent the key to /models.
    assert server["seen"][0]["path"] == "/v1/models"
    assert server["seen"][0]["headers"]["Authorization"] == f"Bearer {KEY}"


def test_without_a_record_the_runtime_is_openai_compat(server, tmp_path, monkeypatch):
    monkeypatch.setattr(case0, "RACER_CHECK", Path(__file__))
    monkeypatch.setattr(case0, "toolchain", lambda: {})
    monkeypatch.setattr(case0, "run_cell", lambda *a: 0)
    [job] = experiment.expand(compat_defn(server["url"]))
    case0.main(job.argv("exp", tmp_path))
    cfg = json.loads((tmp_path / "exp" / "jobs" / job.job_id / "config.json").read_text())
    assert (cfg["runtime"], cfg["quantization"], cfg["model_digest"]) == (
        "openai-compat", None, None)


def test_case0_stops_before_a_job_folder_when_the_key_is_missing(server, tmp_path,
                                                                 monkeypatch):
    monkeypatch.setattr(case0, "RACER_CHECK", Path(__file__))
    monkeypatch.delenv("TEST_COMPAT_KEY")
    [job] = experiment.expand(compat_defn(server["url"]))
    with pytest.raises(SystemExit):
        case0.main(job.argv("exp", tmp_path))
    assert not (tmp_path / "exp").exists()


def test_openai_compat_needs_a_base_url():
    defn = compat_defn("x")
    del defn["models"][0]["base_url"]
    with pytest.raises(experiment.DefinitionError, match="base_url"):
        experiment.expand(defn)


def test_another_server_is_a_mismatch_not_done(tmp_path):
    [job] = experiment.expand(compat_defn("https://a.example/v1"))
    [other] = experiment.expand(compat_defn("https://b.example/v1"))
    exp_dir = tmp_path / "exp"
    d = exp_dir / "jobs" / job.job_id
    d.mkdir(parents=True)
    (d / "config.json").write_text(json.dumps(experiment.expected_config(job)))
    (d / "metrics.json").write_text(json.dumps({"status": "completed"}))
    assert experiment.job_state(job, exp_dir)[0] == "done"
    assert experiment.job_state(other, exp_dir)[0] == "mismatch"


def test_reasoning_effort_is_sent_only_when_given():
    from tbd.eval.openai_compat_client import openai_body
    msgs = [{"role": "user", "content": "hi"}]
    kw = dict(temperature=0.7, seed=1)
    assert "reasoning" not in openai_body("https://openrouter.ai/api/v1", "m", msgs, **kw)
    body = openai_body("https://openrouter.ai/api/v1", "m", msgs, reasoning_effort="low", **kw)
    assert body["reasoning"] == {"effort": "low"} and "reasoning_effort" not in body
    body = openai_body("http://127.0.0.1:8080/v1", "m", msgs, reasoning_effort="low", **kw)
    assert body["reasoning_effort"] == "low" and "reasoning" not in body
