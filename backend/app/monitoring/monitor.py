"""Collect and share the latest host and worker observations."""

import asyncio
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from time import perf_counter, process_time
from typing import Literal

import psutil  # type: ignore[import-untyped]

from app.tools.system_status import SystemStatus, get_system_status
from app.workers.base import WorkerHealth

LOGGER = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class WorkerSignal:
    id: str
    availability: WorkerHealth
    mock: bool = False
    quota: Literal["unknown"] = "unknown"


@dataclass(frozen=True, slots=True)
class MonitorSnapshot:
    observed_at: datetime
    system: SystemStatus | None
    workers: tuple[WorkerSignal, ...]
    elapsed_seconds: float
    process_cpu_seconds: float


def _read_system() -> SystemStatus | None:
    try:
        return get_system_status()
    except (OSError, psutil.Error):
        return None


class Monitor:
    def __init__(
        self,
        interval_seconds: float,
        *,
        ollama_health: Callable[[], Awaitable[WorkerHealth]],
        dispatcher_running: Callable[[], bool],
        cloud_workers: frozenset[str] = frozenset(),
    ) -> None:
        self._interval_seconds = interval_seconds
        self._ollama_health = ollama_health
        self._dispatcher_running = dispatcher_running
        self._cloud_workers = cloud_workers
        self._latest: MonitorSnapshot | None = None
        self._ready = asyncio.Event()

    @property
    def latest(self) -> MonitorSnapshot | None:
        return self._latest

    def dispatcher_health(self) -> WorkerHealth:
        return WorkerHealth.AVAILABLE if self._dispatcher_running() else WorkerHealth.UNAVAILABLE

    def signal_is_fresh(self, snapshot: MonitorSnapshot, now: datetime) -> bool:
        age = (now - snapshot.observed_at).total_seconds()
        return 0 <= age <= 2 * self._interval_seconds + 5

    async def read(self) -> MonitorSnapshot:
        """Wait for the first observation, then return the latest complete one."""
        await self._ready.wait()
        snapshot = self._latest
        assert snapshot is not None
        return snapshot

    async def sample(self) -> MonitorSnapshot:
        start = perf_counter()
        cpu_start = process_time()
        system, ollama_health = await asyncio.gather(
            asyncio.to_thread(_read_system), self._ollama_health()
        )
        registered = self.dispatcher_health()
        snapshot = MonitorSnapshot(
            observed_at=datetime.now(UTC),
            system=system,
            workers=(
                WorkerSignal("ollama", ollama_health),
                WorkerSignal("local_tools", registered),
                WorkerSignal("mock", registered, mock=True),
                *(WorkerSignal(
                    provider,
                    WorkerHealth.DISABLED if provider not in self._cloud_workers else
                    WorkerHealth.UNKNOWN if registered == WorkerHealth.AVAILABLE else registered,
                ) for provider in ("codex", "claude")),
            ),
            elapsed_seconds=perf_counter() - start,
            process_cpu_seconds=process_time() - cpu_start,
        )
        self._latest = snapshot
        self._ready.set()
        LOGGER.debug(
            "Monitor sample wall_ms=%.2f process_cpu_ms=%.2f",
            snapshot.elapsed_seconds * 1000,
            snapshot.process_cpu_seconds * 1000,
        )
        return snapshot

    async def run(self, stop: asyncio.Event) -> None:
        while not stop.is_set():
            snapshot = await self.sample()
            delay = max(0, self._interval_seconds - snapshot.elapsed_seconds)
            try:
                await asyncio.wait_for(stop.wait(), timeout=delay)
            except TimeoutError:
                continue
