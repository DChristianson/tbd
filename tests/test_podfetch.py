"""podfetch: download a pod runner's archive over HTTP, check it, and copy it into
experiments/ without ever overwriting a run. Served by a real http.server, as
the pod's TBD_ON_EXIT does."""

import functools
import http.server
import json
import threading

import pytest

from tbd.eval import podfetch, podrunner


@pytest.fixture
def pod(tmp_path):
    """A finished pod: /results with archives from write_archive, served over HTTP."""
    results = tmp_path / "results"
    results.mkdir()
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(results))
    handler.log_message = lambda *a: None
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield results, f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()


def make_run(tmp_path, results, name="exp", run="r1", jobs=3):
    exp_dir = tmp_path / "local" / name
    for n in range(jobs):
        d = exp_dir / "jobs" / f"job{n}" / "sample-00" / "attempt-1"
        d.mkdir(parents=True)
        (d / "code.asm").write_text(f"; job {n}\n")
        (exp_dir / "jobs" / f"job{n}" / "metrics.json").write_text('{"status": "completed"}')
    (exp_dir / "manifest.json").write_text("{}")
    return podrunner.write_archive(exp_dir, results, run)


def test_fetches_each_experiment_into_its_own_folder(tmp_path, pod):
    results, url = pod
    make_run(tmp_path, results, "a")
    make_run(tmp_path, results, "b", jobs=1)
    out = tmp_path / "experiments"
    assert podfetch.main([url, "a", "b", "--out", str(out)]) == 0
    assert (out / "a" / "jobs" / "job2" / "sample-00" / "attempt-1" / "code.asm").read_text() \
        == "; job 2\n"
    assert sorted(p.name for p in (out / "b" / "jobs").iterdir()) == ["job0"]
    assert sorted(p.name for p in out.iterdir()) == ["a", "b"]   # no temporary folder left


def test_refuses_to_overwrite_an_existing_run(tmp_path, pod, capsys):
    results, url = pod
    make_run(tmp_path, results, "a")
    out = tmp_path / "experiments"
    (out / "a").mkdir(parents=True)
    (out / "a" / "mine.txt").write_text("keep")
    assert podfetch.main([url, "a", "--out", str(out)]) == 1
    assert "never overwritten" in capsys.readouterr().err
    assert [p.name for p in (out / "a").iterdir()] == ["mine.txt"]
    # --as puts it beside the existing one
    assert podfetch.main([url, "a", "--as", "a-pod2", "--out", str(out)]) == 0
    assert (out / "a-pod2" / "jobs" / "job0" / "metrics.json").exists()


def test_several_runs_need_run(tmp_path, pod, capsys):
    results, url = pod
    make_run(tmp_path / "1", results, "a", run="r1")
    make_run(tmp_path / "2", results, "a", run="r2", jobs=1)
    out = tmp_path / "experiments"
    assert podfetch.main([url, "a", "--out", str(out)]) == 1
    assert "r1, r2" in capsys.readouterr().err
    assert podfetch.main([url, "a", "--run", "r2", "--out", str(out)]) == 0
    assert sorted(p.name for p in (out / "a" / "jobs").iterdir()) == ["job0"]


@pytest.mark.parametrize("damage, message", [
    (lambda b: b[: len(b) // 2], "sha256"),
    (lambda b: b"x" * len(b), "sha256"),
])
def test_a_damaged_archive_is_rejected_and_nothing_is_copied(tmp_path, pod, capsys, damage, message):
    results, url = pod
    make_run(tmp_path, results, "a")
    archive = results / "a" / "r1.tar.gz"
    archive.write_bytes(damage(archive.read_bytes()))
    out = tmp_path / "experiments"
    assert podfetch.main([url, "a", "--out", str(out)]) == 1
    assert message in capsys.readouterr().err
    assert list(out.iterdir()) == []


def test_a_file_count_that_disagrees_is_rejected(tmp_path, pod, capsys):
    results, url = pod
    make_run(tmp_path, results, "a")
    path = results / "a" / "r1.manifest.json"
    manifest = json.loads(path.read_text())
    path.write_text(json.dumps({**manifest, "files": manifest["files"] + 1}))
    out = tmp_path / "experiments"
    assert podfetch.main([url, "a", "--out", str(out)]) == 1
    assert "the manifest says" in capsys.readouterr().err
    assert not (out / "a").exists()


def test_a_cut_off_gzip_is_rejected_even_with_a_matching_checksum(tmp_path):
    results = tmp_path / "results"
    manifest = make_run(tmp_path, results, "a")
    archive = results / "a" / "r1.tar.gz"
    archive.write_bytes(archive.read_bytes()[:-20])
    with pytest.raises(podfetch.FetchError, match="not a readable"):
        podfetch.check_and_unpack(archive, manifest, tmp_path / "u")


def test_an_entry_outside_the_run_folder_is_rejected(tmp_path):
    import io
    import tarfile
    archive = tmp_path / "r1.tar.gz"
    with tarfile.open(archive, "w:gz") as tar:
        info = tarfile.TarInfo("a/r1/../../escape.txt")
        info.size = 1
        tar.addfile(info, io.BytesIO(b"x"))
    with pytest.raises(podfetch.FetchError, match="unexpected entry"):
        podfetch.check_and_unpack(archive, {"root": "a/r1", "files": 1}, tmp_path / "u")
    assert not (tmp_path / "escape.txt").exists()


def test_no_archive_yet_says_why(tmp_path, pod, capsys):
    results, url = pod
    (results / "a" / "r1").mkdir(parents=True)   # synced, but no archive
    assert podfetch.main([url, "a", "--out", str(tmp_path / "e")]) == 1
    assert "no *.manifest.json" in capsys.readouterr().err
