"""Spec for Task 1's assembler contract (see docs/plan/roadmap.md):
`tbd.tools.assembler.assemble()` turns `tasks/t1/canonical/reference.asm` into a
ROM, and reports a bad source as errors rather than a ROM.
"""


import pytest

from tbd.eval import tasks
from tbd.paths import HEADERS
from tbd.tools.assembler import assemble

FIXTURE = tasks.task_dir("tier1") / "canonical" / "reference.asm"

pytestmark = pytest.mark.skipif(
    not FIXTURE.exists(),
    reason="fixture not written yet (Task 1, pre-implementation)",
)


def test_assembles_without_errors():
    """A correct, hand-written source assembles clean: no errors, ROM bytes out."""
    result = assemble(FIXTURE, include_dirs=[HEADERS])
    assert result.ok
    assert result.errors == []
    assert result.rom
    assert len(result.rom) > 0


def test_rom_is_a_standard_cartridge_size():
    """DASM should produce a ROM at one of the real Atari 2600 cart sizes."""
    result = assemble(FIXTURE, include_dirs=[HEADERS])
    assert len(result.rom) in (2048, 4096)


def test_bad_source_reports_errors_not_a_rom(tmp_path):
    """A source with a real assembly error fails with `.ok is False` and a
    non-empty `errors` list — this is what a future failure-attribution step
    would use to tell a code bug apart from a knowledge gap, but that's out
    of scope for Task 1; this just specifies the assembler's own contract."""
    broken = tmp_path / "broken.asm"
    broken.write_text("        processor 6502\n        this is not an opcode\n")
    result = assemble(broken)
    assert not result.ok
    assert result.errors
    assert result.rom is None


@pytest.mark.parametrize("org, after_vectors, size", [
    ("$F000", "", 4096),                      # org $F000 ... vectors at $FFFA: exactly 4K
    ("$F000", "Extra\n    rti\n    rti\n", 4098),   # code after the vectors runs past $FFFF
    ("$F800", "", 2048),                      # a later first ORG makes a smaller image
])
def test_rom_runs_from_the_first_org_to_the_last_byte(tmp_path, org, after_vectors, size):
    """DASM's raw output (-f3) holds every byte from the first ORG to the last
    one assembled; nothing pads it to a cartridge size. Backs fact F018."""
    src = tmp_path / "layout.asm"
    src.write_text(f"    processor 6502\n    org {org}\nReset\n    jmp Reset\n"
                   f"    org $FFFA\n    .word Reset\n    .word Reset\n    .word Reset\n"
                   f"{after_vectors}")
    result = assemble(src)
    assert result.ok, result.errors
    assert len(result.rom) == size


# ---------------------------------------------------------------- paths
# Messages go to models as tool feedback and into published runs, so they must
# name files relative to the source folder, the same on any machine.

BROKEN = '''  processor 6502
  include "vcs.h"
  include "bad.h"
  include "missing.h"
  org $F000
  BOGUS
'''


def _broken(folder):
    folder.mkdir(parents=True)
    (folder / "vcs.h").write_text((HEADERS / "vcs.h").read_text())
    (folder / "bad.h").write_text(" NOTANOP 3\n")
    src = folder / "prog.asm"
    src.write_text(BROKEN)
    return src


def test_messages_name_files_relative_to_the_source_folder(tmp_path):
    result = assemble(_broken(tmp_path / "attempt-1"))
    assert "prog.asm (6): error: Unknown Mnemonic 'BOGUS'." in result.errors
    assert "bad.h (1): error: Unknown Mnemonic 'NOTANOP'." in result.errors
    for m in result.errors + result.warnings:
        assert str(tmp_path) not in m and not m.startswith("/"), m


def test_a_missing_include_is_kept_as_a_warning(tmp_path):
    result = assemble(_broken(tmp_path / "a"))
    assert "Warning: Unable to open 'missing.h'" in result.warnings


def test_the_same_program_gives_the_same_messages_in_any_folder(tmp_path):
    a = assemble(_broken(tmp_path / "one" / "attempt-1"))
    b = assemble(_broken(tmp_path / "somewhere" / "much" / "deeper" / "attempt-7"))
    assert (a.errors, a.warnings) == (b.errors, b.warnings)
