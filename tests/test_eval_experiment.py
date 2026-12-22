"""Experiment runner: expansion, resume and stopping, with case0 stubbed out (no model)."""

import json
import os
import re
import signal
import threading
import time
from pathlib import Path

import pytest
import yaml

from tbd.eval import case0, experiment, tasks
from tbd.eval.experiment import DefinitionError, expand
from tbd.paths import ROOT

BASE = {
    "experiment": "exp",
    "models": [{"provider": "ollama", "model": "llama3.1"},
               {"model": "qwen2.5-coder:14b", "num_ctx": 16384}],
    "facts": ["none"],
    "tasks": [{"id": "t1", "variants": ["canonical", "blue"]}],
    "modes": ["one-shot", "tool-feedback"],
    "samples": 3, "seed": 42, "temperature": 0.7, "num_ctx": 8192, "max_tokens": 4096,
    "retries": 3, "timeout": 900,
}


def defn(**changes):
    return {**BASE, **changes}


# ---------------------------------------------------------------- expansion

def test_expands_the_cartesian_product_models_outermost():
    jobs = expand(defn())
    assert len(jobs) == 2 * 1 * 2 * 2
    assert [j.job_id for j in jobs[:4]] == [
        "llama3.1-t1-canonical-none-one-shot", "llama3.1-t1-canonical-none-tool-feedback",
        "llama3.1-t1-blue-none-one-shot", "llama3.1-t1-blue-none-tool-feedback"]
    assert jobs[4].job_id == "qwen2.5-coder_14b-t1-canonical-none-one-shot"


def test_per_model_overrides_win_over_top_level_settings():
    jobs = expand(defn())
    assert jobs[0].settings["num_ctx"] == 8192
    assert jobs[4].settings["num_ctx"] == 16384
    assert jobs[4].settings["max_tokens"] == 4096
    argv = jobs[4].argv("exp", Path("/out"))
    assert argv[argv.index("--num-ctx") + 1] == "16384"
    assert argv[-4:] == ["--experiment", "exp", "--out", "/out"]


def test_idle_timeout_reaches_case0_and_its_expected_config():
    job = expand(defn(idle_timeout=240))[0]
    argv = job.argv("exp", Path("/out"))
    assert argv[argv.index("--idle-timeout") + 1] == "240"
    assert experiment.expected_config(job)["idle_timeout_s"] == 240


def test_variants_all_is_every_folder_with_a_prompt_canonical_first():
    jobs = expand(defn(tasks=[{"id": "t1", "variants": "all"}], models=["llama3.1"],
                       modes=["one-shot"]))
    on_disk = {p.parent.name for p in tasks.task_dir("t1").glob("*/prompt.txt")}
    assert {j.variant for j in jobs} == on_disk
    assert jobs[0].variant == "canonical"
    # t2 has a NOTICE.md beside its variant folders; only folders with a prompt count
    t2 = expand(defn(tasks=["t2"], models=["llama3.1"], modes=["one-shot"]))
    assert "NOTICE.md" not in {j.variant for j in t2}


def test_example_t1_baseline_is_36_jobs():
    _, jobs = experiment.load(ROOT / "experiments.d" / "t1-baseline.yaml")
    assert len(jobs) == 36
    assert {j.model for j in jobs} == {"llama3.1", "qwen2.5-coder", "qwen2.5-coder:14b"}


@pytest.mark.parametrize("changes, message", [
    ({"temperatures": [0.2, 0.7]}, "single values"),
    ({"modes": ["agentic"]}, "unknown mode"),
    ({"facts": ["some"]}, "unknown condition"),
    ({"tasks": [{"id": "t1", "variants": ["nope"]}]}, "no task spec"),
    ({"models": [{"model": "a", "provider": "vllm"}]}, "provider"),
    ({"models": [{"model": "a", "num_ctx": 1}, {"model": "a"}]}, "share the folder"),
    ({"experiment": "../up"}, "folder name"),
    ({"models": []}, "empty"),
    ({"think": "maybe"}, "case0 rejects"),
])
def test_rejects_bad_definitions(changes, message):
    with pytest.raises(DefinitionError, match=message):
        expand(defn(**changes))


def test_job_naming_matches_case0(tmp_path, monkeypatch):
    """Run case0's own main() up to the job folder, with the model and grader stubbed."""
    monkeypatch.setattr(case0, "RACER_CHECK", Path(__file__))   # any existing file
    monkeypatch.setattr(case0, "model_digest", lambda m: "sha256:x")
    monkeypatch.setattr(case0, "model_template", lambda m: "")
    monkeypatch.setattr(case0, "toolchain", lambda: {})
    monkeypatch.setattr(case0, "run_cell", lambda *a: 0)
    for job in expand(defn()):
        assert case0.main(job.argv("exp", tmp_path)) == 0
        assert (tmp_path / "exp" / "jobs" / job.job_id / "config.json").exists()
        cfg = json.loads((tmp_path / "exp" / "jobs" / job.job_id / "config.json").read_text())
        want = experiment.expected_config(job)
        assert {k: cfg[k] for k in want} == want
    assert len(list((tmp_path / "exp" / "jobs").iterdir())) == 8


