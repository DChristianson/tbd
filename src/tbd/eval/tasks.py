"""Task specs: one folder per variant, tasks/<task>/<variant>/
(docs/design/task-spec.md).

    prompt.txt            the exact text sent to the model
    reference.asm         hand-written solution
    check.toml            strict tier
    relaxed.check.toml    optional near-miss tier
    check.py              optional: check(racer), relaxed(racer), INFORMATIONAL
                          and after_attempt(text, workdir)
    broken/*.asm          optional: programs that must fail the strict check

Earlier task layouts are frozen under tasks/archive/<date>/<task>/<variant>/.
An id that has no folder in tasks/ resolves there (task_dir), so experiment
definitions, saved runs and regrade.py keep working with the old ids. The
archive is never edited; tasks/ and the archive use ids that don't clash.

A design variant (docs/design/character-study.md) asks for a picture instead
of a program. Its check.py defines grade_reply(text, workdir) -> Grade, which
case0 calls instead of extracting and assembling code, and the folder holds

    reference.txt         a reply that passes grade_reply
    broken/*.txt          optional: replies that must fail it
    human/*.txt           optional: human-drawn designs in the reply format
    subject.txt           the subject in a few words, for the fidelity score
"""

from __future__ import annotations

import importlib.util
from dataclasses import dataclass, field
from pathlib import Path
from types import ModuleType

from tbd.paths import TASKS


@dataclass
class TaskSpec:
    task: str
    variant: str
    dir: Path
    module: ModuleType | None = field(default=None, repr=False)

    @property
    def id(self) -> str:
        return f"{self.task}/{self.variant}"

    @property
    def prompt(self) -> str:
        """prompt.txt, byte for byte, without its final newline."""
        return (self.dir / "prompt.txt").read_text().removesuffix("\n")

    @property
    def is_design(self) -> bool:
        """A design variant: check.py grades the reply itself (grade_reply)."""
        return self.module is not None and hasattr(self.module, "grade_reply")

    @property
    def reference(self) -> Path:
        return self.dir / ("reference.txt" if self.is_design else "reference.asm")

    @property
    def broken(self) -> list[Path]:
        return sorted((self.dir / "broken").glob("*.txt" if self.is_design else "*.asm"))

    @property
    def human(self) -> list[Path]:
        return sorted((self.dir / "human").glob("*.txt"))

    def after_attempt(self, text: str, workdir: Path) -> dict | None:
        """The variant's optional hook, called by case0 once an attempt with a
        reply has been graded: check.py's after_attempt(text, workdir), which
        may write more files into the attempt folder (a full-game variant's
        name, manual, character picture and screenshot; tbd.eval.games).
        Returns what the hook returns, or None when the variant has none."""
        hook = getattr(self.module, "after_attempt", None)
        return hook(text, workdir) if hook else None

    def grade_reply(self, text: str, workdir: Path):
        """A design variant's grade for a reply (tbd.eval.grading.Grade)."""
        return self.module.grade_reply(text, workdir)

    @property
    def check_files(self) -> list[str]:
        return sorted(p.name for p in self.dir.glob("*.toml"))

    @property
    def informational(self) -> frozenset[str]:
        return frozenset(getattr(self.module, "INFORMATIONAL", ()))

    def check(self, racer) -> dict:
        if self.module and hasattr(self.module, "check"):
            return self.module.check(racer)
        return racer.run("check.toml")

    def relaxed(self, racer) -> dict | None:
        if self.module and hasattr(self.module, "relaxed"):
            return self.module.relaxed(racer)
        if (self.dir / "relaxed.check.toml").exists():
            return racer.run("relaxed.check.toml")
        return None


def _load_module(task: str, variant: str, path: Path) -> ModuleType:
    name = f"tbd_task_{task}_{variant}".replace("-", "_")
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def task_dir(task: str, root: Path = TASKS) -> Path:
    """The folder for a task id: root/<task>, or else the first archive
    snapshot (oldest name first) that has it. Raises FileNotFoundError."""
    if task in ("", ".", "..", "archive") or "/" in task:
        raise FileNotFoundError(f"not a task id: {task!r}")
    if (root / task).is_dir():
        return root / task
    for snap in sorted((root / "archive").glob("*")):
        if (snap / task).is_dir():
            return snap / task
    raise FileNotFoundError(f"no task {task!r} in {root} or its archive")


def load(task: str, variant: str = "canonical", root: Path = TASKS) -> TaskSpec:
    if variant in ("", ".", "..") or "/" in variant:
        raise FileNotFoundError(f"no task spec for {task}/{variant}: not a variant name")
    try:
        d = task_dir(task, root) / variant
    except FileNotFoundError as e:
        raise FileNotFoundError(f"no task spec for {task}/{variant}: {e}") from None
    if not (d / "prompt.txt").exists():
        raise FileNotFoundError(f"no task spec at {d} (needs prompt.txt)")
    py = d / "check.py"
    return TaskSpec(task, variant, d, _load_module(task, variant, py) if py.exists() else None)


def all_specs(root: Path = TASKS) -> list[TaskSpec]:
    """Every folder tasks/<task>/<variant>/ with a prompt.txt. The archive is
    one level deeper, so it isn't included."""
    return [load(p.parent.parent.name, p.parent.name, root)
            for p in sorted(root.glob("*/*/prompt.txt"))]


def archived_specs(root: Path = TASKS) -> list[TaskSpec]:
    """Every archived variant, tasks/archive/<date>/<task>/<variant>/, as its
    old id resolves it. An id that tasks/ also has is left out."""
    seen, out = set(), []
    for p in sorted(root.glob("archive/*/*/*/prompt.txt")):
        task, variant = p.parent.parent.name, p.parent.name
        if (task, variant) in seen or (root / task).is_dir():
            continue
        seen.add((task, variant))
        out.append(load(task, variant, root))
    return out


def every_spec(root: Path = TASKS) -> list[TaskSpec]:
    """all_specs() plus archived_specs(): every variant that an id resolves to."""
    return all_specs(root) + archived_specs(root)
