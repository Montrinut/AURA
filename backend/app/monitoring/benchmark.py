"""Measure the monitor independently of the server and dispatcher."""

import argparse
import asyncio
import json
from math import ceil
from statistics import mean, median

from app.config import OllamaSettings
from app.monitoring.gpu_slot import GpuSlot
from app.monitoring.monitor import Monitor
from app.workers.ollama import OllamaClient


async def measure(samples: int, spacing: float) -> dict[str, object]:
    client = OllamaClient(OllamaSettings(), GpuSlot())
    monitor = Monitor(
        spacing, ollama_health=client.model_health, dispatcher_running=lambda: False
    )
    try:
        await monitor.sample()  # Warm the process and local probe before timing.
        observations = []
        for _ in range(samples):
            await asyncio.sleep(spacing)
            observations.append(await monitor.sample())
    finally:
        await client.aclose()

    wall = sorted(sample.elapsed_seconds * 1000 for sample in observations)
    cpu = [sample.process_cpu_seconds * 1000 for sample in observations]
    return {
        "samples": samples,
        "spacing_seconds": spacing,
        "wall_ms_median": round(median(wall), 3),
        "wall_ms_p95": round(wall[ceil(0.95 * samples) - 1], 3),
        "process_cpu_ms_mean": round(mean(cpu), 3),
        "process_cpu_ms_total": round(sum(cpu), 3),
        "host_samples": sum(sample.system is not None for sample in observations),
        "nvidia_samples": sum(
            sample.system is not None and bool(sample.system.nvidia_gpus)
            for sample in observations
        ),
        "battery_samples": sum(
            sample.system is not None and sample.system.battery is not None
            for sample in observations
        ),
        "ollama_states": sorted(
            {
                worker.availability
                for sample in observations
                for worker in sample.workers
                if worker.id == "ollama"
            }
        ),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--samples", type=int, default=20, choices=range(1, 201), metavar="1..200"
    )
    parser.add_argument(
        "--spacing",
        type=float,
        default=0.5,
        help="Delay in seconds after each observation.",
    )
    args = parser.parse_args()
    if not 0 <= args.spacing <= 60:
        parser.error("--spacing must be between 0 and 60 seconds")
    print(json.dumps(asyncio.run(measure(args.samples, args.spacing)), indent=2))


if __name__ == "__main__":
    main()
