"""Named colors in prompts: a check run with near=1 accepts any shade one
luminance step either side of each color in its check file (checks.Racer)."""

import pytest

from tbd.eval import tasks
from tbd.eval.checks import grade_program, within_steps
from tbd.paths import RACER_CHECK

needs_racer = pytest.mark.skipif(not RACER_CHECK.exists(), reason="racer-check not built")


def test_one_step_is_the_same_hue_and_two_luminance_values_away():
    assert within_steps(0x48, 0x46, 1) and within_steps(0x44, 0x46, 1)
    assert not within_steps(0x4A, 0x46, 1)          # two steps
    assert not within_steps(0x56, 0x46, 1)          # another hue
    assert within_steps(0x0C, 0x0E, 1)
    assert not within_steps(0x02, 0x00, 1)          # black is exact


# (task, challenge, a line of the reference, that line with another color, passes?)
CASES = [
    ("tier2", "flag", "RED     = $46", "RED     = $48", True),     # one step lighter
    ("tier2", "flag", "RED     = $46", "RED     = $4A", False),    # two steps
    ("tier2", "flag", "RED     = $46", "RED     = $56", False),    # another hue
    ("tier3", "canonical", "WHITE   = $0E", "WHITE   = $0C", True),
]


@needs_racer
@pytest.mark.parametrize("task,variant,old,new,passes", CASES,
                         ids=[f"{c[0]}-{c[1]}-{c[3].split()[-1]}" for c in CASES])
def test_a_shade_one_step_off_passes(tmp_path, task, variant, old, new, passes):
    spec = tasks.load(task, variant)
    code = spec.reference.read_text()
    assert old in code
    _, grade = grade_program(spec, code.replace(old, new, 1), tmp_path)
    assert grade.ok == passes, grade.detail
    if passes:
        assert grade.accepted