# ---------------------------------------------------------------- running

def write_job(exp_dir, job_id, status, config=None, samples_done=3):
    d = exp_dir / "jobs" / job_id
    d.mkdir(parents=True)
    (d / "config.json").write_text(json.dumps(config or {}))
    if status:
        (d / "metrics.json").write_text(json.dumps(
            {"status": status, "samples_planned": 3, "samples_done": samples_done}))


class FakeCase0:
    """Stands in for subprocess_job: writes the job folder case0 would, with a status."""

    def __init__(self, exp_dir, statuses=None, on_call=None, assembles=lambda job_id: True,
                 passes=lambda job_id: False):
        self.exp_dir, self.statuses, self.on_call = exp_dir, statuses or {}, on_call
        self.assembles, self.passes = assembles, passes
        self.calls, self.labels = [], []

    def __call__(self, argv, stop, label=None):
        ns = case0.build_parser().parse_args(argv)
        job_id = experiment.job_id(ns.model, ns.task, ns.variant, ns.facts, ns.mode)
        assert not (self.exp_dir / "jobs" / job_id).exists(), "would overwrite"
        self.calls.append(job_id)
        self.labels.append(label)
        status = self.statuses.get(job_id, "completed")
        write_job(self.exp_dir, job_id, status)
        (self.exp_dir / "jobs" / job_id / "attempts.jsonl").write_text(
            json.dumps({"assemble": {"ok": False}, "grade": {"ok": False}}) + "\n"
            + json.dumps({"assemble": {"ok": self.assembles(job_id)},
                          "grade": {"ok": self.passes(job_id)}}) + "\n")
        if self.on_call:
            self.on_call(job_id)
        return 0 if status == "completed" else -2


def setup(tmp_path, **changes):
    path = tmp_path / "def.yaml"
    path.write_text(yaml.safe_dump(defn(**changes)))
    return path, tmp_path / "out", tmp_path / "out" / "exp"


def no_preflight(models):
    return None


def test_dry_run_lists_jobs_and_runs_nothing(tmp_path, capsys):
    path, out, exp_dir = setup(tmp_path)
    write_job(exp_dir, "llama3.1-t1-canonical-none-one-shot", "completed")
    fake = FakeCase0(exp_dir)
    assert experiment.main([str(path), "--dry-run", "--out", str(out)], run_job=fake,
                           preflight=lambda m: pytest.fail("dry run checked Ollama")) == 0
    text = capsys.readouterr().out
    assert "8 jobs, 7 to run" in text
    assert re.search(r"llama3.1-t1-canonical-none-one-shot +done", text)
    assert fake.calls == []
    assert not (exp_dir / "experiment.yaml").exists()


def test_runs_all_jobs_records_definition_and_prints_report(tmp_path, capsys):
    path, out, exp_dir = setup(tmp_path)
    fake = FakeCase0(exp_dir)
    assert experiment.main([str(path), "--out", str(out)], run_job=fake,
                           preflight=no_preflight) == 0
    assert len(fake.calls) == 8
    assert (exp_dir / "experiment.yaml").read_bytes() == path.read_bytes()
    listed = json.loads((exp_dir / "jobs.json").read_text())
    assert [j["job_id"] for j in listed] == fake.calls
    assert "# Grid report" in capsys.readouterr().out


def test_only_selects_by_glob_or_substring(tmp_path):
    path, out, exp_dir = setup(tmp_path)
    fake = FakeCase0(exp_dir)
    experiment.main([str(path), "--out", str(out), "--only", "llama3.1-*", "--only", "blue"],
                    run_job=fake, preflight=no_preflight)
    assert fake.calls == ["llama3.1-t1-canonical-none-one-shot",
                          "llama3.1-t1-canonical-none-tool-feedback",
                          "llama3.1-t1-blue-none-one-shot", "llama3.1-t1-blue-none-tool-feedback",
                          "qwen2.5-coder_14b-t1-blue-none-one-shot",
                          "qwen2.5-coder_14b-t1-blue-none-tool-feedback"]


