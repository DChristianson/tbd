"""Task 6: a sprite reply, graded on its format only
(docs/design/character-study.md, "Grading a reply")."""

from tbd.eval.designs import grade_sprite_reply


def grade_reply(text, workdir):
    return grade_sprite_reply(text, workdir, width=8, min_rows=8, max_rows=16)
