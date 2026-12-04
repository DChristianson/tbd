"""Checks for a stable NTSC frame with a ship moving down one line a frame."""

# Reported, not graded: racer's strict 3-line VSYNC, and when the reference writes its registers.
INFORMATIONAL = {"vsync", "grp0_in_hblank"}


def check(racer):
    """The prompt names its colors; a shade one luminance step either side of
    each color in check.toml also passes (tbd.eval.checks.within_steps)."""
    return racer.run("check.toml", near=1)
