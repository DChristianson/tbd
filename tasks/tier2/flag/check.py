"""Checks for a stable NTSC frame showing red, white and blue vertical stripes."""

# Reported, not graded: racer's strict 3-line VSYNC, and when the reference writes its registers.
INFORMATIONAL = {"vsync", "colup0_switch"}


def check(racer):
    """The prompt names its colors; a shade one luminance step either side of
    each color in check.toml also passes (tbd.eval.checks.within_steps)."""
    return racer.run("check.toml", near=1)
