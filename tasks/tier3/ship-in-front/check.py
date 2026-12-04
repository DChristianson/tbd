"""Checks for a stable NTSC frame with a ship moving in front of a gate."""

# Reported, not graded: racer's strict 3-line VSYNC, and when the reference writes its registers.
INFORMATIONAL = {"vsync", "pf0_windows_41", "pf1_windows_41", "pf2_windows_41", "grp0_in_hblank"}


def check(racer):
    """The prompt names its colors; a shade one luminance step either side of
    each color in check.toml also passes (tbd.eval.checks.within_steps)."""
    return racer.run("check.toml", near=1)
