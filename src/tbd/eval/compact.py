"""Compact saved runs: gzip each finished attempt's stream.jsonl.

stream.jsonl holds every streamed chunk of a reply as it arrived. It is most
of what a run takes on disk (7.6 of 8.4 GB of experiments/ in December 2026),
and nothing reads it once the attempt has ended: response.json holds the
reply, and the reports and the regrade never open the stream. Compressed, it
is about 50 times smaller.

Compacting replaces stream.jsonl with stream.jsonl.gz holding the same bytes.
The original is removed only after the compressed file has been read back and
found identical, so nothing is lost and runs stay never deleted or
overwritten. An attempt still being written is left alone: one without
attempt.json in a job whose metrics say it is running and that isn't stale.

case0 compresses each attempt's stream when the attempt ends, so new runs stay
small; this command does the same for runs saved before that.

    python -m tbd.eval.compact                     # all of experiments/
    python -m tbd.eval.compact experiments/<exp>   # one experiment (or a job, or an attempt)
    python -m tbd.eval.compact --dry-run           # say what it would do
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import os
import shutil
import socket
import sys
import zlib
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from tbd.paths import EXPERIMENTS

STREAM = "stream.jsonl"
PACKED = STREAM + ".gz"
_CHUNK = 1 << 20


class CompactError(Exception):
    """A compressed stream didn't read back as the original."""


def _digest(f) -> str:
    h = hashlib.sha256()
    while block := f.read(_CHUNK):
        h.update(block)
    return h.hexdigest()


def _same(original: Path, packed: Path) -> bool:
    """Whether packed decompresses to original's bytes; False if it can't be read."""
    try:
        with open(original, "rb") as a, gzip.open(packed, "rb") as b:
            return _digest(a) == _digest(b)
    except (EOFError, gzip.BadGzipFile, zlib.error):
        return False


def compress_stream(attempt_dir: Path) -> tuple[int, int] | None:
    """Replace attempt_dir/stream.jsonl by stream.jsonl.gz; (bytes before,
    bytes after), or None when there is no stream.jsonl.

    If stream.jsonl.gz already exists, the plain file is removed only when the
    two hold the same bytes. When they differ (a pod sync can copy a partial
    stream.jsonl beside the complete .gz), neither is touched and CompactError
    is raised: runs are never overwritten. CompactError is also raised, with
    stream.jsonl still in place, if a new .gz doesn't read back the same."""
    original = attempt_dir / STREAM
    if not original.exists():
        return None
    packed = attempt_dir / PACKED
    before = original.stat().st_size
    if packed.exists():
        if not _same(original, packed):
            raise CompactError(f"{packed} exists and doesn't hold the bytes of {original}; "
                               "left both as they were")
    else:
        # One temp name per process: case0's hook and a compact pass may meet here.
        tmp = attempt_dir / f"{PACKED}.{os.getpid()}.tmp"
        try:
            with open(original, "rb") as src, open(tmp, "wb") as raw:
                with gzip.GzipFile(fileobj=raw, mode="wb", filename=STREAM, mtime=0) as gz:
                    shutil.copyfileobj(src, gz, _CHUNK)
                raw.flush()
                os.fsync(raw.fileno())
            if not _same(original, tmp):
                raise CompactError(f"{tmp.name} didn't read back as {original}; left it as it was")
            if packed.exists():   # another process got there first
                if not _same(original, packed):
                    raise CompactError(f"{packed} appeared and doesn't hold the bytes of {original}")
            else:
                os.replace(tmp, packed)
        finally:
            tmp.unlink(missing_ok=True)
    original.unlink()
    return before, packed.stat().st_size


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def job_is_live(job_dir: Path) -> bool:
    """Whether the job may still be writing: metrics say running, and it isn't stale."""
    from tbd.eval import report   # late: report imports a lot
    try:
        metrics = json.loads((job_dir / "metrics.json").read_text())
    except (OSError, ValueError):
        return False
    if metrics.get("status") != "running":
        return False
    try:
        config = json.loads((job_dir / "config.json").read_text())
    except (OSError, ValueError):
        config = {}
    stale = report.stale_reason(metrics, config, datetime.now(timezone.utc),
                                socket.gethostname(), _alive)
    return stale is None


@dataclass
class Totals:
    compressed: int = 0
    skipped_live: int = 0
    failed: int = 0
    before: int = 0
    after: int = 0


def streams(root: Path):
    """Every stream.jsonl under root (an experiments folder, an experiment, a job or an attempt)."""
    if (root / STREAM).exists():
        yield root / STREAM
        return
    yield from sorted(root.rglob(STREAM))


def compact(root: Path, dry_run: bool = False, say=print) -> Totals:
    t = Totals()
    live: dict[Path, bool] = {}
    for stream in streams(root):
        attempt = stream.parent
        if not (attempt / "attempt.json").exists():
            job = attempt.parent.parent   # jobs/<job>/sample-NN/attempt-N
            if job not in live:
                live[job] = job_is_live(job)
            if live[job]:
                t.skipped_live += 1
                continue
        size = stream.stat().st_size
        if dry_run:
            t.compressed += 1
            t.before += size
            continue
        try:
            before, after = compress_stream(attempt)
        except (CompactError, OSError) as e:
            t.failed += 1
            say(f"  failed: {e}")
            continue
        t.compressed += 1
        t.before += before
        t.after += after
    return t


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("paths", nargs="*", type=Path,
                   help="experiments, jobs or attempts to compact (default: all of experiments/)")
    p.add_argument("--dry-run", action="store_true", help="count, don't compress")
    args = p.parse_args(argv)
    total = Totals()
    for root in args.paths or [EXPERIMENTS]:
        if not root.exists():
            print(f"error: {root} doesn't exist", file=sys.stderr)
            return 1
        t = compact(root, args.dry_run)
        for f in ("compressed", "skipped_live", "failed", "before", "after"):
            setattr(total, f, getattr(total, f) + getattr(t, f))
    mb = 1e6
    if args.dry_run:
        print(f"would compress {total.compressed} stream(s), {total.before / mb:.0f} MB")
    else:
        print(f"compressed {total.compressed} stream(s): {total.before / mb:.0f} MB -> "
              f"{total.after / mb:.0f} MB")
    if total.skipped_live:
        print(f"left {total.skipped_live} stream(s) of attempts still being written")
    if total.failed:
        print(f"{total.failed} stream(s) failed and were left as they were", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
