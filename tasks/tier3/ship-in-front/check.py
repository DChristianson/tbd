"""Checks for a stable NTSC frame with a ship moving in front of a gate."""

# Reported, not graded: racer's strict 3-line VSYNC, and when the reference writes its registers.
INFORMATIONAL = {"vsync", "pf0_windows_41", "pf1_windows_41", "pf2_windows_41", "grp0_in_hblank"}
