"""The Ollama client's timeouts, against a local HTTP server that stays silent
before it replies (as Ollama does while it loads a model)."""

import base64
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from tbd.eval import models
from tbd.eval.models import RequestTimeout, ServerError, ollama_chat


@pytest.fixture
def silent_ollama(monkeypatch):
    """An /api/chat server that waits `delay` seconds, then streams two chunks."""
    state = {"delay": 0.0}

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            self.rfile.read(int(self.headers["Content-Length"]))
            time.sleep(state["delay"])
            self.send_response(200)
            self.end_headers()
            part = {"message": {"content": "o"}, "done": False}
            done = {"message": {"content": "k"}, "done": True, "done_reason": "stop"}
            self.wfile.write(json.dumps(part).encode() + b"\n" + json.dumps(done).encode() + b"\n")

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setattr(models, "OLLAMA", f"http://127.0.0.1:{server.server_port}")
    yield state
    server.shutdown()


def chat(**kw):
    return ollama_chat("m", [{"role": "user", "content": "hi"}], temperature=0.7,
                       seed=42, think=None, **kw)


def test_waits_through_a_silent_model_load_shorter_than_the_idle_timeout(silent_ollama):
    silent_ollama["delay"] = 1.5
    resp = chat(timeout_s=30, idle_timeout_s=5)
    assert resp["message"]["content"] == "ok"


def test_silence_longer_than_the_idle_timeout_is_a_timeout(silent_ollama):
    silent_ollama["delay"] = 3
    start = time.time()
    with pytest.raises(RequestTimeout) as e:
        chat(timeout_s=30, idle_timeout_s=1)
    assert time.time() - start < 2.5
    assert e.value.partial["chunks"] == 0
    assert e.value.category == "timeout"


def test_a_wall_clock_jump_is_not_a_timeout(silent_ollama, monkeypatch):
    # The dev container's wall clock can be stepped forward mid-request.
    real, calls = time.time, []

    def jumps_after_first_call():
        calls.append(1)
        return real() + (3600 if len(calls) > 1 else 0)

    monkeypatch.setattr(time, "time", jumps_after_first_call)
    silent_ollama["delay"] = 0.5
    resp = chat(timeout_s=30, idle_timeout_s=5)
    assert resp["message"]["content"] == "ok"


def test_idle_timeout_is_capped_at_the_request_timeout(silent_ollama):
    silent_ollama["delay"] = 3
    start = time.time()
    with pytest.raises(RequestTimeout):
        chat(timeout_s=1, idle_timeout_s=60)
    assert time.time() - start < 2.5


@pytest.fixture
def failing_ollama(monkeypatch):
    """An /api/chat server that replies with `status` and the `lines` given."""
    state = {"status": 200, "lines": []}

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            self.rfile.read(int(self.headers["Content-Length"]))
            self.send_response(state["status"])
            self.end_headers()
            self.wfile.write(b"".join(json.dumps(x).encode() + b"\n" for x in state["lines"]))

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setattr(models, "OLLAMA", f"http://127.0.0.1:{server.server_port}")
    yield state
    server.shutdown()


def test_a_500_before_the_first_token_is_a_server_error_not_a_timeout(failing_ollama, tmp_path):
    # What Ollama answers when the runner it started to load the model dies.
    failing_ollama["status"] = 500
    failing_ollama["lines"] = [{"error": "llama runner process has terminated: signal: killed"}]
    with pytest.raises(ServerError) as e:
        chat(save_to=tmp_path)
    assert e.value.category == "server_error"
    assert str(e.value) == ("HTTP 500 from Ollama: llama runner process has terminated: "
                            "signal: killed after 0 chunks")
    assert e.value.partial["chunks"] == 0


def test_an_error_line_mid_stream_is_a_server_error_that_keeps_the_partial_reply(
        failing_ollama, tmp_path):
    failing_ollama["lines"] = [{"message": {"content": "par"}, "done": False},
                               {"error": "an error was encountered while running the model"}]
    with pytest.raises(ServerError, match="running the model after 1 chunks") as e:
        chat(save_to=tmp_path)
    assert e.value.partial["message"]["content"] == "par"
    assert (tmp_path / "response.md").read_text() == "par"


def test_a_stream_that_ends_without_its_final_chunk_is_a_server_error(failing_ollama):
    failing_ollama["lines"] = [{"message": {"content": "par"}, "done": False}]
    with pytest.raises(ServerError, match="without a final chunk after 1 chunks"):
        chat()


