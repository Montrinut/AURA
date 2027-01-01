"""Adapt host observations to the pure selector and bounded chat receipts."""

import asyncio
from datetime import UTC, datetime
from typing import Literal

from pydantic import BaseModel, Field

from app.config import RoutingSettings
from app.monitoring.gpu_slot import GpuSlot
from app.monitoring.monitor import Monitor
from app.routing.router import (
    HostHeadroom,
    RankingInputs,
    ResourceDemand,
    RouteRequest,
    WorkerCandidate,
    route,
)
from app.security.policy import PolicyDecision
from app.tools.system_status import SystemStatus
from app.workers.base import WorkerHealth

_MIB = 1024**2
_NO_RESERVE = ResourceDemand(cpu_fraction=0, ram_mib=0, vram_mib=0)
# The production paths each have one compatible candidate. These neutral
# inputs do not represent measured speed, reliability, or quota.
_SINGLE_PROFILE = RankingInputs(
    capability=1, speed=0.5, reliability=0.5, quota_headroom=None
)
_CAPABILITIES = {"ollama": frozenset({"inference"}), "local_tools": frozenset({"read"})}


class RouteEvidence(BaseModel):
    worker: str = Field(max_length=48)
    status: Literal["selected", "deferred", "denied", "approval_required"]
    reasons: tuple[str, ...] = Field(max_length=8)


class ModelRouteDeferred(RuntimeError):
    def __init__(self, evidence: RouteEvidence) -> None:
        super().__init__("Local inference is deferred.")
        self.evidence = evidence


def host_headroom(system: SystemStatus | None) -> HostHeadroom:
    if system is None:
        return HostHeadroom(cpu_fraction=None, ram_mib=None, vram_mib=None)
    vram = None
    if system.nvidia_gpus and len(system.nvidia_gpus) == 1:
        gpu = system.nvidia_gpus[0]
        total, used = gpu.memory_total_mib, gpu.memory_used_mib
        if total is not None and total > 0 and used is not None and 0 <= used <= total:
            vram = total - used
    return HostHeadroom(
        cpu_fraction=1 - system.cpu_percent / 100
        if 0 <= system.cpu_percent <= 100
        else None,
        ram_mib=system.ram_available_bytes // _MIB
        if system.ram_total_bytes > 0
        and 0 <= system.ram_available_bytes <= system.ram_total_bytes
        else None,
        vram_mib=vram,
    )


def _admit(
    worker: str,
    capability: str,
    health: WorkerHealth,
    policy: PolicyDecision,
    headroom: HostHeadroom,
    demand: ResourceDemand,
    *,
    busy: bool = False,
) -> RouteEvidence:
    candidate = WorkerCandidate(
        worker_id=worker,
        capabilities=_CAPABILITIES[worker],
        is_cloud=False,
        health=health,
        policy=policy,
        demand=demand,
        free_slots=0 if busy else 1,
        ranking=_SINGLE_PROFILE,
    )
    decision = route(
        RouteRequest(
            capability=capability,
            local_only=True,
            network_online=None,
            headroom=headroom,
        ),
        (candidate,),
    )
    if decision.selected_worker is not None:
        return RouteEvidence(
            worker=worker,
            status="selected",
            reasons=(
                "Local hardware meets the inference reserves."
                if worker == "ollama"
                else "The requested read is supported by a local tool.",
            ),
        )
    return RouteEvidence(
        worker=worker,
        status="denied" if policy == PolicyDecision.DENY else "deferred",
        reasons=decision.assessments[0].reasons[:8],
    )


class LiveRouting:
    def __init__(
        self, monitor: Monitor, slot: GpuSlot, settings: RoutingSettings
    ) -> None:
        self._monitor = monitor
        self._slot = slot
        self._settings = settings

    async def model(self) -> RouteEvidence:
        observation = self._monitor.latest
        if observation is None:
            try:
                async with asyncio.timeout(5):
                    observation = await self._monitor.read()
            except TimeoutError:
                return RouteEvidence(
                    worker="ollama",
                    status="deferred",
                    reasons=("No host observation is available.",),
                )
        if not self._monitor.signal_is_fresh(observation, datetime.now(UTC)):
            return RouteEvidence(
                worker="ollama",
                status="deferred",
                reasons=("The host observation is stale.",),
            )
        system = observation.system
        battery = system.battery if system else None
        if (
            battery is not None
            and battery.power_plugged is False
            and battery.percent is not None
            and battery.percent < self._settings.local_model_min_battery_percent
        ):
            return RouteEvidence(
                worker="ollama",
                status="deferred",
                reasons=("Battery charge is below the local model limit.",),
            )
        health = next(
            (
                signal.availability
                for signal in observation.workers
                if signal.id == "ollama"
            ),
            WorkerHealth.UNKNOWN,
        )
        return _admit(
            "ollama",
            "inference",
            health,
            PolicyDecision.ALLOW,
            host_headroom(system),
            ResourceDemand(
                cpu_fraction=self._settings.local_model_min_available_cpu_percent / 100,
                ram_mib=self._settings.local_model_min_available_ram_mib,
                vram_mib=self._settings.local_model_min_free_vram_mib,
            ),
            busy=self._slot.busy,
        )

    def reads(self, policy: PolicyDecision) -> RouteEvidence:
        # These tasks can enter the dispatcher queue without an inference slot.
        return _admit(
            "local_tools",
            "read",
            self._monitor.dispatcher_health(),
            policy,
            host_headroom(None),
            _NO_RESERVE,
        )

    def approval(self, worker: str) -> RouteEvidence:
        if self._monitor.dispatcher_health() != WorkerHealth.AVAILABLE:
            return RouteEvidence(
                worker=worker, status="deferred", reasons=("The task dispatcher is unavailable.",),
            )
        return RouteEvidence(
            worker=worker, status="approval_required", reasons=("An approved scope is required by policy.",),
        )
