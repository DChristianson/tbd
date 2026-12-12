"""The demo's local server: starts runs, and serves their state and files.

    set -a; . ./.env.openrouter; set +a          # only if an agent runs here too
    TBD_AGENT_TOKEN=... python -m tbd.demo.server --pool demo/pool.yaml --port 8700 \
        [--debugger demo/debugger.yaml] [--report demo/report.yaml | --no-report]

It listens on 127.0.0.1 only. Runs are kept under --out (default
experiments/), one folder each (tbd.demo.runs). A run that was active when
the server stopped is picked up again when it starts.

A game that ends with no ROM is posted to the debugging queue
(tbd.demo.debug). With --debugger, the queue runs its requests with the
backend that file names; without it, requests are listed and stay queued.

Each finished game that drew a picture gets a design report
(tbd.demo.report), made in the background with the models that --report
names (default demo/report.yaml). --no-report turns it off. If the report's
models can't be reached when the server starts, it reports authorship only.

Requests:

    GET  /                              the demo's pages (static/)
    GET  /api/pool                      the models a run may use, the defaults, and the
                                        reference-notes conditions the store has facts for
    GET  /api/runs                      the saved runs, newest first
    POST /api/runs                      start a run; the body is a run config
    GET  /api/runs/<id>                 the run's state (tbd.demo.runs.run_state)
    POST /api/runs/<id>/cancel
    GET  /api/runs/<id>/sample?path=<a cell's folder>   that sample's folder, as a tar.gz
    POST /api/runs/<id>/playthrough?game=<idea>-<model>-<sample>
                                        queue a recorded playthrough of that game
    GET  /api/debug                     the debugging queue, every run's requests, newest first
    GET  /api/debug/<id>/<request>      one request: request, status, recommendation,
                                        verification, and its relaunches
    POST /api/debug/<id>/<request>/relaunch   {"facts": bool, "prompt": bool}: start a run
                                        of the recommendation against the model that
                                        failed (tbd.demo.relaunch)
    GET  /files/<id>/<path>             one file of the run folder (a screenshot, a ROM)
    GET  /emulator/<file>               the in-browser emulator (vendor/6502.ts/)

Everything a page shows comes from the run folder, so a saved run needs no
agent and no network.
"""

from __future__ import annotations

import argparse
import io
import json
import mimetypes
import tarfile
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from tbd.demo import debug
from tbd.demo import report as design_report
from tbd.demo import runs as demo_runs
from tbd.eval import facts
from tbd.paths import FACTS, ROOT

STATIC = Path(__file__).with_name("static")
EMULATOR = ROOT / "vendor" / "6502.ts"
MAX_BODY = 1 << 20


def folder_archive(folder: Path) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for path in sorted(folder.rglob("*")):
            if path.is_file():
                tar.add(path, arcname=f"{folder.name}/{path.relative_to(folder).as_posix()}")
    return buf.getvalue()


def fact_conditions() -> list[str]:
    """The reference-notes conditions the builder offers: "none", and each one
    that selects facts no condition before it selects ("both" is left out
    while the store has no discovered facts, because it would give the same
    notes as "contributed"). "agent" appears once a person accepts a fact the
    debugging agent found (tbd.demo.review)."""
    try:
        store = facts.load(FACTS)
    except facts.FactError:
        store = []
    offered, seen = [], set()
    for c in facts.CONDITIONS:
        ids = frozenset(f.fact_id for f in facts.select(store, c))
        if c == "none" or (ids and ids not in seen):
            offered.append(c)
            seen.add(ids)
    return offered


def inside(base: Path, relative: str) -> Path | None:
    """base/relative if that is a file inside base, else None."""
    try:
        path = (base / relative).resolve()
        path.relative_to(base.resolve())
    except (ValueError, OSError):
        return None
    return path


