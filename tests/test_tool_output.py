"""Tool output without local paths (tbd.tools.output), for every wrapper.

What DASM, batari Basic and racer-check print goes to models as feedback and
into saved runs that are published, so it must read the same on any machine.
Each wrapper is run from two folders here, and its output compared.
"""

import json
import re
import tempfile

import pytest

from tbd.eval import tasks
from tbd.paths import BATARI, RACER_CHECK
from tbd.tools.output import relative, relative_all

# ---------------------------------------------------------------- relative


def test_a_folder_is_removed_where_a_path_starts():
    assert relative("/w/a/prog.asm (3): error: x", "/w/a") == "prog.asm (3): error: x"
    assert relative("Warning: Unable to open '/w/a/x.h'", "/w/a") == "Warning: Unable to open 'x.h'"
    assert relative('{"rom":"/w/a/build/prog.bin"}', "/w/a") == '{"rom":"build/prog.bin"}'
    assert relative("line one\n/w/a/x.h (1): e", "/w/a") == "line one\nx.h (1): e"


def test_a_folder_named_on_its_own_becomes_a_dot():
    assert relative("cannot read /w/a: denied", "/w/a") == "cannot read .: denied"


def test_only_whole_leading_folders_are_removed():
    # the longer form first: /var/f/x must not eat into /private/var/f/x
    assert relative("/private/var/f/x/prog.asm (1): e", "/var/f/x", "/private/var/f/x") == "prog.asm (1): e"
    assert relative("/var/tmp/a/x (1): e", "/tmp/a") == "/var/tmp/a/x (1): e"
    assert relative("/w/ab/x (1): e", "/w/a") == "/w/ab/x (1): e"
    assert relative("/x/prog.asm (1): e", "/") == "/x/prog.asm (1): e"


def test_the_given_and_the_resolved_form_are_both_removed(tmp_path):
    (tmp_path / "real").mkdir()
    link = tmp_path / "link"
    link.symlink_to(tmp_path / "real")
    assert relative(f"{link}/p.asm (3): e", link) == "p.asm (3): e"
    assert relative(f"{tmp_path / 'real'}/p.asm (3): e", link) == "p.asm (3): e"
    assert relative_all([f"{link}/a", "b"], link) == ["a", "b"]


# ------------------------------------------------------------------ batari

needs_bb = pytest.mark.skipif(not __import__("tbd.tools.batari", fromlist=["x"]).available(BATARI),
                              reason="batari Basic not built (.devcontainer/build-batari.sh)")

BROKEN_BAS = """\
main
 COLUP0 = $44
 goto nowhere
 frobnicate 3
 drawscreen
 goto main
"""


@needs_bb
def test_batari_output_is_the_same_from_any_temp_folder():
    # bB runs in a fresh temp folder with relative names, so its output is
    # relative by construction; this guards that, and the relative() backstop.
    from tbd.tools.batari import compile_bas
    a, b = compile_bas(BROKEN_BAS), compile_bas(BROKEN_BAS)   # each in its own temp folder
    assert a.errors and (a.errors, a.warnings, a.output) == (b.errors, b.warnings, b.output)
    for m in a.errors + a.warnings + [a.output]:
        assert tempfile.gettempdir() not in m and str(BATARI) not in m, m


# ------------------------------------------------------------- racer-check

needs_racer = pytest.mark.skipif(not RACER_CHECK.exists(), reason="racer-check not built")

GOOD_ASM = """  processor 6502
  include "vcs.h"
  include "macro.h"
  org $F000
Reset
  CLEAN_START
Frame
  VERTICAL_SYNC
  ldx #229
Lines
  sta WSYNC
  dex
  bne Lines
  jmp Frame
  org $FFFC
  .word Reset
  .word Reset
"""


@needs_racer
def test_a_racer_check_result_is_the_same_from_any_folder(tmp_path):
    from tbd.eval.grading import assemble_program, run_racer_check
    results = []
    for folder in (tmp_path / "one" / "attempt-1", tmp_path / "deeper" / "x" / "attempt-3"):
        assemble_program(GOOD_ASM, folder)
        # an absolute ROM path in the check file: the backstop must still apply
        check = re.sub(r'(?m)^rom = .*$', f'rom = "{folder}/build/prog.bin"',
                       (tasks.task_dir("tier1") / "canonical" / "check.toml").read_text())
        run_racer_check(folder, check, "check")
        saved = (folder / "check.result.json").read_text()
        assert '"rom": "build/prog.bin"' in saved          # racer-check echoes the absolute path
        assert str(tmp_path) not in saved
        results.append(json.loads(saved))
    assert results[0] == results[1]


@needs_racer
def test_a_frames_failure_names_no_local_folder(tmp_path):
    from tbd.eval.frames import simulate
    rom = tmp_path / "deep" / "missing.bin"     # racer-check's error names it by absolute path
    rom.parent.mkdir()
    with pytest.raises(RuntimeError) as e:
        simulate(rom, 'rom = ""\n[run]\nframes = 2\n', 2)
    assert "missing.bin: No such file" in str(e.value)
    assert str(tmp_path) not in str(e.value) and tempfile.gettempdir() not in str(e.value)