def test_resume_skips_completed_jobs(tmp_path):
    path, out, exp_dir = setup(tmp_path)
    first = FakeCase0(exp_dir)
    experiment.main([str(path), "--out", str(out), "--only", "llama3.1"], run_job=first,
                    preflight=no_preflight)
    again = FakeCase0(exp_dir)
    assert experiment.main([str(path), "--out", str(out)], run_job=again,
                           preflight=no_preflight) == 0
    assert set(again.calls).isdisjoint(first.calls)
    assert len(first.calls) + len(again.calls) == 8
    assert not list(exp_dir.glob("experiment.*.yaml")), "same definition: no second copy"


def test_completed_job_with_other_settings_is_a_mismatch_not_done(tmp_path, capsys):
    path, out, exp_dir = setup(tmp_path)
    job = expand(defn())[0]
    write_job(exp_dir, job.job_id, "completed",
              {**experiment.expected_config(job), "num_ctx": 32768})
    fake = FakeCase0(exp_dir)
    assert experiment.main([str(path), "--out", str(out)], run_job=fake,
                           preflight=no_preflight) == 1
    assert job.job_id not in fake.calls and len(fake.calls) == 7
    assert "mismatch: llama3.1-t1-canonical-none-one-shot (completed with other settings: " \
           "num_ctx=32768" in capsys.readouterr().out


@pytest.mark.parametrize("status, detail", [
    ("interrupted", "interrupted, 1 of 3 samples"),
    ("failed", "failed, 1 of 3 samples"),
    ("running", "running, stale: no heartbeat"),
    (None, "no metrics.json"),
])
def test_unfinished_job_folders_are_reported_and_left_alone(tmp_path, capsys, status, detail):
    path, out, exp_dir = setup(tmp_path)
    job_id = "llama3.1-t1-blue-none-one-shot"
    write_job(exp_dir, job_id, status, samples_done=1)
    before = {p: p.read_bytes() for p in (exp_dir / "jobs" / job_id).iterdir()}
    fake = FakeCase0(exp_dir)
    assert experiment.main([str(path), "--out", str(out)], run_job=fake,
                           preflight=no_preflight) == 1
    assert job_id not in fake.calls and len(fake.calls) == 7
    assert {p: p.read_bytes() for p in (exp_dir / "jobs" / job_id).iterdir()} == before
    text = capsys.readouterr().out
    assert f"incomplete: {job_id} ({detail}" in text
    assert "can't be resumed" in text


def test_changed_definition_is_saved_beside_never_over(tmp_path):
    path, out, exp_dir = setup(tmp_path)
    experiment.main([str(path), "--out", str(out), "--only", "llama3.1-t1-canonical"],
                    run_job=FakeCase0(exp_dir), preflight=no_preflight)
    original = (exp_dir / "experiment.yaml").read_bytes()
    path.write_text(yaml.safe_dump(defn(facts=["none"], samples=3, modes=["one-shot"])))
    experiment.main([str(path), "--out", str(out)], run_job=FakeCase0(exp_dir),
                    preflight=no_preflight)
    assert (exp_dir / "experiment.yaml").read_bytes() == original
    assert len(list(exp_dir.glob("experiment.*.yaml"))) == 1
    assert len(list(exp_dir.glob("jobs.*.json"))) == 1


def test_failed_job_is_reported_and_the_next_one_runs(tmp_path, capsys):
    path, out, exp_dir = setup(tmp_path)
    first = "llama3.1-t1-canonical-none-one-shot"
    fake = FakeCase0(exp_dir, statuses={first: "failed"})
    assert experiment.main([str(path), "--out", str(out)], run_job=fake,
                           preflight=no_preflight) == 1
    assert len(fake.calls) == 8
    assert f"failed: {first} (exit -2, status failed)" in capsys.readouterr().out


def test_interrupted_job_stops_the_loop(tmp_path, capsys):
    path, out, exp_dir = setup(tmp_path)
    second = "llama3.1-t1-canonical-none-tool-feedback"
    fake = FakeCase0(exp_dir, statuses={second: "interrupted"})
    assert experiment.main([str(path), "--out", str(out)], run_job=fake,
                           preflight=no_preflight) == 130
    assert fake.calls == ["llama3.1-t1-canonical-none-one-shot", second]
    text = capsys.readouterr().out
    assert "not run: llama3.1-t1-blue-none-one-shot" in text
    assert "rerun to resume" in text


@pytest.mark.parametrize("signum", [signal.SIGTERM, signal.SIGINT])
def test_signal_during_a_job_stops_after_it(tmp_path, signum):
    path, out, exp_dir = setup(tmp_path)
    fake = FakeCase0(exp_dir, on_call=lambda job_id: os.kill(os.getpid(), signum))
    previous = signal.getsignal(signum)
    assert experiment.main([str(path), "--out", str(out)], run_job=fake,
                           preflight=no_preflight) == 130
    assert len(fake.calls) == 1
    assert signal.getsignal(signum) == previous, "handlers restored"


