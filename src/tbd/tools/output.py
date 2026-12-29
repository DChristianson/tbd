"""Tool output without local paths.

What the tools print (DASM, batari Basic, racer-check) goes to models as tool
feedback and into saved runs, which are published. Both must read the same on
any machine, so every wrapper does two things:

1. It runs the tool in its working folder and names files relative to it,
   so the output is relative to begin with.
2. It passes every message it keeps through `relative`, against the folders
   the tool could name (working, temporary, include), as a backstop for a
   tool that echoes an absolute path anyway.
"""

from __future__ import annotations

import re
from pathlib import Path


def relative(message: str, folder, *others) -> str:
    """message with `folder`'s path (and any of `others`) removed, so a file
    in it is named relative to it: "/x/attempt-1/prog.asm (3): ..." becomes
    "prog.asm (3): ...".

    Both the given and the resolved form of each folder are removed, longest
    first, and only where a path starts (at the start of the message, or
    after whitespace, a quote or a bracket). So `/tmp/a` leaves
    `/var/tmp/a/x` alone, and `/var/x` can't eat into `/private/var/x`.
    A folder named exactly (with no file after it) becomes ".". A root
    folder removes nothing.
    """
    forms = set()
    for d in (folder, *others):
        for form in (str(Path(d)), str(Path(d).resolve())):
            form = form.rstrip("/")
            if form:
                forms.add(form)
    start = r"(?:(?<=^)|(?<=[\s'\"(\[]))"
    for form in sorted(forms, key=len, reverse=True):
        message = re.sub(start + re.escape(form) + "/", "", message)
        message = re.sub(start + re.escape(form) + r"(?=$|[\s'\")\],:])", ".", message)
    return message


def relative_all(messages, folder, *others) -> list[str]:
    """`relative` over a list of messages."""
    return [relative(m, folder, *others) for m in messages]
