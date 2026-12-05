"""Every task variant in tasks/<task>/<variant>/ (docs/design/task-spec.md):
its reference passes its own checks, its broken programs fail, its check
files load, and its prompt doesn't quote the reference. A design variant
(check.py defines grade_reply) instead has a reference reply that passes, broken
replies that fail, and a prompt that differs from canonical only in its
subject. Adding a folder with a prompt.txt adds it here; there is no list to
update."""

import re

import pytest

from tbd.eval import tasks
from tbd.eval.checks import Racer, grade_program
from tbd.eval.designs import DESIGN_CATEGORIES
from tbd.eval.grading import assemble_program, property_names, run_racer_check, with_rom
from tbd.paths import RACER_CHECK

SPECS = tasks.all_specs()
PROGRAMS = [s for s in SPECS if not s.is_design]
DESIGNS = [s for s in SPECS if s.is_design]
needs_racer = pytest.mark.skipif(not RACER_CHECK.exists(), reason="racer-check not built")


def by_id(specs):
    return pytest.mark.parametrize("spec", specs, ids=[s.id for s in specs])


BROKEN = [(s, p) for s in PROGRAMS for p in s.broken]
BROKEN_REPLIES = [(s, p) for s in DESIGNS for p in s.broken]
HUMAN = [(s, p) for s in DESIGNS for p in s.human]


def test_there_are_tasks():
    assert any(s.id == "tier1/canonical" for s in SPECS)


@by_id(PROGRAMS)
def test_spec_files(spec):
    assert spec.prompt.strip(), "prompt.txt is empty"
    assert spec.reference.exists()
    assert "check.toml" in spec.check_files


@by_id(PROGRAMS)
def test_prompt_does_not_quote_the_reference(spec):
    """The reference's header comments describe the solution; none of their
    lines may appear in the prompt."""
    comments = [m.strip() for m in re.findall(r"(?m);(.*)$", spec.reference.read_text())]
    prompt = spec.prompt
    leaked = [c for c in comments if len(c) >= 20 and c in prompt]
    assert not leaked


@by_id(PROGRAMS)
def test_informational_names_are_properties(spec):
    names = {n for f in spec.check_files for n in property_names((spec.dir / f).read_text())}
    assert spec.informational <= names


@needs_racer
@by_id(PROGRAMS)
def test_reference_passes(spec, tmp_path):
    """Strict and relaxed tiers, through check.py when there is one, and
    every other check file in the folder at least loads."""
    asm, failed = assemble_program(spec.reference.read_text(), tmp_path)
    assert failed is None, asm["errors"]
    racer = Racer(spec.dir, tmp_path)
    for tier, report in (("strict", spec.check(racer)), ("relaxed", spec.relaxed(racer))):
        if report is not None:
            assert report["passed"], (tier, report.get("error") or report["unexpected"][:1])
            assert not report["accepted"], (tier, "reference needed an accepted color")
    for name in set(spec.check_files) - set(racer.ran):
        report = run_racer_check(tmp_path, with_rom((spec.dir / name).read_text()), f"load-{name}")
        assert "error" not in report, (name, report["error"])


@needs_racer
@pytest.mark.parametrize("spec,path", BROKEN, ids=[f"{s.id}/{p.stem}" for s, p in BROKEN])
def test_broken_program_fails(spec, path, tmp_path):
    asm, grade = grade_program(spec, path.read_text(), tmp_path)
    assert asm["ok"], asm["errors"]
    assert not grade.ok and grade.category in ("timing", "output_mismatch"), grade.detail


# ---------------------------------------------------------------- design variants

@by_id(DESIGNS)
def test_design_files(spec):
    assert spec.prompt.strip(), "prompt.txt is empty"
    assert spec.reference.exists()
    assert (spec.dir / "subject.txt").read_text().strip()


@by_id(DESIGNS)
def test_design_reference_passes(spec, tmp_path):
    grade = spec.grade_reply(spec.reference.read_text(), tmp_path)
    assert grade.ok, grade.detail
    assert (tmp_path / "design.json").exists() and (tmp_path / "design.png").exists()


@by_id(DESIGNS)
def test_design_prompt_differs_from_canonical_only_in_its_subject(spec):
    """So that a difference between subjects can't come from the wording."""
    canonical = tasks.load(spec.task, "canonical")
    subject = (spec.dir / "subject.txt").read_text().strip()
    canonical_subject = (canonical.dir / "subject.txt").read_text().strip()
    assert subject in spec.prompt
    assert spec.prompt.replace(subject, canonical_subject, 1) == canonical.prompt


