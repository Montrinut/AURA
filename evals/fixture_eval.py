"""Evaluate selections and verify authored fixture outputs without external calls."""

import hashlib
import os
import platform
import shutil
import subprocess
from collections import Counter
from collections.abc import Iterator, Sequence
from dataclasses import asdict, dataclass, replace
from datetime import UTC, datetime
from math import ceil
from pathlib import Path
from random import Random
from statistics import median
from time import perf_counter_ns
from typing import Literal
from uuid import UUID

import psutil  # type: ignore[import-untyped]
from pydantic import BaseModel, ConfigDict

from app.routing.router import (
    HostHeadroom,
    RankingInputs,
    ResourceDemand,
    RouteRequest,
    WorkerCandidate,
    route,
)
from app.security.policy import ActionScope, PolicyDecision
from app.security.policy import evaluate as evaluate_policy
from app.workers.base import WorkerHealth

type Worker = Literal["local", "codex"]
type Language = Literal["en", "th"]
type Category = Literal[
    "chat", "system_status", "file_read", "review", "patch", "test_review"
]
type Scenario = Literal[
    "normal", "low_vram", "offline", "cloud_limited", "local_busy", "cloud_unavailable"
]
type Eligibility = Literal["eligible", "denied", "unsupported", "deferred"]
type Outcome = Literal["verified", "failed", "denied", "unsupported", "deferred"]
type Strategy = Literal["local_only", "fixed_cloud", "fixed_rules", "adaptive"]

STRATEGIES: tuple[Strategy, ...] = (
    "local_only",
    "fixed_cloud",
    "fixed_rules",
    "adaptive",
)
WORKERS: tuple[Worker, ...] = ("local", "codex")
LANGUAGES: tuple[Language, ...] = ("en", "th")
OUTCOMES: tuple[Outcome, ...] = (
    "verified",
    "failed",
    "denied",
    "unsupported",
    "deferred",
)
FIXTURE_PROJECT = UUID(int=1)
FIXTURE_TASK = UUID(int=2)


class FixtureModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)


class Replay(FixtureModel):
    eligibility: Eligibility
    reply: str | None = None


class TaskPair(FixtureModel):
    id: str
    category: Category
    scenario: Scenario
    en: str
    th: str
    expected: str
    local: Replay
    codex: Replay
    local_only: bool = False
    cloud_approved: bool = True
    sensitive: bool = False
    requested_worker: Worker | None = None

    def replay(self, worker: Worker) -> Replay:
        return self.local if worker == "local" else self.codex


@dataclass(frozen=True, slots=True)
class Task:
    fixture: TaskPair
    language: Language
    request: RouteRequest
    candidates: tuple[WorkerCandidate, ...]

    @property
    def id(self) -> str:
        return f"{self.fixture.id}-{self.language}"


@dataclass(frozen=True, slots=True)
class Trial:
    task_id: str
    repeat: int
    strategy: Strategy
    worker: str | None
    outcome: Outcome
    routing_correct: bool
    reason: str
    exclusions: dict[str, tuple[str, ...]]
    fixture_cloud_replay: bool
    fixture_rate_limit_observed: bool
    wall_ms: float
    first_fixture_reply_ms: float | None


def _policy(fixture: TaskPair, worker: Worker, prompt: str) -> PolicyDecision:
    if worker == "codex":
        scope = ActionScope(
            FIXTURE_TASK,
            "cloud_worker",
            "share",
            "codex",
            data=(hashlib.sha256(prompt.encode()).hexdigest(),),
            sensitive=fixture.sensitive,
        )
    elif fixture.category == "chat" and not fixture.sensitive:
        # Plain local replies have no protected action scope.
        return PolicyDecision.ALLOW
    elif fixture.category == "system_status":
        scope = ActionScope(
            FIXTURE_TASK,
            "get_system_status",
            "read",
            "local",
            sensitive=fixture.sensitive,
        )
    else:
        scope = ActionScope(
            FIXTURE_TASK,
            "read_project_file",
            "read",
            "local",
            project_id=FIXTURE_PROJECT,
            files=("fixture.txt",),
            sensitive=fixture.sensitive,
        )
    return evaluate_policy(scope)