def test_stop_forwards_the_first_signal_to_the_running_job():
    sent = []

    class Child:
        def poll(self):
            return None

        def send_signal(self, s):
            sent.append(s)

    stop = experiment.Stop()
    stop.children = {Child(), Child()}
    stop(signal.SIGINT, None)
    stop(signal.SIGINT, None)
    assert sent == [signal.SIGINT, signal.SIGINT] and stop


def test_ollama_problem_stops_before_making_a_job_folder(tmp_path, capsys):
    path, out, exp_dir = setup(tmp_path)
    fake = FakeCase0(exp_dir)
    assert experiment.main([str(path), "--out", str(out)], run_job=fake,
                           preflight=lambda models: "not pulled in Ollama: llama3.1") == 1
    assert fake.calls == [] and not (exp_dir / "jobs").exists()
    # and mid-run: Ollama goes away after the first job
    checks = iter([None, None, "Ollama not reachable"])
    fake = FakeCase0(exp_dir)
    experiment.main([str(path), "--out", str(out)], run_job=fake,
                    preflight=lambda models: next(checks, "Ollama not reachable"))
    assert len(fake.calls) == 1


# ---------------------------------------------------------------- models fetched per job

class Models:
    """Stands in for the pod runner's PodModels: records acquire and release."""

    def __init__(self, events, problems=None, on_acquire=None):
        self.events, self.problems, self.on_acquire = events, problems or {}, on_acquire

    def acquire(self, model):
        self.events.append(("acquire", model))
        if self.on_acquire:
            self.on_acquire(model)
        return self.problems.get(model)

    def release(self, model):
        self.events.append(("release", model))


def model_of(job_id):
    return "llama3.1" if job_id.startswith("llama3.1") else "qwen2.5-coder:14b"


def check_order(events):
    """Every job's model was acquired before it and not released until after it."""
    for i, (kind, x) in enumerate(events):
        if kind == "job":
            assert ("acquire", model_of(x)) in events[:i]
            assert ("release", model_of(x)) not in events[:i]


def test_models_are_acquired_before_their_jobs_and_released_after_the_last(tmp_path):
    path, out, exp_dir = setup(tmp_path)
    events, checked = [], []
    fake = FakeCase0(exp_dir, on_call=lambda job_id: events.append(("job", job_id)))
    assert experiment.main([str(path), "--out", str(out)], run_job=fake,
                           preflight=lambda m: checked.append(m),
                           models=Models(events)) == 0
    assert checked[0] == []   # before the first job: Ollama answers, models not yet there
    check_order(events)
    releases = [e for e in events if e[0] == "release"]
    assert releases == [("release", "llama3.1"), ("release", "qwen2.5-coder:14b")]
    assert events.index(("release", "llama3.1")) < events.index(("acquire", "qwen2.5-coder:14b"))


def test_a_model_whose_jobs_are_all_done_is_not_acquired(tmp_path):
    path, out, exp_dir = setup(tmp_path)
    for job in expand(defn()):
        if job.model == "llama3.1":
            write_job(exp_dir, job.job_id, "completed")
    events = []
    assert experiment.main([str(path), "--out", str(out)], run_job=FakeCase0(exp_dir),
                           preflight=no_preflight, models=Models(events)) == 0
    assert "llama3.1" not in {m for _, m in events}


def test_in_parallel_a_model_is_released_only_after_its_last_job(tmp_path):
    path, out, exp_dir = setup(tmp_path, parallel=2, modes=["one-shot"], gate=["t1/canonical"])
    events = []

    def job(job_id):
        events.append(("job", job_id))
        time.sleep(0.05 if "canonical" in job_id else 0)

    assert experiment.main([str(path), "--out", str(out)], run_job=FakeCase0(exp_dir, on_call=job),
                           preflight=no_preflight, models=Models(events)) == 0
    check_order(events)
    assert len([e for e in events if e[0] == "job"]) == 4
    assert len([e for e in events if e[0] == "release"]) == 2


def test_a_model_that_cant_be_acquired_stops_the_definition(tmp_path, capsys):
    path, out, exp_dir = setup(tmp_path)
    events = []
    fake = FakeCase0(exp_dir)
    problem = "ollama pull qwen2.5-coder:14b failed (exit 1)"
    assert experiment.main([str(path), "--out", str(out)], run_job=fake, preflight=no_preflight,
                           models=Models(events, {"qwen2.5-coder:14b": problem})) == 1
    assert [model_of(j) for j in fake.calls] == ["llama3.1"] * 4
    assert f"not run: qwen2.5-coder_14b-t1-canonical-none-one-shot ({problem})" \
        in capsys.readouterr().out


