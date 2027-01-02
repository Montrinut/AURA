import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
RUNNER = ROOT / "evals" / "run_eval.py"


def run_eval(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(RUNNER), *args],
        cwd=ROOT,
        capture_output=True,
        encoding="utf-8",
        shell=False,
        timeout=30,
    )


@pytest.fixture(scope="module")
def report(tmp_path_factory: pytest.TempPathFactory) -> dict:
    path = tmp_path_factory.mktemp("eval-harness") / "first-report.json"
    result = run_eval("--repeat", "2", "--output", str(path))
    assert result.returncode == 0, result.stderr
    assert result.stdout == ""
    return json.loads(path.read_text(encoding="utf-8"))


def test_strategies_share_a_repeated_bilingual_corpus(report):
    assert report["dataset"]["tasks"] == 48
    assert report["dataset"]["repeat"] == 2
    assert len(report["dataset"]["sha256"]) == 64
    assert len(report["environment"]["harness_sha256"]) == 64
    assert report["environment"]["python"]
    assert report["environment"]["platform"]
    strategies = report["strategies"]
    assert set(strategies) == {"local_only", "fixed_cloud", "fixed_rules", "adaptive"}
    shared_corpus = {
        (trial["task_id"], trial["repeat"])
        for trial in report["trials"]
        if trial["strategy"] == "adaptive"
    }
    assert len(shared_corpus) == 96
    assert {task_id.rsplit("-", 1)[-1] for task_id, _ in shared_corpus} == {"th", "en"}
    for strategy, metrics in strategies.items():
        assert {
            (trial["task_id"], trial["repeat"])
            for trial in report["trials"]
            if trial["strategy"] == strategy
        } == shared_corpus
        assert metrics["assigned"] == 96
        assert sum(metrics["outcomes"].values()) == 96
        assert metrics["routing_correct"] == 96
        assert metrics["harness_trial_wall_ms"]["count"] == 96
        assert (
            metrics["harness_trial_wall_ms"]["p50"]
            <= metrics["harness_trial_wall_ms"]["p95"]
        )
    assert strategies["adaptive"]["outcomes"]["failed"] == 4
    assert strategies["fixed_cloud"]["outcomes"]["unsupported"] > 0
    assert report["conditions"]["provider_calls"] == 0
    assert report["conditions"]["actual_quota_usage"] is None
    assert report["conditions"]["live_task_latency_ms"] is None


def test_replay_distinguishes_policy_deferral_and_verification_failure(report):
    trials = {
        (trial["strategy"], trial["task_id"]): trial
        for trial in report["trials"]
        if trial["repeat"] == 1
    }
    blocked = trials["adaptive", "review-manual-cloud-en"]
    assert (blocked["worker"], blocked["outcome"]) == (None, "denied")
    assert "Task data is local-only." in blocked["exclusions"]["codex"]

    delayed = trials["fixed_cloud", "patch-limited-th"]
    assert (delayed["worker"], delayed["outcome"]) == (None, "deferred")
    assert delayed["fixture_rate_limit_observed"]
    assert not delayed["fixture_cloud_replay"]

    failed = trials["adaptive", "test-manual-local-en"]
    assert failed["routing_correct"] and failed["outcome"] == "failed"
    assert failed["first_fixture_reply_ms"] is not None

    verified = trials["adaptive", "patch-label-en"]
    assert verified["outcome"] == "verified" and verified["fixture_cloud_replay"]


def test_cli_reports_invalid_dataset_and_does_not_overwrite(tmp_path):
    broken = tmp_path / "invalid.jsonl"
    broken.write_text("{}", encoding="utf-8")
    result = run_eval("--dataset", str(broken))
    assert result.returncode == 2
    assert "Invalid benchmark row 1" in result.stderr

    existing = tmp_path / "existing.json"
    existing.write_text("keep", encoding="utf-8")
    result = run_eval("--output", str(existing))
    assert result.returncode == 2
    assert existing.read_text(encoding="utf-8") == "keep"


def test_seed_reproduces_order_and_pairs_unique_quality_examples(report):
    assert report["dataset"]["seed"] == 20270102

    def order(data):
        return [
            (trial["repeat"], trial["task_id"], trial["strategy"], trial["outcome"])
            for trial in data["trials"]
        ]

    for seed in (20270102, 12):
        result = run_eval("--repeat", "2", "--seed", str(seed))
        assert result.returncode == 0, result.stderr
        other = json.loads(result.stdout)
        assert (order(other) == order(report)) == (seed == 20270102)
        assert set(order(other)) == set(order(report))
        assert (
            other["paired_quality_vs_baseline"] == report["paired_quality_vs_baseline"]
        )
    assert report["paired_quality_vs_baseline"]["fixed_rules"] == {
        "tasks": 48,
        "adaptive_only_verified": 8,
        "baseline_only_verified": 0,
        "tied": 40,
    }


def test_host_mode_reports_equal_workloads_without_model_metrics():
    result = run_eval("--mode", "host", "--cycles", "1", "--seed", "12")
    assert result.returncode == 0, result.stderr
    data = json.loads(result.stdout)
    assert data["mode"] == "live_router_workload" and "trials" not in data
    assert data["conditions"]["provider_calls"] == 0
    assert not data["conditions"]["model_inference"]
    assert data["conditions"]["live_task_latency_ms"] is None
    assert len(data["batches"]) == 4
    for batch in data["batches"]:
        assert batch["selections"] == 48
        assert batch["workload_wall_ms"] > 0
        assert batch["routing_thread_cpu_ms"] >= 0
        assert batch["sampled_process_rss_peak_bytes"] > 0
        assert "nvidia_gpus" in batch
