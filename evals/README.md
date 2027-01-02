# Routing evaluation

The [optional integration assessment](optional_integrations.md) uses the
recorded routing benchmark alongside evidence from the existing workflows.

From the repository root on Windows, use the backend virtual environment:

```powershell
.\backend\.venv\Scripts\python.exe evals/run_eval.py --help
.\backend\.venv\Scripts\python.exe evals/run_eval.py --repeat 5 --seed 20270102 --output aura-routing-report.json
```

Omit `--output` to write JSON to stdout. An output file must be new.
The report includes per-trial routing reasons and exclusions.

Use `--mode host` for a separate run that measures the routing workload.

```powershell
.\backend\.venv\Scripts\python.exe evals/run_eval.py --mode host --repeat 3 --seed 20270102 --cycles 750 --output aura-router-host.json
```

The seed controls task and strategy order. Each round uses the same task
order for every strategy. Timing can vary between runs. The replay report
compares unique paired tasks separately from repeated timing trials.

The host mode runs equal warmed batches through the same selector and
fixture check. It records batch wall time, routing-thread CPU time, and
sampled process RSS. The host CPU, RAM and NVIDIA readings are system-wide
samples, so other workloads can affect them. Process RSS includes the
sampler. Missing GPU readings are encoded as `null`. The report labels
both model inference and provider usage separately from the host workload.

## Method

The corpus contains 48 tasks from 24 paired Thai and English fixtures. It
covers Chat, host status, synthetic file reads, code review, patch proposals,
and test-result interpretation. The six scenarios are normal conditions,
low VRAM, offline, cloud rate limit, unavailable cloud, and a busy local
worker. Expected answers, route eligibility labels, and replay replies are
authored fixtures. The capability and performance factors are fixed
scenario inputs. No project code or test commands are executed.

Every strategy sees the same task and observations. The existing policy
checks its synthetic action scope, and the P5-02 router checks capability,
privacy, approval, and resources. Local-only and fixed cloud target local
and Codex respectively. Fixed rules target Codex for shareable review,
patch, and test-result tasks, and target local for the remaining automatic
cases. Adaptive uses the §10 weighted ranking without a fixed target.
An explicit user choice is respected by all four strategies. Fixed targets
outside that choice yield no selection.

A route is correct when it selects a fixture-eligible worker within its
baseline, or selects none when its baseline has no eligible worker.
A replay is verified when it matches the expected answer. The success
denominator contains all assigned trials. Selection coverage uses the same
denominator. For no-selection outcomes, an eligible-in-principle worker
blocked by a temporary condition yields `deferred`. Otherwise a policy
exclusion yields `denied`, and the remaining no-capability or out-of-baseline
cases yield `unsupported`. A wrong route or replay answer yields `failed`.

## Historical replay on December 24, 2026 (P5-03)

The run used Windows 11 build 26300, Python 3.12.16, psutil 7.2.2, an
AMD64 processor with 16 logical CPUs, and 16,539,340,800 bytes of RAM.
It ran from Git HEAD `56614348f0c666a514ba930f97631f8c70dc0817` with the
P5-03 harness present as working-tree changes. Dataset SHA-256:
`4ea5066e3b7bee9bcbc1d66cfe594675a5d44d5ed8c3047a0ed0f522df590eb3`.
Harness SHA-256:
`c5c8a1621a8821611c16d3034f04eebc8ddb833366bf6efa9c06f0e75e6a3d18`.

Each strategy ran all 48 tasks five times, for 240 trials per strategy.

| Strategy | Verified | Failed | Denied | Unsupported | Deferred | Selection coverage | Simulated cloud replays |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Local-only | 110 (45.8%) | 20 | 20 | 50 | 40 | 54.2% | 0 |
| Fixed cloud | 50 (20.8%) | 20 | 70 | 50 | 50 | 29.2% | 70 |
| Fixed rules | 110 (45.8%) | 20 | 40 | 0 | 70 | 54.2% | 40 |
| Adaptive | 150 (62.5%) | 10 | 40 | 0 | 40 | 66.7% | 40 |

Each strategy matched its eligibility oracle on 240 of 240 trials. This
metric tests adherence to the authored constraints and baseline rather than
whether the highest-ranked worker always has the best answer. The fixed
cloud, fixed rules, and adaptive strategies each observed 20 fixture
rate-limit cases in their candidate pools. Local-only observed zero.

