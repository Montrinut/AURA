"""Measure cold-load local Ollama chat performance on Windows."""

import argparse
import csv
import ctypes
import json
import platform
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from ctypes import wintypes
from datetime import datetime
from http.client import HTTPConnection, HTTPException
from itertools import product
from threading import Event
from time import perf_counter, sleep
from typing import Any

MODELS = ("qwen3:4b", "qwen3:1.7b")
CONTEXTS = (2048, 4096)
PROMPTS = {
    "th": "อธิบายวิธีเตรียมตัวก่อนประชุมออนไลน์เป็นข้อ ๆ จำนวนหกข้อ โดยให้เหตุผลสั้น ๆ ทุกข้อ",
    "en": "Explain how to prepare for an online meeting in six bullet points. Give a brief reason for each.",
}
OUTPUT_LIMIT = 128
SAMPLE_DELAY_S = 0.2
MIB = 1024**2


class MemoryStatus(ctypes.Structure):
    _fields_ = [
        ("length", wintypes.DWORD),
        ("memory_load", wintypes.DWORD),
        ("total_phys", ctypes.c_uint64),
        ("avail_phys", ctypes.c_uint64),
        ("total_page_file", ctypes.c_uint64),
        ("avail_page_file", ctypes.c_uint64),
        ("total_virtual", ctypes.c_uint64),
        ("avail_virtual", ctypes.c_uint64),
        ("avail_extended_virtual", ctypes.c_uint64),
    ]


class PowerStatus(ctypes.Structure):
    _fields_ = [
        ("ac_line", wintypes.BYTE),
        ("battery_flag", wintypes.BYTE),
        ("battery_percent", wintypes.BYTE),
        ("system_status_flag", wintypes.BYTE),
        ("battery_life", wintypes.DWORD),
        ("battery_full_life", wintypes.DWORD),
    ]


def memory_status() -> MemoryStatus:
    status = MemoryStatus()
    status.length = ctypes.sizeof(status)
    if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
        raise RuntimeError("Windows could not report physical memory usage")
    return status


def power_source() -> str:
    status = PowerStatus()
    if not ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(status)):
        raise RuntimeError("Windows could not report the power source")
    return {0: "battery", 1: "AC"}.get(status.ac_line, "unknown")


def gpu_query(fields: str) -> list[str]:
    result = subprocess.run(
        ["nvidia-smi.exe", f"--query-gpu={fields}", "--format=csv,noheader,nounits"],
        capture_output=True,
        text=True,
        check=True,
        shell=False,
        timeout=5,
    )
    rows = list(csv.reader(result.stdout.splitlines(), skipinitialspace=True))
    if len(rows) != 1:
        raise RuntimeError("This spike requires exactly one NVIDIA GPU")
    return rows[0]


def memory_sample() -> tuple[float, int]:
    (vram_used,) = gpu_query("memory.used")
    memory = memory_status()
    return (memory.total_phys - memory.avail_phys) / MIB, int(vram_used)


def sample_peaks(stop: Event) -> tuple[float, int, int]:
    peak_ram, peak_vram, count = 0.0, 0, 0
    while not stop.is_set():
        ram, vram = memory_sample()
        peak_ram = max(peak_ram, ram)
        peak_vram = max(peak_vram, vram)
        count += 1
        stop.wait(SAMPLE_DELAY_S)
    return peak_ram, peak_vram, count


def ollama_get(path: str) -> dict[str, Any]:
    with closing(HTTPConnection("127.0.0.1", 11434, timeout=5)) as connection:
        connection.request("GET", path)
        response = connection.getresponse()
        if response.status != 200:
            raise RuntimeError(f"Ollama {path} returned HTTP {response.status}")
        data = json.load(response)
    if not isinstance(data, dict):
        raise TypeError(f"Ollama {path} did not return a JSON object")
    return data


def wait_for_unload(model: str) -> None:
    deadline = perf_counter() + 30
    while perf_counter() < deadline:
        loaded = [item["name"] for item in ollama_get("/api/ps")["models"]]
        if not loaded:
            return
        if loaded != [model]:
            raise RuntimeError("Another Ollama model was loaded during the benchmark")
        sleep(SAMPLE_DELAY_S)
    raise RuntimeError(f"Ollama did not unload {model} after the request")


