"""Checks for a stable NTSC frame showing the number 42 near the top left."""

# Reported, not graded: racer's strict 3-line VSYNC.
INFORMATIONAL = {"vsync"}


def check(racer):
    """The prompt names its colors; a shade one luminance step either side of
    each color in check.toml also passes (tbd.eval.checks.within_steps)."""
    return racer.run("check.toml", near=1)
