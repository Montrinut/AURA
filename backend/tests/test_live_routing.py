from dataclasses import replace

import pytest

from app.config import RoutingSettings
from app.monitoring import monitor
from app.monitoring.gpu_slot import GpuSlot
from app.routing.live import LiveRouting, host_headroom
from app.security.policy import PolicyDecision
from app.tools.system_status import BatteryStatus, NvidiaGpuStatus, SystemStatus
from app.workers.base import WorkerHealth

_HOST = SystemStatus(35, 16 * 1024**3, 8 * 1024**3, None)


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.mark.parametrize(
    "gpus,expected",
    [
        (None, None),
        ((NvidiaGpuStatus(0, 50, 4096, 3800),), 296),
        ((NvidiaGpuStatus(0, 50, 4096, 5000),), None),
        ((NvidiaGpuStatus(0, 50, 4096, 0), NvidiaGpuStatus(1, 50, 4096, 0)), None),
    ],
)
def test_headroom_uses_valid_single_gpu_and_measured_cpu_and_ram(gpus, expected):
    entry = host_headroom(replace(_HOST, nvidia_gpus=gpus))
    assert entry.cpu_fraction == pytest.approx(0.65)
    assert entry.ram_mib == 8192
    assert entry.vram_mib == expected


@pytest.mark.anyio
@pytest.mark.parametrize(
    "launch,dispatcher,system,vram_limit,expected",
    [
        (WorkerHealth.AVAILABLE, True, _HOST, 0, None),
        (WorkerHealth.AVAILABLE, True, _HOST, 256, "Available VRAM is unknown."),
        (
            WorkerHealth.AVAILABLE,
            True,
            replace(_HOST, cpu_percent=100),
            0,
            "Insufficient CPU headroom.",
        ),
        (
            WorkerHealth.AVAILABLE,
            True,
            replace(_HOST, battery=BatteryStatus(10, False)),
            0,
            "Battery charge is below the local model limit.",
        ),
        (
            WorkerHealth.AVAILABLE,
            True,
            replace(_HOST, battery=BatteryStatus(10, True)),
            0,
            None,
        ),
        (WorkerHealth.RATE_LIMITED, False, _HOST, 0, "Worker is rate-limited."),
    ],
)
async def test_inference_guards_and_local_admission(
    monkeypatch, launch, dispatcher, system, vram_limit, expected
):
    async def health() -> WorkerHealth:
        return launch

    monkeypatch.setattr(monitor, "get_system_status", lambda: system)
    sampler = monitor.Monitor(
        15,
        ollama_health=health,
        dispatcher_running=lambda: dispatcher,
        cloud_workers=frozenset({"codex"}),
    )
    snapshot = await sampler.sample()
    codex = next(signal for signal in snapshot.workers if signal.id == "codex")
    assert codex.availability == (
        WorkerHealth.UNKNOWN if dispatcher else WorkerHealth.UNAVAILABLE
    )
    assert codex.quota == "unknown"
    admission = LiveRouting(
        sampler, GpuSlot(), RoutingSettings(local_model_min_free_vram_mib=vram_limit)
    )
    decision = await admission.model()
    assert decision.status == ("selected" if expected is None else "deferred")
    if expected is not None:
        assert expected in decision.reasons
    assert admission.reads(PolicyDecision.ALLOW).status == (
        "selected" if dispatcher else "deferred"
    )
    assert admission.reads(PolicyDecision.DENY).status == "denied"
    assert admission.approval("codex").status == ("approval_required" if dispatcher else "deferred")