def measure_chat(model: str, language: str, context: int) -> dict[str, float | int]:
    payload = {
        "model": model,
        "messages": [{"role": "user", "content": PROMPTS[language]}],
        "think": False,
        "keep_alive": 0,
        "stream": True,
        "options": {
            "num_ctx": context,
            "num_predict": OUTPUT_LIMIT,
            "temperature": 0,
            "seed": 42,
        },
    }
    body = json.dumps(payload).encode("utf-8")
    first_content = None
    with closing(HTTPConnection("127.0.0.1", 11434, timeout=120)) as connection:
        started = perf_counter()
        connection.request("POST", "/api/chat", body, {"Content-Type": "application/json"})
        response = connection.getresponse()
        if response.status != 200:
            raise RuntimeError(f"Ollama /api/chat returned HTTP {response.status}")
        for line in response:
            received = perf_counter()
            chunk = json.loads(line)
            if "error" in chunk:
                raise RuntimeError("Ollama returned an error in the chat stream")
            message = chunk.get("message", {})
            if message.get("thinking"):
                raise RuntimeError("Ollama streamed thinking despite think=false")
            if first_content is None and message.get("content"):
                first_content = received
            if chunk.get("done") is True:
                count = chunk.get("eval_count", 0)
                duration_ns = chunk.get("eval_duration", 0)
                if first_content is None or count <= 0 or duration_ns <= 0:
                    raise RuntimeError("Ollama did not report a complete generation")
                return {
                    "ttft_s": round(first_content - started, 4),
                    "tokens_per_second": round(count * 1e9 / duration_ns, 3),
                    "generated_tokens": count,
                }
    raise RuntimeError("Ollama closed the stream before the final event")


def run_trial(model: str, language: str, context: int, repeat: int) -> dict[str, Any]:
    if ollama_get("/api/ps")["models"]:
        raise RuntimeError("Unload existing Ollama models before benchmarking")
    power_before = power_source()
    baseline_ram, baseline_vram = memory_sample()
    stop = Event()
    with ThreadPoolExecutor(max_workers=1) as executor:
        sampling = executor.submit(sample_peaks, stop)
        try:
            timing = measure_chat(model, language, context)
        finally:
            stop.set()
        peak_ram, peak_vram, samples = sampling.result()
    power_after = power_source()
    wait_for_unload(model)
    if samples == 0:
        raise RuntimeError("No memory samples were taken during generation")
    return {
        "type": "trial",
        "model": model,
        "language": language,
        "num_ctx": context,
        "repeat": repeat,
        "power_before": power_before,
        "power_after": power_after,
        "ram_baseline_mib": round(baseline_ram, 1),
        "ram_peak_mib": round(peak_ram, 1),
        "vram_baseline_mib": baseline_vram,
        "vram_peak_mib": peak_vram,
        "memory_samples": samples,
        **timing,
    }


def benchmark(repeats: int) -> None:
    version = ollama_get("/api/version")["version"]
    available = {item["name"]: item for item in ollama_get("/api/tags")["models"]}
    if missing := [model for model in MODELS if model not in available]:
        raise RuntimeError(f"Missing locally installed models: {', '.join(missing)}")
    gpu, driver, total_vram = gpu_query("name,driver_version,memory.total")
    metadata = {
        "type": "environment",
        "measured_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "windows": platform.version(),
        "ollama": version,
        "models": {
            model: {
                "digest": available[model]["digest"],
                "quantization": available[model]["details"]["quantization_level"],
            }
            for model in MODELS
        },
        "gpu": gpu,
        "driver": driver,
        "total_vram_mib": int(total_vram),
        "total_ram_mib": round(memory_status().total_phys / MIB, 1),
        "power": power_source(),
        "repeats": repeats,
        "think": False,
        "num_predict": OUTPUT_LIMIT,
        "memory_sample_delay_s": SAMPLE_DELAY_S,
    }
    print(json.dumps(metadata), flush=True)
    for repeat, model, context, language in product(
        range(1, repeats + 1), MODELS, CONTEXTS, PROMPTS
    ):
        result = run_trial(model, language, context, repeat)
        print(json.dumps(result), flush=True)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repeats", type=int, default=2, help="cold trials per case (default: 2)")
    args = parser.parse_args()
    if args.repeats < 1:
        parser.error("--repeats must be at least 1")
    if sys.platform != "win32":
        parser.error("this benchmark requires Windows and nvidia-smi")
    try:
        benchmark(args.repeats)
    except (
        OSError, HTTPException, ValueError, KeyError, RuntimeError, TypeError, subprocess.SubprocessError
    ) as exc:
        print(f"Benchmark stopped: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
