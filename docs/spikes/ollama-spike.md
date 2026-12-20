# P0-05 Ollama hardware spike

## Environment

- Measured on 2026-12-20 using Windows build 26300, an NVIDIA GeForce RTX 3050 Ti Laptop GPU with 4,096 MiB VRAM, driver 566.07, and 15,773.1 MiB of Windows-reported physical memory.
- Ollama 0.40.25. The owner installed Ollama and pulled both models before the benchmark. Model identities were checked against the local Ollama API.

| Local model tag | Digest prefix | Quantization |
| --- | --- | --- |
| `qwen3:4b` | `359d7dd4bcda` | Q4_K_M |
| `qwen3:1.7b` | `8f68893c685c` | Q4_K_M |

## Method

```powershell
python scripts/spike_ollama.py --repeats 2
```

- Each combination of model, prompt language, and context size was measured twice in sequence. Both prompts asked for six tips on preparing for an online meeting, with a brief reason per tip. The script uses `think=false`, temperature 0, seed 42, and a 128-token generation cap.
- Each trial starts with no Ollama model loaded. `keep_alive=0` requests immediate unloading after generation. The OS file cache can persist between trials. [Ollama model residency](https://docs.ollama.com/faq#how-do-i-keep-a-model-loaded-in-memory-or-make-it-unload-immediately)
- Time to first token (TTFT) measures from the client request to the first streamed answer content and includes model loading. Tokens/s uses Ollama's generated-token count and generation duration. [Ollama chat API](https://docs.ollama.com/api/chat)
- Memory values are sampled host-wide usage read from Windows and NVIDIA-SMI. They include other system activity and represent observed peaks at a 200 ms delay between samples plus probe time. The baseline is sampled immediately before each request.

## Results

All 16 trials completed on AC power with 128 generated tokens each. VRAM baseline was 0 MiB before every trial. Latency and throughput cells show the median and the two-trial range. Peak columns show the larger observed value for each case. RAM increase is the largest within-trial rise from baseline.

| Model | Context | Prompt | TTFT, s | Tokens/s | Peak VRAM, MiB | Peak RAM, MiB | RAM increase, MiB |
| --- | ---: | --- | ---: | ---: | ---: | ---: | ---: |
| `qwen3:4b` | 2048 | TH | 7.45 (5.24–9.65) | 26.8 (25.8–27.7) | 2,315 | 12,386.9 | +1,326.8 |
| `qwen3:4b` | 2048 | EN | 4.18 (4.12–4.23) | 26.1 (23.3–28.9) | 2,315 | 12,515.8 | +1,447.1 |
| `qwen3:4b` | 4096 | TH | 3.99 (3.90–4.08) | 24.2 (23.4–25.0) | 2,329 | 12,685.1 | +1,617.5 |
| `qwen3:4b` | 4096 | EN | 4.33 (4.07–4.58) | 23.8 (23.5–24.1) | 2,329 | 12,687.9 | +1,697.5 |
| `qwen3:1.7b` | 2048 | TH | 3.13 (2.81–3.45) | 105.7 (104.9–106.5) | 1,507 | 11,860.8 | +844.1 |
| `qwen3:1.7b` | 2048 | EN | 2.42 (2.38–2.45) | 106.7 (106.5–106.9) | 1,507 | 11,831.0 | +805.5 |
| `qwen3:1.7b` | 4096 | TH | 2.40 (2.32–2.47) | 106.4 (106.0–106.7) | 1,733 | 11,851.6 | +874.1 |
| `qwen3:1.7b` | 4096 | EN | 2.66 (2.45–2.87) | 103.2 (100.9–105.5) | 1,733 | 11,854.3 | +806.8 |

## Recommendation

Use `qwen3:1.7b` with `num_ctx=2048` as the provisional default for interactive chat on this laptop. At that context it generated about four times as many tokens per second as `qwen3:4b` for both prompts, with a lower median TTFT and 808 MiB less observed VRAM. For the smaller model, 4096 used another 226 MiB of VRAM and showed no consistent speed improvement across the two languages.

Keep `qwen3:4b` at `num_ctx=4096` as a candidate for planner evaluation. Its observed peak was 2,329 MiB of VRAM with these short prompts. Response quality, structured output, long prompts, warm starts, and battery operation were outside this measurement. The first 4B trial reached 9.65 s TTFT, so the context comparison should be revisited with randomized order and more repetitions if cold latency drives a later decision.