def test_a_signal_during_acquire_starts_no_job(tmp_path, capsys):
    path, out, exp_dir = setup(tmp_path)
    fake = FakeCase0(exp_dir)
    models = Models([], on_acquire=lambda m: os.kill(os.getpid(), signal.SIGTERM))
    assert experiment.main([str(path), "--out", str(out)], run_job=fake, preflight=no_preflight,
                           models=models) == 130
    assert fake.calls == [] and not (exp_dir / "jobs").exists()
    assert "not run: llama3.1-t1-canonical-none-one-shot" in capsys.readouterr().out


# ---------------------------------------------------------------- random seeds

def test_random_seeds_reaches_case0_and_its_expected_config():
    job = expand(defn(random_seeds=10))[0]
    argv = job.argv("exp", Path("/out"))
    assert argv[argv.index("--random-seeds") + 1] == "10"
    assert experiment.expected_config(job)["random_seeds"] == 10
    assert experiment.expected_config(expand(defn())[0])["random_seeds"] is None


# ---------------------------------------------------------------- syntax fixer

def test_fix_syntax_reaches_case0_as_on_off_and_its_expected_config():
    job = expand(defn(fix_syntax=True))[0]
    argv = job.argv("exp", Path("/out"))
    assert argv[argv.index("--fix-syntax") + 1] == "on"
    assert experiment.expected_config(job)["fix_syntax"] is True
    assert experiment.expected_config(expand(defn())[0])["fix_syntax"] is False


def test_job_recorded_before_the_fixer_counts_as_fixer_off(tmp_path):
    """A config.json without fix_syntax ran without the fixer."""
    exp_dir = tmp_path / "exp"
    job = expand(defn())[0]
    old = {k: v for k, v in experiment.expected_config(job).items() if k != "fix_syntax"}
    write_job(exp_dir, job.job_id, "completed", old)
    assert experiment.job_state(job, exp_dir) == ("done", "")
    fixed = expand(defn(fix_syntax=True))[0]
    state, detail = experiment.job_state(fixed, exp_dir)
    assert state == "mismatch" and "fix_syntax=False (definition: True)" in detail


# ---------------------------------------------------------------- gate

GATED = {"tasks": [{"id": "t1", "variants": ["canonical", "blue", "split-lr"]}],
         "gate": ["t1/canonical", "t1/blue"], "models": ["llama3.1"],
         "facts": ["none", "contributed"], "modes": ["tool-feedback"]}


def test_gate_jobs_come_first_and_the_rest_wait_on_their_configuration():
    jobs = expand(defn(**GATED))
    assert [j.job_id for j in jobs] == [
        "llama3.1-t1-canonical-none-tool-feedback", "llama3.1-t1-blue-none-tool-feedback",
        "llama3.1-t1-canonical-contributed-tool-feedback",
        "llama3.1-t1-blue-contributed-tool-feedback",
        "llama3.1-t1-split-lr-none-tool-feedback",
        "llama3.1-t1-split-lr-contributed-tool-feedback"]
    assert jobs[4].after == ["llama3.1-t1-canonical-none-tool-feedback",
                             "llama3.1-t1-blue-none-tool-feedback"]
    assert all(j.gate and not j.after for j in jobs[:4])


@pytest.mark.parametrize("gate, message", [
    (["t1/pal"], "not one of"), (["t1/canonical", "t1/blue", "t1/split-lr"], "not all"),
    ([], "not all")])
def test_rejects_bad_gates(gate, message):
    with pytest.raises(DefinitionError, match=message):
        expand(defn(**{**GATED, "gate": gate}))


@pytest.mark.parametrize("parallel", [0, -1, "2", True])
def test_rejects_bad_parallel(parallel):
    with pytest.raises(DefinitionError, match="parallel"):
        expand(defn(parallel=parallel))


def test_configuration_whose_gate_jobs_never_assembled_is_gated(tmp_path, capsys):
    path, out, exp_dir = setup(tmp_path, **GATED)
    # Facts "none": nothing assembles. Facts "contributed": blue assembles once.
    fake = FakeCase0(exp_dir, assembles=lambda job_id: job_id.endswith(
        "blue-contributed-tool-feedback"))
    assert experiment.main([str(path), "--out", str(out)], run_job=fake,
                           preflight=no_preflight) == 0
    assert "llama3.1-t1-split-lr-none-tool-feedback" not in fake.calls
    assert fake.calls[-1] == "llama3.1-t1-split-lr-contributed-tool-feedback"
    assert not (exp_dir / "jobs" / "llama3.1-t1-split-lr-none-tool-feedback").exists()
    text = capsys.readouterr().out
    assert "gated: llama3.1-t1-split-lr-none-tool-feedback (no attempt of " in text