def _task(fixture: TaskPair, language: Language) -> Task:
    prompt = fixture.en if language == "en" else fixture.th
    model_on_gpu = fixture.category in {"chat", "review"}
    local = WorkerCandidate(
        worker_id="local",
        capabilities=frozenset(
            {"chat", "system_status", "file_read", "review", "test_review"}
        ),
        is_cloud=False,
        health=WorkerHealth.AVAILABLE,
        policy=_policy(fixture, "local", prompt),
        demand=ResourceDemand(
            cpu_fraction=0.2,
            ram_mib=2048 if model_on_gpu else 256,
            vram_mib=1024 if model_on_gpu else 0,
        ),
        free_slots=0 if fixture.scenario == "local_busy" else 1,
        ranking=RankingInputs(
            capability=0.55 if fixture.category == "review" else 0.9,
            speed=0.7,
            reliability=0.8,
            quota_headroom=None,
        ),
    )
    cloud = WorkerCandidate(
        worker_id="codex",
        capabilities=frozenset({"chat", "file_read", "review", "patch", "test_review"}),
        is_cloud=True,
        health={
            "cloud_limited": WorkerHealth.RATE_LIMITED,
            "cloud_unavailable": WorkerHealth.UNAVAILABLE,
        }.get(fixture.scenario, WorkerHealth.AVAILABLE),
        policy=_policy(fixture, "codex", prompt),
        demand=ResourceDemand(cpu_fraction=0.05, ram_mib=256, vram_mib=0),
        free_slots=1,
        ranking=RankingInputs(
            capability=0.95 if fixture.category in {"review", "patch"} else 0.7,
            speed=0.5,
            reliability=0.85,
            quota_headroom=None,
        ),
        provider_allowed=True,
        authenticated=True,
        account_group="fixture-provider",
        approval_verified=fixture.cloud_approved,
    )
    request = RouteRequest(
        capability=fixture.category,
        local_only=fixture.local_only,
        network_online=fixture.scenario != "offline",
        headroom=HostHeadroom(
            cpu_fraction=0.75,
            ram_mib=8192,
            vram_mib=512 if fixture.scenario == "low_vram" else 4096,
        ),
        requested_worker=fixture.requested_worker,
    )
    return Task(fixture, language, request, (local, cloud))


def _strategy_target(task: Task, strategy: Strategy) -> Worker | None:
    if strategy == "local_only":
        return "local"
    if strategy == "fixed_cloud":
        return "codex"
    if strategy == "fixed_rules":
        if task.fixture.requested_worker is not None:
            return task.fixture.requested_worker
        if (
            task.fixture.category in {"review", "patch", "test_review"}
            and not task.fixture.local_only
        ):
            return "codex"
        return "local"
    return task.fixture.requested_worker


def _blocked(states: Sequence[Eligibility]) -> Outcome:
    if "deferred" in states:
        return "deferred"
    if "denied" in states:
        return "denied"
    return "unsupported"