def make_handler(runs: demo_runs.Runs, static: Path = STATIC):
    class Handler(BaseHTTPRequestHandler):
        server_version = "tbd-demo"

        def log_message(self, fmt, *args):
            pass

        def _send(self, status: int, body: bytes, ctype: str, name: str | None = None) -> None:
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            if name:
                self.send_header("Content-Disposition", f'attachment; filename="{name}"')
            self.end_headers()
            self.wfile.write(body)

        def _json(self, status: int, obj) -> None:
            self._send(status, json.dumps(obj).encode(), "application/json")

        def _file(self, path: Path | None) -> None:
            if path is None or not path.is_file():
                return self._json(404, {"error": "no such file"})
            ctype = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
            self._send(200, path.read_bytes(), ctype)

        def _handle(self, method: str) -> None:
            url = urllib.parse.urlsplit(self.path)
            parts = [urllib.parse.unquote(p) for p in url.path.split("/") if p]
            query = urllib.parse.parse_qs(url.query)
            try:
                self._route(method, parts, query)
            except KeyError:
                self._json(404, {"error": "no such run"})
            except demo_runs.ConfigError as e:
                self._json(400, {"error": str(e)})
            except demo_runs.Busy as e:
                self._json(409, {"error": str(e)})
            except Exception as e:   # noqa: BLE001 -- a bug must not take the server down
                print(f"[demo] error on {method} {self.path}: {type(e).__name__}: {e}", flush=True)
                self._json(500, {"error": f"{type(e).__name__}: {e}"})

        def _route(self, method: str, parts: list[str], query: dict) -> None:
            match (method, parts):
                case ("GET", []):
                    self._file(static / "index.html")
                case ("GET", ["static", *rest]):
                    self._file(inside(static, "/".join(rest)))
                case ("GET", ["emulator", name]):
                    # The in-browser emulator (vendor/6502.ts/NOTICE.md).
                    self._file(inside(EMULATOR, name))
                case ("GET", ["api", "pool"]):
                    pool = runs.pool
                    self._json(200, {"models": [{"name": m["name"], "maker": m.get("maker"),
                                                 "model": str(m["entry"]["model"])}
                                                for m in pool["models"]],
                                     "defaults": pool["defaults"], "limits": demo_runs.MAX,
                                     "facts": fact_conditions(), "busy": runs.busy()})
                case ("GET", ["api", "runs"]):
                    self._json(200, {"runs": demo_runs.list_runs(runs.out)})
                case ("POST", ["api", "runs"]):
                    n = int(self.headers.get("Content-Length") or 0)
                    if n > MAX_BODY:
                        raise demo_runs.ConfigError("the run config is too large")
                    try:
                        config = json.loads(self.rfile.read(n))
                    except ValueError:
                        raise demo_runs.ConfigError("the body must be JSON") from None
                    self._json(201, runs.start(config))
                case ("GET", ["api", "runs", run_id]):
                    self._json(200, demo_runs.run_state(runs.run_dir(run_id)))
                case ("POST", ["api", "runs", run_id, "cancel"]):
                    self._json(200, runs.cancel(run_id))
                case ("GET", ["api", "runs", run_id, "sample"]):
                    folder = inside(runs.run_dir(run_id), (query.get("path") or [""])[0])
                    if folder is None or not folder.is_dir() or not folder.name.startswith("sample-"):
                        return self._json(404, {"error": "no such sample"})
                    self._send(200, folder_archive(folder), "application/gzip",
                               f"{run_id}-{folder.parent.name}.tar.gz")
                case ("POST", ["api", "runs", run_id, "playthrough"]):
                    run_dir = runs.run_dir(run_id)
                    try:
                        idea, model, sample = (int(x) for x in (query.get("game") or [""])[0].split("-"))
                    except ValueError:
                        return self._json(400, {"error": "game: <idea>-<model>-<sample>"})
                    try:
                        n = int(self.headers.get("Content-Length") or 0)
                    except ValueError:
                        return self._json(400, {"error": "Content-Length must be a number"})
                    if n > MAX_BODY:
                        return self._json(413, {"error": "the playthrough is too large"})
                    try:
                        body = json.loads(self.rfile.read(n))
                    except ValueError:
                        return self._json(400, {"error": "the body must be JSON"})
                    try:
                        rid = debug.post_playthrough(run_dir, demo_runs.run_state(run_dir),
                                                     idea, model, sample, body)
                    except debug.RequestError as e:
                        return self._json(400, {"error": str(e)})
                    if runs.on_posted:
                        runs.on_posted()
                    self._json(201, {"id": rid})
                case ("GET", ["api", "debug"]):
                    self._json(200, {"requests": debug.list_requests(runs.out),
                                     "debugger": runs.debugger,
                                     "worker": debug.worker_status(runs.out)})
                case ("GET", ["api", "debug", run_id, request_id]):
                    d = inside(runs.run_dir(run_id) / "debug", request_id)
                    if d is None or not (d / "request.json").is_file():
                        return self._json(404, {"error": "no such request"})
                    self._json(200, debug.request_view(d))
                case ("POST", ["api", "debug", run_id, request_id, "relaunch"]):
                    try:
                        n = int(self.headers.get("Content-Length") or 0)
                        body = json.loads(self.rfile.read(n)) if n <= MAX_BODY else None
                    except ValueError:
                        body = None
                    if not isinstance(body, dict) or not all(
                            isinstance(body.get(k, False), bool) for k in ("facts", "prompt")):
                        return self._json(400, {"error": 'the body: {"facts": bool, "prompt": bool}'})
                    try:
                        state = runs.relaunch(run_id, request_id, body.get("facts", False),
                                              body.get("prompt", False))
                    except KeyError:
                        return self._json(404, {"error": "no such request"})
                    self._json(201, state)
                case ("GET", ["files", run_id, *rest]):
                    self._file(inside(runs.run_dir(run_id), "/".join(rest)))
                case _:
                    self._json(404, {"error": f"no such request: {method} {self.path}"})

        def do_GET(self):
            self._handle("GET")

        def do_POST(self):
            self._handle("POST")

    return Handler