def test_num_thread_goes_in_the_options_only_when_set(monkeypatch, tmp_path):
    seen = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            seen.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
            self.send_response(200)
            self.end_headers()
            self.wfile.write(json.dumps({"message": {"content": "k"}, "done": True}).encode() + b"\n")

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setattr(models, "OLLAMA", f"http://127.0.0.1:{server.server_port}")
    try:
        chat(num_thread=6)
        chat()
    finally:
        server.shutdown()
    assert seen[0]["options"]["num_thread"] == 6
    assert "num_thread" not in seen[1]["options"]


# ---------------------------------------------------------------- images and embeddings

PNG = b"\x89PNG\r\n\x1a\n" + b"rest-of-a-png"


@pytest.fixture
def recording_ollama(monkeypatch):
    """/api/chat and /api/embed on a local server; `seen` holds (path, body)."""
    state = {"seen": [], "embeddings": [[1.0, 0.0], [0.0, 1.0]], "status": 200}

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            state["seen"].append((self.path, body))
            self.send_response(state["status"])
            self.end_headers()
            if self.path == "/api/embed":
                self.wfile.write(json.dumps({"embeddings": state["embeddings"]}).encode())
            else:
                self.wfile.write(json.dumps({"message": {"content": "a frog"},
                                             "done": True}).encode() + b"\n")

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setattr(models, "OLLAMA", f"http://127.0.0.1:{server.server_port}")
    yield state
    server.shutdown()


def test_images_go_base64_in_the_last_user_message(recording_ollama, tmp_path):
    messages = [{"role": "user", "content": "first"}, {"role": "assistant", "content": "ok"},
                {"role": "user", "content": "what is it?"}]
    resp = ollama_chat("m", messages, temperature=0.7, seed=1, think=None, images=[PNG],
                       save_to=tmp_path)
    assert resp["message"]["content"] == "a frog"
    sent = recording_ollama["seen"][0][1]["messages"]
    assert sent[2]["images"] == [base64.b64encode(PNG).decode()]
    assert "images" not in sent[0] and "images" not in sent[1]
    assert "images" not in messages[2]   # the caller's list is left alone
    assert json.loads((tmp_path / "request.json").read_text())["messages"] == sent


def test_without_images_the_request_is_unchanged(recording_ollama):
    ollama_chat("m", [{"role": "user", "content": "hi"}], temperature=0.7, seed=1, think=None)
    assert recording_ollama["seen"][0][1]["messages"] == [{"role": "user", "content": "hi"}]


def test_an_image_that_is_not_png_or_jpeg_is_refused():
    with pytest.raises(ValueError, match="PNG or JPEG"):
        models.with_ollama_images([{"role": "user", "content": "x"}], [b"GIF89a"])
    with pytest.raises(ValueError, match="user message"):
        models.with_ollama_images([{"role": "system", "content": "x"}], [PNG])


def test_embed_posts_the_texts_and_returns_one_vector_each(recording_ollama):
    assert models.ollama_embed("nomic-embed-text", ["a", "b"]) == [[1.0, 0.0], [0.0, 1.0]]
    assert recording_ollama["seen"] == [("/api/embed",
                                         {"model": "nomic-embed-text", "input": ["a", "b"]})]


def test_embed_errors_are_request_failures(recording_ollama):
    with pytest.raises(ServerError, match="returned"):
        models.ollama_embed("m", ["only one"])   # two vectors back for one text
    recording_ollama["status"] = 500
    with pytest.raises(ServerError, match="HTTP 500"):
        models.ollama_embed("m", ["a", "b"])


def test_ollama_requests_name_a_user_agent():
    # RunPod's proxy answers 403 to urllib's default User-Agent.
    from tbd.eval.models import USER_AGENT, ollama_request
    get = ollama_request("/api/tags")
    post = ollama_request("/api/embed", {"model": "m", "input": ["x"]})
    assert get.get_method() == "GET" and get.data is None
    assert post.get_method() == "POST"
    assert json.loads(post.data) == {"model": "m", "input": ["x"]}
    assert post.get_header("Content-type") == "application/json"
    for req in (get, post):
        assert req.get_header("User-agent") == USER_AGENT
        assert not req.get_header("User-agent").startswith("Python-urllib")
