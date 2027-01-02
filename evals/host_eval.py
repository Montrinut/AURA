"""Measure routing workloads on the host without running inference or project code."""

import hashlib
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path
from statistics import mean
from time import perf_counter_ns, thread_time_ns

import psutil  # type: ignore[import-untyped]
from fixture_eval import (
    STRATEGIES,
    Strategy,
    Task,
    _latencies,
    _trial,
    environment,
    load_tasks,
    schedule,
)

from app.tools.system_status import SystemStatus, get_system_status


def _workload(
    tasks: Sequence[Task], strategy: Strategy, cycles: int
) -> tuple[float, float]:
    wall = perf_counter_ns()
    cpu = thread_time_ns()
    for iteration in range(cycles):
        for task in tasks:
            _trial(task, strategy, iteration + 1)
    return (perf_counter_ns() - wall) / 1_000_000, (thread_time_ns() - cpu) / 1_000_000


def _host_metrics(samples: Sequence[SystemStatus]) -> dict[str, object]:
    loaded_bytes = [
        sample.ram_total_bytes - sample.ram_available_bytes for sample in samples
    ]
    gpu_readings = [gpu for sample in samples for gpu in (sample.nvidia_gpus or ())]
    by_gpu: dict[int, dict[str, float | int | None]] = {}
    for index in sorted({gpu.index for gpu in gpu_readings}):
        group = [gpu for gpu in gpu_readings if gpu.index == index]
        used = [gpu.memory_used_mib for gpu in group if gpu.memory_used_mib is not None]
        utilization = [
            gpu.utilization_percent
            for gpu in group
            if gpu.utilization_percent is not None
        ]
        by_gpu[index] = {
            "samples": len(group),
            "vram_used_peak_mib": max(used, default=None),
            "utilization_percent_mean": mean(utilization) if utilization else None,
        }
    return {
        "sample_count": len(samples),
        "host_ram_used_peak_bytes": max(loaded_bytes, default=None),
        "host_cpu_percent_mean": mean(sample.cpu_percent for sample in samples)
        if samples
        else None,
        "nvidia_gpus": by_gpu or None,
    }


def _measure_batch(
    executor: ThreadPoolExecutor,
    tasks: list[Task],
    strategy: Strategy,
    cycles: int,
    sample_system: Callable[[], SystemStatus],
    process: psutil.Process,
) -> dict[str, object]:
    rss = process.memory_info().rss
    samples = []
    workload = executor.submit(_workload, tasks, strategy, cycles)
    # Sample at least once. Short batches can finish during the first sample.
    while True:
        try:
            samples.append(sample_system())
        except (OSError, psutil.Error):
            break
        rss = max(rss, process.memory_info().rss)
        if workload.done():
            break
    wall, cpu = workload.result()
    return {
        "strategy": strategy,
        "selections": len(tasks) * cycles,
        "workload_wall_ms": wall,
        "routing_thread_cpu_ms": cpu,
        "sampled_process_rss_peak_bytes": max(rss, process.memory_info().rss),
        **_host_metrics(samples),
    }


def measure_host(
    dataset: Path,
    repeat: int,
    root: Path,
    *,
    seed: int,
    cycles: int,
    sample_system: Callable[[], SystemStatus] = get_system_status,
) -> dict[str, object]:
    tasks, digest = load_tasks(dataset)
    process = psutil.Process()
    batches = []
    with ThreadPoolExecutor(max_workers=1) as executor:
        for strategy in STRATEGIES:
            executor.submit(_workload, tasks, strategy, 1).result()
        for iteration, ordered_tasks, strategies in schedule(tasks, repeat, seed):
            for strategy in strategies:
                batch = _measure_batch(
                    executor, ordered_tasks, strategy, cycles, sample_system, process
                )
                batches.append({"round": iteration, **batch})
    summaries = {}
    for strategy in STRATEGIES:
        rows = [batch for batch in batches if batch["strategy"] == strategy]
        summaries[strategy] = {
            "batches": len(rows),
            "selections": len(tasks) * cycles * len(rows),
            "batch_wall_ms": _latencies(
                [float(row["workload_wall_ms"]) for row in rows]
            ),
            "routing_thread_cpu_ms": _latencies(
                [float(row["routing_thread_cpu_ms"]) for row in rows]
            ),
            "sampled_process_rss_peak_bytes": max(
                int(row["sampled_process_rss_peak_bytes"]) for row in rows
            ),
        }
    return {
        "schema_version": 2,
        "generated_at_utc": datetime.now(UTC).isoformat(),
        "mode": "live_router_workload",
        "dataset": {
            "name": dataset.name,
            "sha256": digest,
            "tasks": len(tasks),
            "rounds": repeat,
            "seed": seed,
        },
        "environment": {
            **environment(root),
            "host_harness_sha256": hashlib.sha256(
                Path(__file__).read_bytes()
            ).hexdigest(),
        },
        "conditions": {
            "cycles_per_batch": cycles,
            "provider_calls": 0,
            "model_inference": False,
            "actual_quota_usage": None,
            "live_task_latency_ms": None,
            "host_samples_are_system_wide": True,
            "process_rss_includes_sampler": True,
        },
        "strategies": summaries,
        "batches": batches,
    }