@pytest.mark.parametrize("spec,path", BROKEN_REPLIES,
                         ids=[f"{s.id}/{p.stem}" for s, p in BROKEN_REPLIES])
def test_broken_reply_fails(spec, path, tmp_path):
    grade = spec.grade_reply(path.read_text(), tmp_path)
    assert not grade.ok and grade.category in DESIGN_CATEGORIES, grade.category


@pytest.mark.parametrize("spec,path", HUMAN, ids=[f"{s.id}/{p.stem}" for s, p in HUMAN])
def test_human_design_passes(spec, path, tmp_path):
    grade = spec.grade_reply(path.read_text(), tmp_path)
    assert grade.ok, grade.detail


# ---------------------------------------------------------------- archive

def test_old_task_ids_resolve_through_the_archive():
    from tbd.paths import TASK_ARCHIVE
    d = tasks.task_dir("t1")
    assert d.parent.parent == TASK_ARCHIVE and (d / "canonical" / "prompt.txt").exists()
    assert tasks.load("t1", "canonical").dir == d / "canonical"


def test_task_ids_never_escape_tasks():
    for bad in ("", ".", "..", "archive", "archive/2026-12/t1", "../src"):
        with pytest.raises(FileNotFoundError):
            tasks.task_dir(bad)
        with pytest.raises(FileNotFoundError):
            tasks.load(bad, "canonical")
    for bad in ("..", "../t2/canonical", ""):
        with pytest.raises(FileNotFoundError):
            tasks.load("t1", bad)


def test_a_live_task_shadows_an_archived_one(tmp_path):
    for d in (tmp_path / "t1" / "canonical", tmp_path / "archive" / "old" / "t1" / "canonical",
              tmp_path / "archive" / "old" / "t9" / "canonical"):
        d.mkdir(parents=True)
        (d / "prompt.txt").write_text("p\n")
    assert tasks.task_dir("t1", tmp_path) == tmp_path / "t1"
    assert tasks.task_dir("t9", tmp_path) == tmp_path / "archive" / "old" / "t9"
    assert [s.id for s in tasks.all_specs(tmp_path)] == ["t1/canonical"]
    assert [s.id for s in tasks.archived_specs(tmp_path)] == ["t9/canonical"]


def test_every_saved_definition_still_expands():
    from tbd.eval.experiment import expand
    import yaml
    from tbd.paths import ROOT
    for f in sorted((ROOT / "experiments.d").glob("*.yaml")):
        assert expand(yaml.safe_load(f.read_text())), f.name


@pytest.mark.parametrize("task,variant", [("t1", "pal"), ("t2", "bands"), ("t3", "flag"),
                                          ("t4", "ball"), ("t6", "frog")])
def test_regrade_finds_an_old_jobs_task(tmp_path, task, variant):
    import json
    from tbd.eval import regrade
    attempt = tmp_path / "job" / "sample-00" / "attempt-1"
    attempt.mkdir(parents=True)
    (tmp_path / "job" / "config.json").write_text(json.dumps({"task": task, "variant": variant}))
    assert regrade.job_spec(attempt).dir == tasks.task_dir(task) / variant


# Where each archived task's challenges were copied in the tier layout.
# t7 (a batari Basic game) has no copy yet.
TIER_COPIES = {"t1": ("tier1", {}), "t2": ("tier1", {"canonical": "sweep"}),
               "t3": ("tier2", {}), "t4": ("tier3", {}), "t6": ("design1", {})}


@by_id([s for s in tasks.archived_specs() if s.task in TIER_COPIES])
def test_archived_challenge_has_an_identical_tier_copy(spec):
    tier, renames = TIER_COPIES[spec.task]
    copy = tasks.load(tier, renames.get(spec.variant, spec.variant))
    # Prompts and check.py may change after the copy (colors are named in
    # the tier prompts); the check files and reference must still match,
    # apart from the tier copies accepting black outside the picture
    # (allow_colors).
    assert copy.check_files == spec.check_files

    def without_comments(path):
        return [line for line in path.read_text().splitlines()
                if not line.lstrip().startswith(("#", ";", "allow_colors = [0x00]"))]
    for name in spec.check_files + ["reference.asm", "reference.txt"]:
        if (spec.dir / name).exists():
            assert without_comments(copy.dir / name) == without_comments(spec.dir / name), name