def test_gate_on_pass_needs_a_passing_attempt_not_just_one_that_assembled(tmp_path, capsys):
    path, out, exp_dir = setup(tmp_path, **GATED, gate_on="pass")
    # Everything assembles; only blue with facts "contributed" passes.
    fake = FakeCase0(exp_dir, passes=lambda job_id: job_id.endswith(
        "blue-contributed-tool-feedback"))
    assert experiment.main([str(path), "--out", str(out)], run_job=fake,
                           preflight=no_preflight) == 0
    assert "llama3.1-t1-split-lr-none-tool-feedback" not in fake.calls
    assert fake.calls[-1] == "llama3.1-t1-split-lr-contributed-tool-feedback"
    text = capsys.readouterr().out
    assert re.search(r"gated: llama3.1-t1-split-lr-none-tool-feedback \(no attempt of .* passed\)",
                     text)


def test_gate_on_defaults_to_assemble():
    jobs = expand(defn(**GATED))
    assert {j.gate_on for j in jobs if j.after} == {"assemble"}
    jobs = expand(defn(**GATED, gate_on="pass"))
    assert {j.gate_on for j in jobs if j.after} == {"pass"}


@pytest.mark.parametrize("changes, message", [
    ({**GATED, "gate_on": "passes"}, "one of assemble, pass"),
    ({"gate_on": "pass"}, "only means something with a gate")])
def test_rejects_bad_gate_on(changes, message):
    with pytest.raises(DefinitionError, match=message):
        expand(defn(**changes))


def test_gate_is_reread_from_disk_on_resume(tmp_path):
    path, out, exp_dir = setup(tmp_path, **GATED)
    experiment.main([str(path), "--out", str(out), "--only", "canonical", "--only", "blue"],
                    run_job=FakeCase0(exp_dir, assembles=lambda j: "-none-" in j),
                    preflight=no_preflight)
    again = FakeCase0(exp_dir)
    experiment.main([str(path), "--out", str(out)], run_job=again, preflight=no_preflight)
    assert again.calls == ["llama3.1-t1-split-lr-none-tool-feedback"]


def test_gate_job_that_failed_leaves_its_configuration_not_run(tmp_path, capsys):
    path, out, exp_dir = setup(tmp_path, **GATED)
    failed = "llama3.1-t1-blue-none-tool-feedback"
    fake = FakeCase0(exp_dir, statuses={failed: "failed"})
    assert experiment.main([str(path), "--out", str(out)], run_job=fake,
                           preflight=no_preflight) == 1
    assert "llama3.1-t1-split-lr-none-tool-feedback" not in fake.calls
    assert "llama3.1-t1-split-lr-contributed-tool-feedback" in fake.calls
    assert (f"not run: llama3.1-t1-split-lr-none-tool-feedback (gate job {failed} failed)"
            in capsys.readouterr().out)


def test_dry_run_marks_jobs_behind_a_gate(tmp_path, capsys):
    path, out, exp_dir = setup(tmp_path, **GATED)
    experiment.main([str(path), "--dry-run", "--out", str(out)], run_job=FakeCase0(exp_dir))
    assert re.search(r"split-lr-none-tool-feedback +run if a gate job assembles",
                     capsys.readouterr().out)


def test_dry_run_says_a_pass_gate_needs_a_pass(tmp_path, capsys):
    path, out, exp_dir = setup(tmp_path, **GATED, gate_on="pass")
    experiment.main([str(path), "--dry-run", "--out", str(out)], run_job=FakeCase0(exp_dir))
    assert re.search(r"split-lr-none-tool-feedback +run if a gate job passes",
                     capsys.readouterr().out)


# ---------------------------------------------------------------- parallel

def test_parallel_runs_jobs_side_by_side_and_labels_them(tmp_path):
    path, out, exp_dir = setup(tmp_path, parallel=3)
    lock, live, peak = threading.Lock(), [0], [0]

    def slow(job_id):
        with lock:
            live[0] += 1
            peak[0] = max(peak[0], live[0])
        time.sleep(0.05)
        with lock:
            live[0] -= 1

    fake = FakeCase0(exp_dir, on_call=slow)
    assert experiment.main([str(path), "--out", str(out)], run_job=fake,
                           preflight=no_preflight) == 0
    assert len(fake.calls) == 8 and peak[0] == 3
    assert sorted(fake.labels) == sorted(fake.calls)
    # --parallel overrides the definition
    (tmp_path / "b").mkdir()
    path2, out2, exp2 = setup(tmp_path / "b", parallel=3)
    one = FakeCase0(exp2)
    experiment.main([str(path2), "--out", str(out2), "--parallel", "1"], run_job=one,
                    preflight=no_preflight)
    assert one.labels == [None] * 8


