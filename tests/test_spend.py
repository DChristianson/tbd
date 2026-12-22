"""tbd.eval.spend: counting an experiment's recorded spending, and estimating a run."""

import json
import socket

import pytest
import yaml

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


def test_a_request_is_allowed_only_if_its_most_possible_cost_fits(tmp_path):
    _log(tmp_path, "a", {"cost_usd": 0.6, "metered": True})
    ledger = spend.Ledger(tmp_path)
    spend.check(ledger, 1.0, next_usd=0.4)            # 0.6 + 0.4 = the cap: fits
    with pytest.raises(spend.BudgetReached, match=r"could cost up to \$0.41"):
        spend.check(ledger, 1.0, next_usd=0.41)


def test_other_jobs_requests_in_flight_count_and_a_dead_one_does_not(tmp_path):
    (tmp_path / "jobs" / "a").mkdir(parents=True)
    (tmp_path / "jobs" / "b").mkdir(parents=True)
    spend.reserve(tmp_path / "jobs" / "a", 0.7, 600)       # this process: alive
    ledger = spend.Ledger(tmp_path)
    assert ledger.spent().in_flight == pytest.approx(0.7)
    assert ledger.spent(own=tmp_path / "jobs" / "a").in_flight == 0.0
    with pytest.raises(spend.BudgetReached, match=r"\$0.70 in flight"):
        spend.check(ledger, 1.0, next_usd=0.5, own=tmp_path / "jobs" / "b")
    dead = {"usd": 5.0, "pid": 2 ** 22 + 12345, "host": socket.gethostname()}
    (tmp_path / "jobs" / "b" / spend.INFLIGHT).write_text(json.dumps(dead))
    assert ledger.spent().in_flight == pytest.approx(0.7)
    spend.release(tmp_path / "jobs" / "a")
    assert ledger.spent().in_flight == 0.0


def test_request_ceiling_counts_the_prompt_and_every_output_token():
    price = (2.0, 10.0)   # dollars per million in / out
    msgs = [{"role": "user", "content": "x" * 3000}]
    assert spend.request_ceiling(price, msgs, 1000) == pytest.approx(
        ((1000 + spend.OVERHEAD_TOKENS) * 2.0 + 1000 * 10.0) / 1e6)


def test_prices_come_from_the_roster_then_anthropic_s_table():
    assert spend.price_for("openai-compat", "openai/gpt-6.2-sol") == (2.0, 10.0)
    assert spend.price_for("anthropic", "claude-opus-5-5") == (4.0, 20.0)
    assert spend.price_for("anthropic", "claude-unknown") is None
    assert spend.price_for("ollama", "llama3.1") is None


def test_history_is_the_mean_cost_per_sample_by_task_and_mode(tmp_path):
    for exp, job, model, task, records in [
            ("e1", "j1", "m", "tier1", [(0, 0.1), (0, 0.3), (1, 0.2)]),   # samples: 0.4, 0.2
            ("e2", "j2", "m", "design1", [(0, 0.05)]),
            ("e2", "j3", "other", "tier1", [(0, 5.0)])]:
        d = tmp_path / exp / "jobs" / job
        d.mkdir(parents=True)
        (d / "config.json").write_text(json.dumps({"model": model, "task": task,
                                                   "mode": "tool-feedback"}))
        (d / "attempts.jsonl").write_text("".join(
            json.dumps({"sample": s, "cost_usd": c}) + "\n" for s, c in records))
    h = spend.history(tmp_path, {"m"})
    assert "other" not in h
    assert h["m"][("tier1", "tool-feedback")] == (pytest.approx(0.3), 2)
    assert h["m"][("design1", "tool-feedback")] == (pytest.approx(0.05), 1)


def test_estimate_reports_likely_and_most_and_is_only_a_report(tmp_path):
    out = tmp_path / "experiments"
    d = out / "earlier" / "jobs" / "j"
    d.mkdir(parents=True)
    (d / "config.json").write_text(json.dumps({"model": "claude-haiku-5-5", "task": "tier1",
                                               "mode": "one-shot"}))
    (d / "attempts.jsonl").write_text("".join(json.dumps({"sample": s, "cost_usd": 0.01}) + "\n"
                                              for s in range(5)))
    defn = tmp_path / "d.yaml"
    defn.write_text(yaml.safe_dump({
        "experiment": "x", "models": [{"provider": "anthropic", "model": "claude-haiku-5-5"}],
        "facts": ["none"], "tasks": [{"id": "tier1", "variants": ["canonical", "blue"]}],
        "modes": ["one-shot"], "samples": 10, "max_tokens": 1000}))
    text = spend.estimate(defn, out)
    assert "claude-haiku-5-5: likely $0.20 (tier1: $0.0100 a sample, from 5)" in text
    assert "not applied to any run" in text
    assert spend.main(["estimate", str(defn), "--experiments", str(out)]) == 0


def test_attempts_upper():
    assert spend.attempts_upper(10, "one-shot", 3) == 10
    assert spend.attempts_upper(10, "tool-feedback", 3) == 40


def test_check_and_reserve_are_one_step_under_the_lock(tmp_path):
    """Two jobs side by side, each wanting a $0.60 request against a $1.00 cap:
    under the lock only one of them can reserve."""
    import threading
    for j in ("a", "b"):
        (tmp_path / "jobs" / j).mkdir(parents=True)
    results, barrier = [], threading.Barrier(2)

    def job(name):
        barrier.wait()
        try:
            with spend.locked(tmp_path):
                spend.check(spend.Ledger(tmp_path), 1.0, 0.6, own=tmp_path / "jobs" / name)
                spend.reserve(tmp_path / "jobs" / name, 0.6, 600)
            results.append("sent")
        except spend.BudgetReached:
            results.append("stopped")

    threads = [threading.Thread(target=job, args=(n,)) for n in ("a", "b")]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(results) == ["sent", "stopped"]