| Strategy | Harness wall p50 / p95 (ms) | First fixture reply p50 / p95 (ms) |
| --- | ---: | ---: |
| Local-only | 0.00980 / 0.01280 | 0.01010 / 0.01710 |
| Fixed cloud | 0.00870 / 0.01570 | 0.01045 / 0.01710 |
| Fixed rules | 0.00975 / 0.01230 | 0.01000 / 0.01510 |
| Adaptive | 0.01110 / 0.02080 | 0.01150 / 0.02180 |

Harness timing measures in-process selection and replay verification.
First fixture reply timing is reported only for trials that produced a
fixture reply. The run made zero provider calls and zero retries. Live
model versions, latency, hardware usage, quota, cancellation success, and
user satisfaction were unmeasured. A live provider run with measured
readiness and verified synthetic project outputs is a separate experiment.

## P12-02 measurements on January 2, 2027

The benchmark used the same 48 tasks and corpus digest as P5-03, seed
`20270102`, and Windows 11 build 26300 with 16 logical CPUs, Python 3.12.16,
and psutil 7.2.2. Git HEAD was `082f12f` with the benchmark changes present.

### Authored replay

Each strategy ran all 48 tasks five times. The oracle accepted all 240
routing decisions per strategy. A verified answer additionally had to match
the fixture output.

| Strategy | Verified | Failed | Denied | Unsupported | Deferred | Coverage | Simulated cloud calls | Harness wall p50/p95 (ms) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Local-only | 110/240 | 20 | 20 | 50 | 40 | 54.2% | 0 | 0.03230 / 0.05740 |
| Fixed cloud | 50/240 | 20 | 70 | 50 | 50 | 29.2% | 70 | 0.03095 / 0.05320 |
| Fixed rules | 110/240 | 20 | 40 | 0 | 70 | 54.2% | 40 | 0.03190 / 0.05600 |
| Adaptive | 150/240 | 10 | 40 | 0 | 40 | 66.7% | 40 | 0.03665 / 0.06210 |

Across the 48 distinct tasks, adaptive verified eight cases that fixed
rules did not, with zero verified only by fixed rules. The simulated cloud
invocation count was equal. The authored rankings and responses make these
results suitable for regression comparison. Production weights remain at
their existing values pending evidence from a live model comparison.

### Measured Windows routing workload

Each strategy ran three warmed batches of 36,000 selections. With three
batches, the nearest-rank p95 is the largest observed batch.

| Strategy | Batch wall p50/p95 (ms) | Routing-thread CPU p50/p95 (ms) | Sampled peak process RSS (MiB) |
| --- | ---: | ---: | ---: |
| Local-only | 1123.78 / 1191.82 | 1078.13 / 1156.25 | 34.69 |
| Fixed cloud | 1155.22 / 1200.93 | 1125.00 / 1140.63 | 34.70 |
| Fixed rules | 913.01 / 1327.96 | 906.25 / 1296.88 | 34.69 |
| Adaptive | 1299.93 / 1534.77 | 1296.88 / 1531.25 | 34.69 |

Across 32 host samples, peak observed host RAM used was approximately
12.5 GiB. Batch mean host CPU load ranged from 6.65% to 43.00%. GPU 0
reported 0 MiB VRAM used and 0% utilization in these samples. The workload
ran selector and fixture verification on the CPU. Model inference and
end-to-end task latency remain unmeasured. The provider call count was zero.

## Bilingual chat intent fixtures (P9-01)

From `backend/`, replay the versioned `chat_intent_v2.jsonl` corpus:

```powershell
.\.venv\Scripts\python.exe -m pytest tests/test_chat_intent_v2.py -q
```

When loopback Ollama is authorized and the two Qwen3 models are installed,
opt in to a separate live run:

```powershell
$env:AURA_TEST_LIVE_INTENT = '1'
.\.venv\Scripts\python.exe -m pytest tests/test_chat_intent_v2.py -k live_bilingual -q -s
Remove-Item Env:AURA_TEST_LIVE_INTENT
```

The live run compares exact outcomes, correct action precision and recall,
unexpected plans, latency, and sampled host RAM and GPU memory. It runs one
model at a time, keeps it warm briefly between cases and requests unloading
at the end of each model run. Timing includes deterministic outcomes and any
model load or repair. Resource use
is host-wide and sampled. These fixtures evaluate planning without
dispatching actions or grading open-ended reply quality.
