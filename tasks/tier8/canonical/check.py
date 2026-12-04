"""Checks for a stable NTSC frame with a bounce game on joystick 0 against a computer paddle, with a hit sound."""

# Reported, not graded: racer's strict 3-line VSYNC.
INFORMATIONAL = {"vsync"}


def check(racer):
    """The prompt names its colors; a shade one luminance step either side of
    each color in check.toml also passes (tbd.eval.checks.within_steps)."""
    return racer.run("check.toml", near=1)