def test_parallel_gate_holds_back_only_its_own_configuration(tmp_path):
    path, out, exp_dir = setup(tmp_path, parallel=4, **GATED)
    order = []
    fake = FakeCase0(exp_dir, on_call=order.append)
    assert experiment.main([str(path), "--out", str(out)], run_job=fake,
                           preflight=no_preflight) == 0
    assert set(order[:4]) == {j.job_id for j in expand(defn(**GATED)) if j.gate}
    assert len(order) == 6


def test_num_thread_is_compared_only_when_the_definition_sets_it():
    plain = expand(defn())[0]
    assert "num_thread" not in experiment.expected_config(plain)
    pinned = expand(defn(num_thread=4))[0]
    assert "--num-thread" in pinned.argv("exp", Path("/out"))
    assert experiment.expected_config(pinned)["num_thread"] == 4
    claude = expand(defn(num_thread=4, models=[{"provider": "anthropic",
                                                "model": "claude-opus-5-5"}]))[0]
    assert "num_thread" not in experiment.expected_config(claude)


def test_baseline_trial_jobs_are_full_run_jobs_with_the_same_settings():
    # The full run resumes past the trial's jobs only if their recorded settings
    # match (job_state), so the two definitions must agree on every shared job.
    _, trial = experiment.load(ROOT / "experiments.d" / "t1-baseline-pod-trial.yaml")
    _, full = experiment.load(ROOT / "experiments.d" / "t1-baseline-pod.yaml")
    by_id = {j.job_id: j for j in full}
    assert len(trial) == 6 and len(full) == 72
    for job in trial:
        assert job.job_id in by_id
        assert experiment.expected_config(job) == experiment.expected_config(by_id[job.job_id])


def test_a_task_entry_can_give_its_own_seed():
    """Two entries with different seeds: the same prompt can be sampled as
    separate jobs that run side by side (the demo's run server does this)."""
    defn = {"experiment": "x", "models": [{"model": "llama3.1", "seed": 7}], "facts": ["none"],
            "modes": ["one-shot"], "seed": 1,
            "tasks": [{"id": "tier1", "variants": ["canonical"], "seed": 43},
                      {"id": "tier1", "variants": ["blue"]}]}
    jobs = experiment.expand(defn)
    assert [(j.variant, j.settings["seed"]) for j in jobs] == [("canonical", 43), ("blue", 7)]
    assert "--seed 43" in " ".join(jobs[0].argv("x", Path(".")))


# ---------------------------------------------------------------- budget

PAID = {"models": [{"provider": "anthropic", "model": "claude-haiku-5-5"}],
        "tasks": [{"id": "t1", "variants": ["canonical", "blue"]}], "modes": ["one-shot"],
        "samples": 2}


def history_of(out, model, costs):
    """A saved earlier experiment in which `model` recorded these attempt costs."""
    d = out / "earlier" / "jobs" / "j"
    d.mkdir(parents=True)
    (d / "config.json").write_text(json.dumps({"model": model, "task": "t1"}))
    (d / "attempts.jsonl").write_text("".join(json.dumps({"cost_usd": c}) + "\n" for c in costs))


def test_a_paid_model_without_a_budget_is_refused(tmp_path, capsys):
    path, out, exp_dir = setup(tmp_path, **PAID)
    fake = FakeCase0(exp_dir)
    assert experiment.main([str(path), "--dry-run", "--out", str(out)], run_job=fake) == 0
    assert "would not start: paid models (claude-haiku-5-5) need a cap" in capsys.readouterr().out
    assert experiment.main([str(path), "--out", str(out)], run_job=fake,
                           preflight=no_preflight) == 1
    assert fake.calls == []
    assert "not starting: paid models" in capsys.readouterr().out


def test_an_estimate_over_the_cap_is_refused(tmp_path, capsys):
    path, out, exp_dir = setup(tmp_path, **PAID, budget_usd=1.0)
    history_of(out, "claude-haiku-5-5", [0.2, 0.4])   # $0.30 an attempt
    fake = FakeCase0(exp_dir)
    # 2 jobs x 2 samples x 1 attempt = 4 attempts x $0.30 = $1.20 > $1.00
    assert experiment.main([str(path), "--out", str(out)], run_job=fake,
                           preflight=no_preflight) == 1
    text = capsys.readouterr().out
    assert "up to 4 attempts = $1.20 (t1: 4 x $0.3000, mean of 2 on t1)" in text
    assert "not starting: the estimate ($1.20)" in text
    assert fake.calls == []
    # Raising the cap on the command line lets it start, and each job gets the cap.
    argvs = []
    fake = FakeCase0(exp_dir, on_call=lambda job_id: None)
    real = fake.__call__
    assert experiment.main([str(path), "--out", str(out), "--budget-usd", "2"],
                           run_job=lambda argv, stop, label=None: (argvs.append(argv),
                                                                   real(argv, stop, label))[1],
                           preflight=no_preflight) == 0
    assert all(a[a.index("--budget-usd") + 1] == "2.0" for a in argvs) and len(argvs) == 2