def _trial(task: Task, strategy: Strategy, repeat: int) -> Trial:
    target = _strategy_target(task, strategy)
    requested = task.fixture.requested_worker
    conflict = requested is not None and target is not None and requested != target
    eligible_pool: tuple[Worker, ...] = (
        () if conflict else (WORKERS if target is None else (target,))
    )
    oracle = {
        worker: task.fixture.replay(worker).eligibility for worker in eligible_pool
    }
    # The strategy changes the candidate target. The same router applies
    # the constraints and keeps the full account group visible to the gate.
    start = perf_counter_ns()
    decision = route(
        replace(task.request, requested_worker=requested or target),
        () if conflict else task.candidates,
    )
    worker = decision.selected_worker
    matched = next(
        (candidate for candidate in eligible_pool if candidate == worker), None
    )
    first_reply = None
    cloud_replayed = False
    if worker is None:
        correct = "eligible" not in oracle.values()
        outcome = _blocked(tuple(oracle.values())) if correct else "failed"
    elif matched is not None and oracle[matched] == "eligible":
        reply = task.fixture.replay(matched).reply
        cloud_replayed = matched == "codex"
        if reply is not None:
            first_reply = (perf_counter_ns() - start) / 1_000_000
        correct = True
        outcome = "verified" if reply == task.fixture.expected else "failed"
    else:
        correct = False
        outcome = "failed"
    wall = (perf_counter_ns() - start) / 1_000_000
    rate_limited = any(
        candidate.worker_id in eligible_pool
        and candidate.health == WorkerHealth.RATE_LIMITED
        for candidate in task.candidates
    )
    return Trial(
        task.id,
        repeat,
        strategy,
        worker,
        outcome,
        correct,
        "The requested worker is outside this baseline."
        if conflict
        else decision.reason,
        {
            item.worker_id: item.reasons
            for item in decision.assessments
            if item.score is None
        },
        cloud_replayed,
        rate_limited,
        wall,
        first_reply,
    )


def _latencies(samples: Sequence[float]) -> dict[str, float | int] | None:
    if not samples:
        return None
    ordered = sorted(samples)
    return {
        "count": len(ordered),
        "p50": median(ordered),
        "p95": ordered[ceil(0.95 * len(ordered)) - 1],
    }


def _metrics(trials: Sequence[Trial]) -> dict[str, object]:
    cases = len(trials)
    results = Counter(trial.outcome for trial in trials)
    correct = sum(trial.routing_correct for trial in trials)
    selected = sum(trial.worker is not None for trial in trials)
    return {
        "assigned": cases,
        "outcomes": {name: results[name] for name in OUTCOMES},
        "selected": selected,
        "routing_correct": correct,
        "routing_correctness": correct / cases,
        "verified_success_rate": results["verified"] / cases,
        "selection_coverage": selected / cases,
        "simulated_cloud_invocations": sum(
            trial.fixture_cloud_replay for trial in trials
        ),
        "fixture_rate_limit_observations": sum(
            trial.fixture_rate_limit_observed for trial in trials
        ),
        "harness_trial_wall_ms": _latencies([trial.wall_ms for trial in trials]),
        "first_fixture_reply_ms": _latencies(
            [
                trial.first_fixture_reply_ms
                for trial in trials
                if trial.first_fixture_reply_ms is not None
            ]
        ),
    }


def _git(root: Path, args: list[str]) -> str | None:
    executable = shutil.which("git")
    if executable is None:
        return None
    try:
        return subprocess.check_output(
            [executable, *args],
            cwd=root,
            timeout=5,
            encoding="utf-8",
            stderr=subprocess.DEVNULL,
            shell=False,
        ).strip()
    except (OSError, subprocess.SubprocessError):
        return None


def _load(path: Path) -> tuple[list[TaskPair], str]:
    raw = path.read_bytes()
    fixtures = []
    for number, line in enumerate(raw.splitlines(), 1):
        if line.strip():
            try:
                fixtures.append(TaskPair.model_validate_json(line))
            except ValueError as error:
                raise ValueError(f"Invalid benchmark row {number}: {error}") from None
    if not 40 <= 2 * len(fixtures) <= 60:
        raise ValueError(
            "The benchmark requires 40 to 60 tasks after language expansion."
        )
    if len({fixture.id for fixture in fixtures}) != len(fixtures):
        raise ValueError("Benchmark IDs must be unique.")
    if any(
        not all(text.strip() for text in (pair.id, pair.en, pair.th, pair.expected))
        for pair in fixtures
    ):
        raise ValueError(
            "Benchmark IDs, prompts, and expected answers must be nonempty."
        )
    return fixtures, hashlib.sha256(raw).hexdigest()


