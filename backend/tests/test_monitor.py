import asyncio
import logging
from datetime import UTC
from types import SimpleNamespace

import pytest

from app.monitoring import monitor
from app.tools import system_status
from app.tools.system_status import BatteryStatus, SystemStatus
from app.workers.base import WorkerHealth


@pytest.mark.parametrize(
    ("reading", "expected"),
    [
        (None, None),
        (SimpleNamespace(percent=75.5, power_plugged=True), BatteryStatus(75.5, True)),
        (SimpleNamespace(percent=24, power_plugged=False), BatteryStatus(24, False)),
        (SimpleNamespace(percent=255, power_plugged=None), BatteryStatus(None, None)),
    ],
)
def test_battery_distinguishes_ac_battery_and_unknown(monkeypatch, reading, expected):
    monkeypatch.setattr(
        system_status.psutil, "sensors_battery", lambda: reading, raising=False
    )
    assert system_status._read_battery() == expected


def test_failed_battery_query_leaves_other_readings_available(monkeypatch):
    def fail():
        raise OSError("Sensor unavailable")

    monkeypatch.setattr(system_status.psutil, "sensors_battery", fail, raising=False)
    monkeypatch.setattr(system_status, "_read_nvidia_gpus", lambda: None)
    observed = system_status.get_system_status()
    assert observed.battery is None
    assert observed.ram_total_bytes > 0


def test_periodic_monitor_shares_observations(monkeypatch, caplog):
    system = SystemStatus(10.0, 2048, 1024, None, BatteryStatus(55, False))
    monkeypatch.setattr(monitor, "get_system_status", lambda: system)

    async def scenario():
        calls = 0
        stop = asyncio.Event()
        second = asyncio.Event()
        release_second = asyncio.Event()

        async def health():
            nonlocal calls
            calls += 1
            if calls == 1:
                return WorkerHealth.RATE_LIMITED
            second.set()
            await release_second.wait()
            stop.set()
            return WorkerHealth.AVAILABLE

        sampler = monitor.Monitor(
            0.02, ollama_health=health, dispatcher_running=lambda: True
        )
        loop = asyncio.create_task(sampler.run(stop))
        try:
            async with asyncio.timeout(2):
                first, other = await asyncio.gather(sampler.read(), sampler.read())
                assert first is other and first.system == system
                assert first.observed_at.tzinfo is UTC
                assert first.workers[0].availability is WorkerHealth.RATE_LIMITED
                assert first.workers[2].mock
                assert first.workers[3].availability is WorkerHealth.DISABLED
                assert {worker.quota for worker in first.workers} == {"unknown"}
                await second.wait()
                assert await sampler.read() is first
                release_second.set()
                await loop
                assert calls == 2
                assert (await sampler.read()).workers[
                    0
                ].availability is WorkerHealth.AVAILABLE
        finally:
            stop.set()
            release_second.set()
            await loop

    with caplog.at_level(logging.DEBUG, logger=monitor.__name__):
        asyncio.run(scenario())
    assert sum("Monitor sample wall_ms=" in line for line in caplog.messages) == 2


def test_missing_hardware_does_not_hide_worker_availability(monkeypatch):
    def fail():
        raise OSError("Host sampler unavailable")

    async def unavailable():
        return WorkerHealth.UNAVAILABLE

    monkeypatch.setattr(monitor, "get_system_status", fail)
    sampler = monitor.Monitor(
        15, ollama_health=unavailable, dispatcher_running=lambda: False
    )
    snapshot = asyncio.run(sampler.sample())
    assert snapshot.system is None
    assert [worker.availability for worker in snapshot.workers] == [
        WorkerHealth.UNAVAILABLE,
        WorkerHealth.UNAVAILABLE,
        WorkerHealth.UNAVAILABLE,
        WorkerHealth.DISABLED,
        WorkerHealth.DISABLED,
    ]