def test_a_model_with_no_history_is_not_estimated_but_still_capped(tmp_path, capsys):
    path, out, exp_dir = setup(tmp_path, **PAID, budget_usd=1.0)
    assert experiment.main([str(path), "--dry-run", "--out", str(out)]) == 0
    text = capsys.readouterr().out
    assert "no cost history: not estimated, the cap still stops it" in text
    assert "would not start" not in text


def test_no_job_starts_once_spending_reaches_the_cap(tmp_path, capsys):
    path, out, exp_dir = setup(tmp_path, **PAID, budget_usd=1.0)

    def costly(job_id):   # the first job spends the whole budget
        with open(exp_dir / "jobs" / job_id / "attempts.jsonl", "a") as f:
            f.write(json.dumps({"cost_usd": 1.5, "metered": True}) + "\n")

    fake = FakeCase0(exp_dir, on_call=costly)
    assert experiment.main([str(path), "--out", str(out)], run_job=fake,
                           preflight=no_preflight) == 1
    assert len(fake.calls) == 1
    text = capsys.readouterr().out
    assert "stopping: budget: spent $1.50 of the $1.00 cap" in text
    assert "- not run: claude-haiku-5-5-t1-blue" in text


def test_a_job_stopped_by_its_budget_stops_the_run(tmp_path, capsys):
    path, out, exp_dir = setup(tmp_path, **PAID, budget_usd=5.0)
    first = "claude-haiku-5-5-t1-canonical-none-one-shot"
    fake = FakeCase0(exp_dir, statuses={first: "stopped"})
    assert experiment.main([str(path), "--out", str(out)], run_job=fake,
                           preflight=no_preflight) == 1
    assert fake.calls == [first]
    text = capsys.readouterr().out
    assert f"- stopped: {first}" in text and "stopped at the budget" in text


def test_budget_usd_must_be_positive():
    with pytest.raises(experiment.DefinitionError, match="budget_usd"):
        experiment.expand(defn(budget_usd=0))


def test_a_task_with_no_history_is_estimated_from_the_costliest_well_measured_task(tmp_path):
    out = tmp_path / "out"
    for job, task, costs in [("a", "design1", [0.01] * 10), ("b", "t1", [0.05] * 5),
                             ("c", "design3", [9.0])]:   # too few attempts to count
        d = out / "earlier" / "jobs" / job
        d.mkdir(parents=True)
        (d / "config.json").write_text(json.dumps({"model": "claude-haiku-5-5", "task": task}))
        (d / "attempts.jsonl").write_text("".join(json.dumps({"cost_usd": c}) + "\n"
                                                  for c in costs))
    jobs = experiment.expand(defn(**{**PAID, "tasks": [{"id": "t2", "variants": ["canonical"]}]}))
    plan = experiment.cost_plan(jobs, out / "exp", 10.0)
    assert plan.estimate_usd == pytest.approx(2 * 0.05)
    assert "mean of 5 on t1" in plan.render()


def test_a_job_that_fails_after_the_budget_stopped_the_run_is_still_failed(tmp_path, capsys):
    path, out, exp_dir = setup(tmp_path, **PAID, budget_usd=5.0, parallel=2)
    first, second = ("claude-haiku-5-5-t1-canonical-none-one-shot",
                     "claude-haiku-5-5-t1-blue-none-one-shot")
    fake = FakeCase0(exp_dir, statuses={first: "stopped", second: "failed"})
    experiment.main([str(path), "--out", str(out)], run_job=fake, preflight=no_preflight)
    text = capsys.readouterr().out
    assert f"- stopped: {first}" in text and f"- failed: {second}" in text


def test_cost_metrics_skip_a_malformed_line(tmp_path):
    (tmp_path / "attempts.jsonl").write_text(
        json.dumps({"cost_usd": 0.5}) + "\n{not json\n" + json.dumps({"cost_usd": True}) + "\n")
    m = case0.cost_metrics(tmp_path, passed=1)
    assert m["cost_usd"] == 0.5 and m["cost_per_pass_usd"] == 0.5
