"""tbd.eval.compact: a finished attempt's stream.jsonl becomes stream.jsonl.gz
with the same bytes; nothing is lost and live attempts are left alone."""

import gzip
import json
import os
import socket

import pytest

from tbd.eval import compact

STREAM = b"".join(json.dumps({"i": i, "delta": "x" * 50}).encode() + b"\n" for i in range(500))


def _attempt(root, job="job", sample=0, n=1, finished=True, stream=STREAM):
    d = root / "jobs" / job / f"sample-{sample:02d}" / f"attempt-{n}"
    d.mkdir(parents=True)
    (d / "stream.jsonl").write_bytes(stream)
    if finished:
        (d / "attempt.json").write_text("{}")
    return d


def _metrics(root, job, **m):
    (root / "jobs" / job / "metrics.json").write_text(json.dumps(m))


def test_compress_keeps_every_byte(tmp_path):
    d = _attempt(tmp_path)
    before, after = compact.compress_stream(d)
    assert before == len(STREAM) and after < before / 10
    assert not (d / "stream.jsonl").exists()
    assert gzip.decompress((d / "stream.jsonl.gz").read_bytes()) == STREAM
    assert not list(d.glob("*.tmp"))


def test_nothing_to_do_without_a_stream(tmp_path):
    d = _attempt(tmp_path)
    compact.compress_stream(d)
    assert compact.compress_stream(d) is None


def test_an_existing_gz_is_used_only_if_it_matches(tmp_path):
    d = _attempt(tmp_path)
    # The same bytes already compressed (another pass got there first): the plain file goes.
    (d / "stream.jsonl.gz").write_bytes(gzip.compress(STREAM))
    compact.compress_stream(d)
    assert not (d / "stream.jsonl").exists()
    assert gzip.decompress((d / "stream.jsonl.gz").read_bytes()) == STREAM
    # A partial plain file beside a complete .gz (a pod sync mid-attempt): both kept.
    d2 = _attempt(tmp_path, sample=1, stream=STREAM[:1000])
    (d2 / "stream.jsonl.gz").write_bytes(gzip.compress(STREAM))
    with pytest.raises(compact.CompactError, match="left both"):
        compact.compress_stream(d2)
    assert (d2 / "stream.jsonl").read_bytes() == STREAM[:1000]
    assert gzip.decompress((d2 / "stream.jsonl.gz").read_bytes()) == STREAM
    # An unreadable .gz: also both kept.
    d3 = _attempt(tmp_path, sample=2)
    (d3 / "stream.jsonl.gz").write_bytes(gzip.compress(STREAM)[:100])
    with pytest.raises(compact.CompactError):
        compact.compress_stream(d3)
    assert (d3 / "stream.jsonl").read_bytes() == STREAM


def test_a_failed_write_leaves_no_temp_file(tmp_path, monkeypatch):
    d = _attempt(tmp_path)

    def boom(src, dst, n):
        raise OSError(28, "No space left on device")
    monkeypatch.setattr(compact.shutil, "copyfileobj", boom)
    with pytest.raises(OSError):
        compact.compress_stream(d)
    assert (d / "stream.jsonl").read_bytes() == STREAM
    assert not list(d.glob("*.tmp")) and not (d / "stream.jsonl.gz").exists()


def test_a_bad_read_back_keeps_the_original(tmp_path, monkeypatch):
    d = _attempt(tmp_path)
    monkeypatch.setattr(compact, "_same", lambda a, b: False)
    with pytest.raises(compact.CompactError):
        compact.compress_stream(d)
    assert (d / "stream.jsonl").read_bytes() == STREAM
    assert not (d / "stream.jsonl.gz").exists()
    assert not list(d.glob("*.tmp"))


def test_compact_skips_attempts_still_being_written(tmp_path):
    exp = tmp_path / "exp"
    done = _attempt(exp, job="a")
    live = _attempt(exp, job="a", sample=1, finished=False)
    _metrics(exp, "a", status="running", pid=os.getpid(), host=socket.gethostname(),
             updated_at="2099-01-01T00:00:00+00:00")
    t = compact.compact(exp)
    assert (t.compressed, t.skipped_live, t.failed) == (1, 1, 0)
    assert (done / "stream.jsonl.gz").exists()
    assert (live / "stream.jsonl").read_bytes() == STREAM


def test_compact_takes_unfinished_attempts_of_a_job_that_ended(tmp_path):
    exp = tmp_path / "exp"
    cut = _attempt(exp, job="b", finished=False)   # e.g. interrupted mid-reply
    _metrics(exp, "b", status="interrupted")
    assert compact.compact(exp).compressed == 1
    assert gzip.decompress((cut / "stream.jsonl.gz").read_bytes()) == STREAM


def test_dry_run_changes_nothing(tmp_path, capsys):
    exp = tmp_path / "exp"
    d = _attempt(exp)
    assert compact.main([str(exp), "--dry-run"]) == 0
    assert "would compress 1 stream(s)" in capsys.readouterr().out
    assert (d / "stream.jsonl").read_bytes() == STREAM


def test_main_reports_totals(tmp_path, capsys):
    exp = tmp_path / "exp"
    _attempt(exp)
    _attempt(exp, sample=1)
    assert compact.main([str(exp)]) == 0
    assert "compressed 2 stream(s)" in capsys.readouterr().out
    assert compact.main([str(tmp_path / "missing")]) == 1
