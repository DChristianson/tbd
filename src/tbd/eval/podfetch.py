"""Fetch a pod's results: one download per experiment, checked, then copied into experiments/.

    python -m tbd.eval.podfetch https://<pod-id>-8000.proxy.runpod.net t1-a t1-b
    python -m tbd.eval.podfetch URL t1-a --run 20261120T1930Z-a3f9c1 --as t1-a-pod2

The pod runner, as it exits with --sync DIR, writes DIR/<name>/<run code>.tar.gz
and DIR/<name>/<run code>.manifest.json for each experiment (podrunner,
write_archive). A pod serves DIR over HTTP from its TBD_ON_EXIT command
(docs/running.md, "Run on RunPod"). For each experiment named, this:

1. finds the manifest: <URL>/<name>/<run>.manifest.json with --run, else the
   only *.manifest.json in the listing of <URL>/<name>/ (more than one, from
   several launches to the same volume, needs --run);
2. downloads the archive into a new temporary folder, and checks its sha256
   against the manifest;
3. reads the whole archive, which checks the gzip stream, and checks that it
   holds the manifest's number of files, every one a plain file under
   <name>/<run>/;
4. unpacks it there, then moves <name>/<run>/ to experiments/<name>/ (or
   --as NAME), only if that folder doesn't exist yet. Runs are never
   overwritten: an existing folder is an error, and is left as it was.

Exit status: 0 every experiment fetched, 1 any one failed (the rest are still
tried), 2 bad arguments.
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import re
import shutil
import sys
import tarfile
import tempfile
import urllib.parse
import urllib.request
from pathlib import Path, PurePosixPath

from tbd.paths import ROOT

USER_AGENT = "tbd-podfetch"
FOLDER = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")


class FetchError(Exception):
    pass


def get(url: str, timeout: float = 60):
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    return urllib.request.urlopen(req, timeout=timeout)


def find_manifest(base: str, name: str, run: str | None, opener=get) -> dict:
    """The manifest of experiment `name`, as a dict."""
    folder = f"{base.rstrip('/')}/{urllib.parse.quote(name)}/"
    if run is None:
        with opener(folder) as r:
            listing = r.read().decode("utf-8", "replace")
        runs = sorted({urllib.parse.unquote(m) for m in
                       re.findall(r'href="([^"/?#]+)\.manifest\.json"', listing)})
        if not runs:
            raise FetchError(f"no *.manifest.json at {folder}: did the pod runner finish "
                             "(its log ends with 'on exit:'), and was it built with archives?")
        if len(runs) > 1:
            raise FetchError(f"several runs at {folder}: {', '.join(runs)}; pick one with --run")
        run = runs[0]
        if not FOLDER.fullmatch(run):
            raise FetchError(f"{folder}: {run!r} is not a run code")
    with opener(f"{folder}{urllib.parse.quote(run)}.manifest.json") as r:
        manifest = json.loads(r.read())
    if (manifest.get("experiment"), manifest.get("run_code"), manifest.get("root")) \
            != (name, run, f"{name}/{run}") or not FOLDER.fullmatch(str(manifest.get("archive"))):
        raise FetchError(f"manifest at {folder} is for {manifest.get('experiment')}/"
                         f"{manifest.get('run_code')}, not {name}/{run}")
    manifest["url"] = f"{folder}{urllib.parse.quote(manifest['archive'])}"
    return manifest


def download(url: str, path: Path, opener=get) -> str:
    """Saves url to path; its sha256."""
    digest = hashlib.sha256()
    with opener(url, timeout=600) as r, open(path, "wb") as f:
        for block in iter(lambda: r.read(1 << 20), b""):
            digest.update(block)
            f.write(block)
    return digest.hexdigest()


def check_and_unpack(archive: Path, manifest: dict, into: Path) -> Path:
    """Checks the archive against the manifest and unpacks it into `into`;
    the unpacked run folder. Only plain files under the manifest's root are
    accepted: no links, devices, absolute paths or '..'."""
    root = PurePosixPath(manifest["root"])
    try:
        with gzip.open(archive) as g:   # to the end, so a cut-off stream fails its check
            while g.read(1 << 20):
                pass
        with tarfile.open(archive, "r:gz") as tar:
            members = tar.getmembers()
            files = [m for m in members if m.isfile()]
            for m in members:
                p = PurePosixPath(m.name)
                if not (m.isfile() or m.isdir()) or p.is_absolute() or ".." in p.parts \
                        or root not in p.parents:
                    raise FetchError(f"{archive.name}: unexpected entry {m.name!r}")
            if len(files) != manifest["files"]:
                raise FetchError(f"{archive.name}: {len(files)} files, the manifest says "
                                 f"{manifest['files']}")
            for m in files:
                dst = into.joinpath(*PurePosixPath(m.name).parts)
                dst.parent.mkdir(parents=True, exist_ok=True)
                with tar.extractfile(m) as src, open(dst, "wb") as out:
                    shutil.copyfileobj(src, out)
    except (tarfile.TarError, EOFError, OSError) as e:
        raise FetchError(f"{archive.name}: not a readable .tar.gz ({type(e).__name__}: {e})") from e
    run_dir = into.joinpath(*root.parts)
    run_dir.mkdir(parents=True, exist_ok=True)   # a run with no files yet
    return run_dir


def fetch(base: str, name: str, run: str | None, out: Path, as_name: str | None = None,
          opener=get, log=print) -> Path:
    """One experiment, steps 1 to 4 of the module docstring; the new folder."""
    for n in (name, as_name, run):
        if n is not None and not FOLDER.fullmatch(n):
            raise FetchError(f"{n!r}: not a single folder name")
    target = out / (as_name or name)
    if target.exists():
        raise FetchError(f"{target} exists; runs are never overwritten (use --as NAME)")
    manifest = find_manifest(base, name, run, opener)
    log(f"{name}: run {manifest['run_code']}, {manifest['files']} files, "
        f"{manifest['bytes']} bytes")
    out.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".podfetch-", dir=out) as tmp:
        archive = Path(tmp) / manifest["archive"]
        sha = download(manifest["url"], archive, opener)
        if sha != manifest["sha256"]:
            raise FetchError(f"{manifest['url']}: sha256 {sha}, the manifest says "
                             f"{manifest['sha256']}")
        unpacked = check_and_unpack(archive, manifest, Path(tmp) / "unpacked")
        try:
            target.mkdir()   # fails if it exists, even if created while downloading
        except FileExistsError:
            raise FetchError(f"{target} exists; runs are never overwritten (use --as NAME)") \
                from None
        for child in unpacked.iterdir():   # same filesystem: the temporary folder is in `out`
            child.rename(target / child.name)
    log(f"{name}: -> {target}")
    return target


def main(argv: list[str] | None = None, opener=get) -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("url", help="where the pod serves its sync folder, e.g. "
                               "https://<pod-id>-8000.proxy.runpod.net")
    p.add_argument("names", nargs="+", metavar="experiment")
    p.add_argument("--run", metavar="CODE", help="the run code, when there is more than one")
    p.add_argument("--as", dest="as_name", metavar="NAME",
                   help="folder name under --out (one experiment only; default: its name)")
    p.add_argument("--out", type=Path, default=ROOT / "experiments")
    args = p.parse_args(argv)
    if args.as_name and len(args.names) > 1:
        p.error("--as takes one experiment")
    failed = 0
    for name in args.names:
        try:
            fetch(args.url, name, args.run, args.out, args.as_name, opener)
        except (FetchError, OSError, ValueError, KeyError) as e:
            print(f"{name}: failed: {e}", file=sys.stderr)
            failed += 1
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
