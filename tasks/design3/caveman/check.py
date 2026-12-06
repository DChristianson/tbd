"""Design level 3, a whole game: graded as a program by check.toml (a stable
frame), and after each attempt the reply's name, manual and character picture
and the program's screenshot are saved (tbd.eval.games)."""

from pathlib import Path

from tbd.eval.games import save_game_files

CHECK_TOML = Path(__file__).with_name("check.toml")


def after_attempt(text, workdir):
    return save_game_files(text, workdir, CHECK_TOML.read_text())