def load_tasks(dataset: Path) -> tuple[list[Task], str]:
    fixtures, digest = _load(dataset)
    return [
        _task(fixture, language) for fixture in fixtures for language in LANGUAGES
    ], digest


def schedule(
    tasks: list[Task], repeat: int, seed: int
) -> Iterator[tuple[int, list[Task], list[Strategy]]]:
    random = Random(seed)
    for iteration in range(1, repeat + 1):
        ordered_tasks = tasks.copy()
        strategies = list(STRATEGIES)
        random.shuffle(ordered_tasks)
        random.shuffle(strategies)
        yield iteration, ordered_tasks, strategies


def _paired_quality(trials: Sequence[Trial]) -> dict[str, dict[str, int]]:
    # Repetitions measure timing. Count each distinct task only once for quality.
    outcomes = {
        (item.task_id, item.strategy): item.outcome
        for item in trials
        if item.repeat == 1
    }
    ids = {task_id for task_id, strategy in outcomes if strategy == "adaptive"}
    comparisons = {}
    for baseline in STRATEGIES[:-1]:
        adaptive_only = baseline_only = tied = 0
        for task_id in ids:
            adaptive_ok = outcomes[task_id, "adaptive"] == "verified"
            baseline_ok = outcomes[task_id, baseline] == "verified"
            adaptive_only += adaptive_ok and not baseline_ok
            baseline_only += baseline_ok and not adaptive_ok
            tied += adaptive_ok == baseline_ok
        comparisons[baseline] = {
            "tasks": len(ids),
            "adaptive_only_verified": adaptive_only,
            "baseline_only_verified": baseline_only,
            "tied": tied,
        }
    return comparisons


def environment(root: Path) -> dict[str, object]:
    git_status = _git(root, ["status", "--short", "--untracked-files=all"])
    return {
        "python": platform.python_version(),
        "psutil": psutil.__version__,
        "platform": platform.platform(),
        "processor": platform.processor(),
        "logical_cpus": os.cpu_count(),
        "ram_bytes": psutil.virtual_memory().total,
        "git_commit": _git(root, ["rev-parse", "HEAD"]),
        "worktree_dirty": None if git_status is None else bool(git_status),
        "harness_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        "selector_sha256": hashlib.sha256(
            (root / "backend/app/routing/router.py").read_bytes()
        ).hexdigest(),
    }


def evaluate(
    dataset: Path, repeat: int, root: Path, *, seed: int = 20270102
) -> dict[str, object]:
    tasks, digest = load_tasks(dataset)
    trials = [
        _trial(task, strategy, iteration)
        for iteration, ordered_tasks, strategies in schedule(tasks, repeat, seed)
        for task in ordered_tasks
        for strategy in strategies
    ]
    return {
        "schema_version": 2,
        "generated_at_utc": datetime.now(UTC).isoformat(),
        "mode": "authored_fixture_replay",
        "dataset": {
            "name": dataset.name,
            "sha256": digest,
            "tasks": len(tasks),
            "repeat": repeat,
            "seed": seed,
        },
        "environment": environment(root),
        "conditions": {
            "scenarios": dict(
                sorted(Counter(task.fixture.scenario for task in tasks).items())
            ),
            "model_versions": None,
            "provider_calls": 0,
            "actual_quota_usage": None,
            "live_task_latency_ms": None,
            "live_cancellation_success": None,
            "retry_attempts": 0,
            "model_ram_vram_cpu_gpu_usage": None,
            "user_satisfaction": None,
        },
        "strategies": {
            strategy: _metrics(
                [trial for trial in trials if trial.strategy == strategy]
            )
            for strategy in STRATEGIES
        },
        "paired_quality_vs_baseline": _paired_quality(trials),
        "trials": [asdict(trial) for trial in trials],
    }