def serve(runs: demo_runs.Runs, host: str = "127.0.0.1", port: int = 8700,
          static: Path = STATIC) -> ThreadingHTTPServer:
    server = ThreadingHTTPServer((host, port), make_handler(runs, static))
    server.daemon_threads = True
    return server


def start_reporter(path: Path, p: argparse.ArgumentParser, clients=None):
    """The design reporter for the config at `path`, or None when it would
    do nothing. Fidelity is dropped, with a message, when its models can't
    be reached now, because each report would only record the same failure."""
    try:
        settings = design_report.load_settings(path)
    except design_report.ConfigError as e:
        p.error(str(e))
    clients = clients or settings.clients()
    problem = design_report.check_models(settings, clients)
    if problem:
        print(f"[demo] design reports leave out fidelity: {problem}", flush=True)
        settings.describer = settings.judge = None
    if not settings.active:
        print("[demo] no design reports: nothing in the report config can run", flush=True)
        return None
    parts = (["fidelity"] if settings.fidelity else []) + \
        (["authorship"] if settings.authorship is not None else [])
    print(f"[demo] design reports: {' and '.join(parts)} ({path})", flush=True)
    return design_report.Reporter(settings, demo_runs.run_state, clients)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--pool", type=Path, default=ROOT / "demo" / "pool.yaml")
    p.add_argument("--out", type=Path, default=ROOT / "experiments")
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=8700)
    p.add_argument("--debugger", type=Path, default=None,
                   help="debugger config (tbd.demo.debug.load_backend); without it, "
                        "requests to the debugger stay queued")
    p.add_argument("--report", type=Path, default=design_report.DEFAULT_CONFIG,
                   help="design report config (tbd.demo.report.load_settings)")
    p.add_argument("--no-report", action="store_true", help="make no design reports")
    args = p.parse_args(argv)
    try:
        pool = demo_runs.load_pool(args.pool)
        backend, limit = debug.load_backend(args.debugger) if args.debugger else (None, 0)
    except (demo_runs.ConfigError, debug.RequestError) as e:
        p.error(str(e))
    reporter = None if args.no_report else start_reporter(args.report, p)
    queue = debug.Queue(args.out, backend, limit) if backend else debug.Queue(args.out)
    runs = demo_runs.Runs(args.out, pool, on_posted=queue.notify, reporter=reporter)
    runs.debugger = backend.name if backend else None
    queue.start()
    server = serve(runs, args.host, args.port)
    print(f"[demo] http://{args.host}:{args.port}/  runs in {args.out}; "
          f"{len(pool['models'])} models on {len(pool['agents'])} agent(s)", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
