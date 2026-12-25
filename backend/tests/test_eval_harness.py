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
        timeout=15,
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
