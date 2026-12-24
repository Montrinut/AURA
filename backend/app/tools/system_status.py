"""Collect CPU, physical memory, NVIDIA GPU and battery readings."""

import csv
import os
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

import psutil  # type: ignore[import-untyped]


@dataclass(frozen=True)
class NvidiaGpuStatus:
    index: int
    utilization_percent: int | None
    memory_total_mib: int | None
    memory_used_mib: int | None


@dataclass(frozen=True)
class BatteryStatus:
    percent: float | None
    power_plugged: bool | None


@dataclass(frozen=True)
class SystemStatus:
    cpu_percent: float
    ram_total_bytes: int
    ram_available_bytes: int
    nvidia_gpus: tuple[NvidiaGpuStatus, ...] | None
    battery: BatteryStatus | None = None


def _nvidia_smi() -> Path | None:
    if sys.platform != "win32":
        return None
    for variable, directory in (
        ("SystemRoot", "System32"),
        ("ProgramFiles", "NVIDIA Corporation/NVSMI"),
    ):
        root = Path(os.environ.get(variable, ""))
        executable = root / directory / "nvidia-smi.exe"
        if root.is_absolute() and executable.is_file():
            return executable
    return None


def _counter(value: str) -> int | None:
    try:
        number = int(value)
    except ValueError:
        return None
    return number if number >= 0 else None


def _read_nvidia_gpus() -> tuple[NvidiaGpuStatus, ...] | None:
    executable = _nvidia_smi()
    if executable is None:
        return None

    environment = {
        key: os.environ[key]
        for key in ("SystemRoot", "ProgramFiles")
        if key in os.environ
    }
    try:
        result = subprocess.run(
            [
                str(executable),
                "--query-gpu=index,utilization.gpu,memory.total,memory.used",
                "--format=csv,noheader,nounits",
            ],
            cwd=executable.parent,
            env=environment,
            shell=False,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            check=True,
            timeout=3.0,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
    except (OSError, subprocess.SubprocessError):
        return None

    readings = []
    for row in csv.reader(result.stdout.splitlines()):
        if len(row) != 4:
            continue
        index, utilization, total, used = map(_counter, row)
        if index is not None:
            readings.append(NvidiaGpuStatus(index, utilization, total, used))
    return tuple(readings) or None


def _read_battery() -> BatteryStatus | None:
    # psutil omits the sensor on unsupported platforms.
    read = getattr(psutil, "sensors_battery", None)
    if read is None:
        return None
    try:
        battery = read()
    except (OSError, psutil.Error):
        return None
    if battery is None:
        return None
    percent = float(battery.percent)
    return BatteryStatus(
        percent=percent if 0 <= percent <= 100 else None,
        power_plugged=battery.power_plugged,
    )


def get_system_status() -> SystemStatus:
    memory = psutil.virtual_memory()
    return SystemStatus(
        cpu_percent=psutil.cpu_percent(interval=0.1),
        ram_total_bytes=memory.total,
        ram_available_bytes=memory.available,
        nvidia_gpus=_read_nvidia_gpus(),
        battery=_read_battery(),
    )
