"""Checks for a stable NTSC frame with a white ship on joystick 0 and a yellow ship on joystick 1."""

# Reported, not graded: racer's strict 3-line VSYNC, and when the reference writes its registers.
INFORMATIONAL = {"vsync", "grp0_in_hblank", "grp1_in_hblank"}
