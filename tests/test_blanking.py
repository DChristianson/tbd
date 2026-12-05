"""Outside the picture, black ($00) passes as well as VBLANK: a TV shows
both the same. The checks give `allow_colors = [0x00]` to blank_outside and
picture_block (vendor/racer/checker.md)."""

import pytest

from tbd.eval import tasks
from tbd.eval.checks import grade_program
from tbd.paths import RACER_CHECK

needs_racer = pytest.mark.skipif(not RACER_CHECK.exists(), reason="racer-check not built")


def black_outside(vblank_lines: int = 37, overscan_lines: int = 29) -> str:
    """Tier 1's red screen with VBLANK never on: the background is black
    from the end of VSYNC for `vblank_lines` lines, then red for 192 lines,
    then black for `overscan_lines` lines."""
    return f"""
    processor 6502
NO_ILLEGAL_OPCODES = 1
    include "vcs.h"
    include "macro.h"
    SEG CODE
    ORG $F000
Reset:
    CLEAN_START
NewFrame:
    VERTICAL_SYNC
    lda #$00
    sta COLUBK
    ldx #{vblank_lines}
_vblank_loop:
    sta WSYNC
    dex
    bne _vblank_loop
    lda #$42
    sta COLUBK
    ldx #192
_screen_loop:
    sta WSYNC
    dex
    bne _screen_loop
    lda #$00
    sta COLUBK
    ldx #{overscan_lines}
_overscan_loop:
    sta WSYNC
    dex
    bne _overscan_loop
    jmp NewFrame
    org $FFFC
    .word Reset
    .word Reset
"""


@needs_racer
def test_black_outside_the_picture_passes(tmp_path):
    _, grade = grade_program(tasks.load("tier1", "canonical"), black_outside(), tmp_path)
    assert grade.ok, grade.detail


@needs_racer
def test_the_background_color_on_line_38_still_fails(tmp_path):
    # Red from line 38 to line 231: two lines early, and still 262 lines.
    _, grade = grade_program(tasks.load("tier1", "canonical"), black_outside(35, 29).replace(
        "ldx #192", "ldx #194"), tmp_path)
    assert not grade.ok and grade.failed == ["blanking"], grade.detail
    # The feedback says where line 38 is and what it should show.
    assert "line 38, clock 68: color $42, 2 lines before line 40" in grade.detail
    assert "required blank (VBLANK), or black ($00), on every line outside lines 40-231" \
        in grade.detail


@needs_racer
def test_a_picture_two_lines_early_on_black_is_a_near_miss(tmp_path):
    # Red on lines 38-229: the relaxed tier finds the picture on line 38,
    # past the black lines before it.
    _, grade = grade_program(tasks.load("tier1", "canonical"), black_outside(35, 31), tmp_path)
    assert not grade.ok and grade.near_miss, grade.relaxed
