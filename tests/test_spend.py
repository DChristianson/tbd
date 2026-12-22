"""tbd.eval.spend: counting an experiment's recorded spending, and estimating a run."""

import json

import pytest

from tbd.eval import spend


def _log(exp_dir, job, *records, partial=""):
    d = exp_dir / "jobs" / job
    d.mkdir(parents=True, exist_ok=True)
    with open(d / "attempts.jsonl", "a") as f:
        for r in records:
            f.write(json.dumps(r) + "\n")
        f.write(partial)


def test_metered_providers():
    assert spend.metered("anthropic")
    assert spend.metered("openai-compat", "https://openrouter.ai/api/v1")
    assert not spend.metered("openai-compat", "http://localhost:8000/v1")
    assert not spend.metered("ollama")
    assert not spend.metered("runpod")


def test_ledger_adds_up_every_job_and_reads_only_what_is_new(tmp_path):
    _log(tmp_path, "a", {"cost_usd": 0.5, "metered": True})
    _log(tmp_path, "b", {"cost_usd": 0.25, "metered": True},
         partial='{"cost_usd": 9')   # a line still being written isn't counted
    ledger = spend.Ledger(tmp_path)
    s = ledger.spent()
    assert (s.usd, s.attempts, s.unknown) == (0.75, 2, 0)
    _log(tmp_path, "b", partial='9}\n')   # the line is finished
    _log(tmp_path, "a", {"cost_usd": 1.0, "metered": True})
    s = ledger.spent()
    assert (s.usd, s.attempts) == (0.75 + 99 + 1.0, 4)


def test_a_metered_attempt_without_a_cost_is_unknown(tmp_path):
    _log(tmp_path, "a",
         {"cost_usd": None, "metered": True},
         {"cost_usd": None, "provider": "anthropic"},   # an older record: no `metered`
         {"cost_usd": None, "provider": "ollama"},
         {"cost_usd": None, "metered": False, "provider": "openai-compat"})
    assert spend.Ledger(tmp_path).spent().unknown == 2


def test_check_stops_at_the_cap_and_on_unknown_cost(tmp_path):
    _log(tmp_path, "a", {"cost_usd": 0.6, "metered": True})
    ledger = spend.Ledger(tmp_path)
    spend.check(ledger, 1.0)
    _log(tmp_path, "a", {"cost_usd": 0.6, "metered": True})
    with pytest.raises(spend.BudgetReached, match=r"spent \$1.20 of the \$1.00 cap"):
        spend.check(ledger, 1.0)
    _log(tmp_path, "b", {"cost_usd": None, "metered": True})
    with pytest.raises(spend.BudgetReached, match="recorded no cost"):
        spend.check(spend.Ledger(tmp_path), 100.0)


def test_history_is_the_mean_cost_per_attempt_of_the_named_models(tmp_path):
    for exp, job, model, task, costs in [("e1", "j1", "m", "tier1", [0.1, 0.3]),
                                         ("e2", "j2", "m", "design1", [0.2]),
                                         ("e2", "j3", "other", "tier1", [5.0])]:
        d = tmp_path / exp / "jobs" / job
        d.mkdir(parents=True)
        (d / "config.json").write_text(json.dumps({"model": model, "task": task}))
        (d / "attempts.jsonl").write_text("".join(json.dumps({"cost_usd": c}) + "\n"
                                                  for c in costs + [None]))
    h = spend.history(tmp_path, {"m"})
    assert "other" not in h
    mean, n = h["m"]["all"]
    assert n == 3 and mean == pytest.approx(0.2)
    assert h["m"]["tasks"]["tier1"] == (pytest.approx(0.2), 2)
    assert h["m"]["tasks"]["design1"] == (pytest.approx(0.2), 1)


def test_attempts_upper():
    assert spend.attempts_upper(10, "one-shot", 3) == 10
    assert spend.attempts_upper(10, "tool-feedback", 3) == 40