def test_a_paid_attempt_with_no_cost_counts_at_its_ceiling(tmp_path):
    _log(tmp_path, "a", {"cost_usd": None, "metered": True, "cost_ceiling_usd": 0.9})
    s = spend.Ledger(tmp_path).spent()
    assert (s.usd, s.unknown) == (pytest.approx(0.9), 0)


def test_an_interrupted_request_stays_counted_at_its_ceiling(tmp_path):
    job = tmp_path / "jobs" / "a"
    job.mkdir(parents=True)
    spend.abandon(job)                       # nothing in flight: nothing recorded
    assert not (job / spend.UNLOGGED).exists()
    spend.reserve(job, 1.25, 600)
    spend.abandon(job)
    assert not (job / spend.INFLIGHT).exists()
    s = spend.Ledger(tmp_path).spent()
    assert (s.usd, s.in_flight) == (pytest.approx(1.25), 0.0)


def test_a_reservation_older_than_its_request_could_take_is_ignored(tmp_path):
    job = tmp_path / "jobs" / "a"
    job.mkdir(parents=True)
    old = {"usd": 3.0, "pid": 1, "host": "another-machine", "since": "2026-01-01T00:00:00+00:00",
           "timeout_s": 600}
    (job / spend.INFLIGHT).write_text(json.dumps(old))
    assert spend.Ledger(tmp_path).spent().in_flight == 0.0
    fresh = {**old, "since": __import__("datetime").datetime.now(
        __import__("datetime").timezone.utc).isoformat()}
    (job / spend.INFLIGHT).write_text(json.dumps(fresh))
    assert spend.Ledger(tmp_path).spent().in_flight == 3.0   # another host: trusted while fresh


def _history_job(out, job, model, task, mode, costs):
    d = out / "earlier" / "jobs" / job
    d.mkdir(parents=True)
    (d / "config.json").write_text(json.dumps({"model": model, "task": task, "mode": mode}))
    (d / "attempts.jsonl").write_text("".join(json.dumps({"sample": s, "cost_usd": c}) + "\n"
                                              for s, c in enumerate(costs)))


def _definition(tmp_path, models, tasks, mode="one-shot", **settings):
    defn = tmp_path / "d.yaml"
    defn.write_text(yaml.safe_dump({"experiment": "x", "models": models, "facts": ["none"],
                                    "tasks": tasks, "modes": [mode], **settings}))
    return defn


def test_estimate_most_is_every_attempt_at_full_length(tmp_path):
    """Tool-feedback with 2 retries: 3 attempts a sample, and retry k carries k
    earlier full-length replies in its prompt."""
    from tbd.eval import facts, tasks
    defn = _definition(tmp_path, [{"provider": "anthropic", "model": "claude-haiku-5-5"}],
                       [{"id": "tier1", "variants": ["canonical"]}], mode="tool-feedback",
                       samples=4, retries=2, max_tokens=1000)
    first = facts.with_facts(tasks.load("tier1", "canonical").prompt, [])
    price = (0.1, 0.5)
    want = 4 * sum(spend.request_ceiling(
        price, [{"content": first}, {"content": "x" * (k * 1000 * spend.CHARS_PER_TOKEN)}], 1000)
        for k in range(3))
    text = spend.estimate(defn, tmp_path / "experiments")
    assert f"at most ${want:.2f}" in text
    assert want > 3 * 4 * 1000 * 0.5 / 1e6   # more than the output alone


def test_estimate_borrows_the_costliest_well_measured_task_for_a_new_one(tmp_path):
    out = tmp_path / "experiments"
    _history_job(out, "a", "claude-haiku-5-5", "design1", "one-shot", [0.01] * 10)
    _history_job(out, "b", "claude-haiku-5-5", "tier1", "one-shot", [0.05] * 5)
    _history_job(out, "c", "claude-haiku-5-5", "design3", "one-shot", [9.0])   # too few samples
    _history_job(out, "d", "claude-haiku-5-5", "tier3", "tool-feedback", [7.0] * 9)   # other mode
    defn = _definition(tmp_path, [{"provider": "anthropic", "model": "claude-haiku-5-5"}],
                       [{"id": "tier2", "variants": ["canonical"]}], samples=10)
    assert "likely $0.50 (tier1: $0.0500 a sample, from 5)" in spend.estimate(defn, out)


def test_estimate_says_when_there_is_no_history_or_no_price(tmp_path):
    defn = _definition(tmp_path, [{"provider": "anthropic", "model": "claude-haiku-5-5"},
                                  {"provider": "anthropic", "model": "claude-unpriced-9"},
                                  {"provider": "ollama", "model": "llama3.1"}],
                       [{"id": "tier1", "variants": ["canonical"]}], samples=3)
    text = spend.estimate(defn, tmp_path / "experiments")
    assert "claude-haiku-5-5: likely $0.00, plus 3 sample(s) with no history" in text
    assert "claude-unpriced-9: likely $0.00, plus 3 sample(s) with no history; " \
           "no price: a capped run won't start" in text
    assert "llama3.1: not metered" in text
