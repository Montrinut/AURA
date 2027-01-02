# PROGRESS

Current phase: 13
Next task: -

## Status summary

- Version 2 extends the 58/58 Phase 0–7 baseline at `6ea01cf` with 13 upgrade items in phases 8–13. The Devboard derives both counts from `TASKS.md`. The baseline audit and upstream candidate assessment are in `ARCHITECTURE.md` and ADR-036.

- Planning and shared documentation are in place (P0-00).
- Git repository initialised on `main` (P0-01). P4-07 was pushed to `Montrinut/AURA` and local HEAD and remote `main` were verified at `8853604`.
- The backend skeleton serves a liveness endpoint with a loopback-only startup command (P0-02).
- The frontend skeleton builds a single placeholder page and configures the local development proxy (P0-03).
- The read-only Windows doctor reports availability and local version information for eight tools (P0-04).
- The local Ollama hardware spike measured both Qwen3 variants on the owner's machine (P0-05).
- The owner-run CLI checklist records both CLI versions, help excerpts, sign-ins, and the owner's subscription conclusions (P0-06).
- The backend loads validated environment and TOML settings and creates its runtime directory at startup (P1-01).
- The SQLite baseline defines 12 application tables, including sessions, and the required task and SSE indexes (P1-02).
- The Windows project registry resolves existing paths against active roots by project ID (P1-03).
- The API uses console pairing, hashed SQLite sessions, and CSRF protection (P1-04).
- The task state machine defines pure transition rules for planning, approval, execution, cancellation, and crash recovery (P1-05).
- The SQLite queue persists idempotent tasks, events, and worker leases and interrupts unfinished tasks on startup (P1-06).
- The backend dispatcher runs ready mock jobs, persists mock progress and results, and handles cancellation, deadlines, and shutdown (P1-07).
- The authenticated task API creates, lists, reads, and cancels tasks and streams SQLite events with cursor-based resume (P1-08).
- The policy gate defaults to deny and checks lease, project paths, and expiring single-use approvals before a protected action. Authenticated approval review and decisions use the existing SQLite tables (P1-09).
- The internal Windows runner starts contained process trees with bounded stdout and stderr and reaps descendants on cancellation, timeout, or launcher exit (P1-10).
- Phase 1 is complete. The isolated loopback demo covers pairing, approval, persisted SSE results, and restart recovery (P1-11).
- Phase 2 has started. The local Ollama client supports async chat, NDJSON streaming, and JSON schema requests through a shared GPU slot (P2-01).
- The local planner validates model proposals against the plan schema and request catalog, checks the dependency graph, and asks for clarification when one repair fails (P2-02).
- The local tool registry exposes policy-gated system metrics and guarded project directory listings to backend callers (P2-03).
- The chat API persists idempotent turns with bounded conversation context and returns SSE-backed results for policy-authorized local tool plans (P2-04).
- Phase 2 is complete. The routing corpus covers 24 Thai and English prompts with deterministic replay through the planner and chat orchestrator (P2-05).
- The workspace exporter writes a digest-verified copy of the approved file list with a matching manifest and cleanup on exit (P3-01).
- The CLI resolver uses trusted installation directories and reports local version and sign-in health for Codex and Claude Code (P3-02).
- The Windows process runner applies one deadline to launcher startup and worker execution. Startup cancellation preserves the private stdin gate and reaps the launcher (P3-06).
- The internal Codex adapter runs read-only against a backend-approved workspace context, parses bounded JSONL, and reports normalized failures (P3-03).
- The internal Claude Code adapter restricts tools to Read, Glob, and Grep and parses bounded stream-json with normalized failures (P3-04).
- The live read-only smoke test passed for Claude Code. Codex exited successfully on two attempts but did not return the expected synthetic value (P3-05). Tailscale remains untested.
- Codex's synthetic README read produced a failed command event without output. The provider completed the turn and AURA reported success. The no-tool control returned the expected value. Codex remains disabled (P3-07).
- The Codex adapter now supplies only verified UTF-8 copies from the approved list over stdin. The live synthetic smoke test returned the expected value under the existing read-only controls (P3-08). Phase 3 is complete.

- The mobile shell provides Thai-first pairing, four navigation destinations, light and dark themes, and a same-origin TypeScript API client (P4-01).
- Chat, Tasks, Task Detail, and Approvals use the existing backend APIs. Task Detail resumes the event timeline with a cursor, and approval decisions use the exact displayed scope hash (P4-02).
- Resources and Settings show authenticated telemetry, worker status, model configuration, and registered workspace names. Unknown values and the mock worker are labelled explicitly (P4-03).
- FastAPI serves the compiled PWA and the generated service worker caches only exact public shell URLs (P4-04).
- The task creation route enforces a 128 KiB request-body cap before JSON parsing (P4-07).
- The maintenance command creates verified online snapshots and prunes expired managed files. The owner verified authenticated Chat access through Tailscale Serve on an iPhone over 4G and confirmed `/health` was unreachable with Tailscale disconnected (P4-05).
- Phase 4 is complete. Desktop and iPhone-size Playwright scenarios cover pairing, PWA submission of an approval-required mock task, approval of its scope, SSE resume, and results after reload (P4-06, P4-08).
- Phase 5 has started. The backend periodically samples hardware and battery status and shares the latest worker observations with paired dashboard clients (P5-01).
- The pure router excludes ineligible workers before deterministic scoring and returns a reason for each candidate. Unknown quota remains explicit and contributes neutrally to the rank (P5-02).
- Phase 5 is complete. The evaluation harness compares four strategies on the same bilingual fixtures and records routing, verification, coverage, and harness latency (P5-03).
- Phase 6 has started. A leased review DAG passes bounded SQLite summaries and selected project facts through the Claude and Codex fixtures (P6-01).
- Phase 6 is complete. The internal checkpoint service previews isolated edits and supports separately approved conflict-checked apply and rollback (P6-02).
- Phase 7a has started. The owner can launch the desktop helper in a foreground console and query it over authenticated local status IPC (P7-01).
- The helper can opt in to on-demand Windows UIA window, focus, and foreground-tree reads with bounded replies and fail-closed password filtering (P7-02).
- The owner can run bounded OCR on a selected PNG. Windows OCR read the English fixture and the opt-in Tesseract fallback read the Thai fixture. Internal Ollama vision is disabled by default and shares the GPU slot when enabled (P7-03).
- Phase 7 is complete. The owner can approve one toggle of a named native checkbox with a NONE/HUMAN/AI lease. Human input always takes control, every dispatch is audited first, and a paired phone can latch an emergency stop (P7-04).
- The PWA has the approved visual redesign: self-hosted Thai and Latin fonts, floating glass shell with a sliding menu lens, desktop sidebar and split task view, grouped task states with icons, unknown values as striped placeholders, and two-step dialogs for approvals and emergency stop (P4-09).
- Paired chat can preview and approve a project-scoped Terminal syntax check. The Windows worker runs on a verified copy and sends bounded diagnostics back to chat (P7-06).
- Paired chat can request an approved read-only review from an independently configured Codex or Claude Code CLI, using exact text inputs and showing the answer or provider failure (P7-07).
- Paired chat can approve opening Downloads or minimizing its uniquely identified foreground Explorer window through the opt-in Desktop Helper (P7-08).
- The Downloads workflow verifies a registered project root and the pairing page in offline Edge before consuming its one-shot Explorer approval. A verified completion enables a fresh, separately approved replay (P7-09).

## Known limitations / open questions

- Project path validation checks filesystem state at lookup time. A returned path carries no open handle across later filesystem changes.

- Qwen3 1.7B matched all 24 established routing cases after P2-07. Accuracy outside that corpus and general answer quality remain open. The Thai VRAM explanation in the live browser was imprecise. Battery performance remains untested.
- The Windows test host reported only `en-US` OCR support. Thai recognition on this host uses the explicitly enabled Tesseract fallback.
- Live vision inference and GPU residency were not measured. The loopback Ollama service was unavailable during verification and vision requests were tested with a mock transport.
- Git for Windows is not on PowerShell's PATH (works from Git Bash). Agents should call git via Git Bash or the full path; devboard falls back to `C:\Program Files\Git\cmd\git.exe`.

## Session log

### 2027-01-02 — codex — P13-01
- Changed: Pushed P12-02 and verified GitHub `main` at `ce781ee`. Reviewed owner-reported use, controlled Windows/CLI/browser evidence and the measured host budget. Recorded use cases, permission boundaries and pilot acceptance in `evals/optional_integrations.md` and ADR-047. Selected zero integrations. The closest candidate for a future owner-approved pilot is scoped desktop viewing.
- Backend regressions: From `backend`, `.venv\Scripts\python.exe -m pytest tests/test_auth.py tests/test_policy.py tests/test_paths.py tests/test_desktop_api.py tests/test_local_workflow.py tests/test_review_workflow.py tests/test_checkpoints.py tests/test_mcp.py tests/test_playwright_mcp.py tests/test_live_routing.py tests/test_monitor.py tests/test_eval_harness.py -q -ra --tb=short -W error` reported 165 passed, one skipped for Windows symbolic-link privilege, and one Playwright MCP browser-close timeout. `.venv\Scripts\python.exe -m pytest tests/test_playwright_mcp.py -k redirect_and_cross_origin -q -ra --tb=short -W error` passed the failed case on isolated rerun.
- Verification: Checked six relative documentation links and heading anchors, `git diff --check`, backend Ruff and mypy. Candidate-specific live acceptance is pending selection and owner approval of a pilot.
- Devboard: `backend/.venv/Scripts/python.exe tools/devboard/devboard.py --check` and all four `tools/devboard/test_devboard.py` tests passed. Phase 0–7 is 58/58 and Version 2 is 13/13.
- Next: Version 2 task list complete. A new pilot requires a separate owner-approved scope.

### 2027-01-02 — codex — P12-02
- Changed: Pushed P12-01 and verified GitHub `main` at `082f12f`. Added seeded schedules, unique paired comparisons, and a separate host routing workload mode to the existing evaluation harness (ADR-046).
- Replay: `backend/.venv/Scripts/python.exe evals/run_eval.py --repeat 5 --seed 20270102` used 48 tasks per round. Verified outcomes were adaptive 150/240, fixed rules 110/240, local-only 110/240, and fixed cloud 50/240. Adaptive and fixed rules each recorded 40 simulated cloud calls. The original corpus and scoring were retained.
- Host: `backend/.venv/Scripts/python.exe evals/run_eval.py --mode host --repeat 3 --seed 20270102 --cycles 750` measured 108,000 selections per strategy. Adaptive batch wall p50/p95 was 1299.93/1534.77 ms with 34.69 MiB sampled peak process RSS. Fixed rules measured 913.01/1327.96 ms with 34.69 MiB. These figures measure the selector and fixture checks. The run made zero provider calls, and model inference remained outside the measurement scope. Both runs used `--output` to write separate temporary reports. See `evals/README.md`.
- Tests: From `backend`, `.venv\Scripts\python.exe -m pytest tests/test_eval_harness.py tests/test_router.py tests/test_live_routing.py tests/test_monitor.py -q -ra --tb=short -W error` passed 58 tests. `.venv\Scripts\ruff.exe check . ../evals` and `.venv\Scripts\mypy.exe app` passed.
- Devboard: `backend/.venv/Scripts/python.exe tools/devboard/devboard.py --check` and all four `tools/devboard/test_devboard.py` tests passed. Phase 0–7 is 58/58 and Version 2 is 12/13.
- Next: P13-01, assess optional integrations after owner approval.

### 2027-01-01 — codex — P12-01
- Changed: Pushed P11-03 and verified GitHub `main` at `fe4fe4c`. Connected chat routing to host headroom, monitor freshness, Ollama readiness and the shared GPU slot. Added configurable admission reserves and persisted route receipts shown in the chat history (ADR-045).
- Evidence: Synthetic host and provider fixtures verify that insufficient resources, stale samples, a busy GPU slot, and unavailable Ollama defer inference while approved deterministic reads can still run. An explicitly selected CLI keeps its own file approval. Local-only requests reject cloud proposals before file export. The bilingual historical dataset is unchanged. The replay checks now expect an unavailable selected provider to stop before local planning.
- Backend: From `backend`, `.venv\Scripts\python.exe -m pytest tests/test_live_routing.py tests/test_router.py tests/test_monitor.py tests/test_chat.py tests/test_chat_intent_v2.py tests/test_routing_fixtures.py tests/test_config.py tests/test_auth.py -q -ra --tb=short -W error` passed 212 tests and skipped three opt-in live Ollama cases. `.venv\Scripts\ruff.exe check . ../frontend/e2e/serve_fixture.py` and `.venv\Scripts\mypy.exe app` passed. The Playwright fixture was updated for the new health preflight. Browser E2E was outside this task's verification commands.
- Frontend: From `frontend`, `npm.cmd test` passed all 35 tests and `npm.cmd run build` passed.
- Devboard: `backend/.venv/Scripts/python.exe tools/devboard/devboard.py --check` and all four `tools/devboard/test_devboard.py` tests passed. Phase 0–7 is 58/58 and Version 2 is 11/13.
- Next: P12-02, benchmark the adaptive router after owner approval.

### 2027-01-01 — codex — P11-03
- Changed: Pushed P11-02 and verified GitHub `main` at `8d5ab86`. Added paired coding workflow submission and status, independent Codex and Claude Code roles, and a local checkpoint verification stage. Migration `0006` stores task links and the frozen implementer scope (ADR-044).
- Evidence: Eleven synthetic scenarios exercise both provider orders, distinct scoped approvals, immutable input digests, no provider-output handoff, denied and cancelled stages, provider failures, source drift, a no-op proposal, and failed or denied verification. The original project stays untouched. The workflow ends at verification.
- Backend: From `backend`, `.venv\Scripts\python.exe -m pytest tests/test_chat.py tests/test_review_workflow.py tests/test_local_workflow.py tests/test_db.py tests/test_dispatcher.py tests/test_checkpoints.py tests/test_policy.py tests/test_codex.py tests/test_claude.py -q -ra --tb=short -W error` passed all 151 tests on Windows. An earlier parallel run saw one checkpoint fixture lease expire. The isolated retry and the final combined run both passed. Backend Ruff and mypy passed.
- Devboard: `backend/.venv/Scripts/python.exe tools/devboard/devboard.py --check` and all four `tools/devboard/test_devboard.py` tests passed. Phase 0–7 is 58/58 and Version 2 is 10/13.
- Next: P12-01, resource- and policy-aware routing, after owner approval.

### 2027-01-01 — codex — P11-02
- Changed: Pushed P11-01 to GitHub `main` and verified commit `baa59f2`. Retained validated CLI proposals in the existing checkpoint table, exposed the diff in paired task detail and approvals, and added three separate approved local operations for verification, apply and rollback (ADR-043).
- Evidence: A fixed, bounded verifier checks Python and JSON on a disposable copy. The PWA fixtures exercise a passing check, a Python syntax failure that blocks apply, drift after requesting apply, a fresh exact apply, and a separately approved rollback. The original stays unchanged until apply and the unrelated fixture file stays unchanged throughout. Provider proposals are synthetic. Prior results without a retained checkpoint need a new proposal.
- Backend: From `backend`, `.venv\Scripts\python.exe -m pytest tests/test_checkpoints.py tests/test_chat.py tests/test_policy.py tests/test_dispatcher.py -q -ra --tb=short -W error` passed all 86 tests. `.venv\Scripts\ruff.exe check . ../frontend/e2e/serve_fixture.py` and `.venv\Scripts\mypy.exe app` passed.
- Full backend: An earlier `.venv\Scripts\python.exe -m pytest -q -ra --tb=short -W error` reported 727 passed, 4 skipped and 3 failed. The two checkpoint API failures were caused by a deprecated SQLAlchemy call and passed after the fix in the final targeted suite. The unrelated MCP timeout passed on `.venv\Scripts\python.exe -m pytest tests/test_mcp.py -k 'fixture_failure_modes and changed-output' -q -ra --tb=short -W error`.
- Frontend: From `frontend`, `npm.cmd test` passed all 34 tests and `npm.cmd run build` passed. `.\node_modules\.bin\playwright.cmd test --grep 'PWA checkpoint' --reporter=line --output=test-results/p11-02-final` passed all four cases across desktop and iPhone-size Chromium on local loopback.
- Devboard: `backend/.venv/Scripts/python.exe tools/devboard/devboard.py --check` and all four `tools/devboard/test_devboard.py` tests passed. Phase 0–7 is 58/58 and Version 2 is 9/13.
- Next: P11-03, coordinate scoped coding workers after owner approval.

### 2026-12-31 — codex — P11-01
- Changed: Pushed P10-01 to GitHub `main` and verified commit `c40348b`. Added a distinct approval for isolated edit proposals from Codex and Claude Code. The adapters keep their read-only controls and AURA stages validated replacements on disposable copies. The task result records the diff and before/after digests (ADR-042).
- Evidence: Fixture replies from both providers changed the selected copy while the registered source and unselected files stayed byte-for-byte unchanged. The fixtures cover read-only compatibility, out-of-scope and duplicate files, hard-link metadata at staging, source drift, denied and cancelled tasks, and no-op proposals. Provider responses were simulated as required by AGENTS.md.
- Backend: From `backend`, `.venv\Scripts\python.exe -m pytest tests/test_chat.py tests/test_workspace.py tests/test_codex.py tests/test_claude.py tests/test_policy.py -q -ra --tb=short -W error` passed 116 tests and skipped one real hard-link case (Windows access denied). `.venv\Scripts\ruff.exe check .` and `.venv\Scripts\mypy.exe app` passed.
- Full backend: `.venv\Scripts\python.exe -m pytest -q -ra --tb=short -W error` ran with restricted permissions and reported 712 passed, 8 skipped and 14 failed. One failure was the new hard-link fixture setup. Replacing that setup with injected Windows link-count metadata made the targeted rerun pass. All 13 other failures reproduced on `c40348b` with restricted permissions (two Desktop Helper pipe cases, eight MCP timeout cases, two Playwright MCP cases and one hard-link listing case). Automatic approval review could not start an elevated rerun because it reached its usage limit.
- Frontend: From `frontend`, `npm.cmd test` passed 34 tests and `npm.cmd run build` passed.
- Devboard: `backend/.venv/Scripts/python.exe tools/devboard/devboard.py --check` and all four `tools/devboard/test_devboard.py` tests passed. Phase 0–7 is 58/58 and Version 2 is 8/13.
- Next: P11-02, reviewed diffs, tests, apply and rollback.

### 2026-12-31 — codex — P10-01
- Changed: Pushed P9-01 to GitHub `main` at `9004252` and verified the remote commit. Extended the existing local read worker and plan validation to execute and verify up to three dependent steps and store bounded evidence in SQLite (ADR-041).
- Evidence: Task detail and SSE expose step transitions. The PWA uses persisted start events to distinguish a failed or interrupted attempt from a later step that never started, including after reopening the task. The fixed Downloads workflow retains its existing approval and interruption handling.
- Scope: The dynamic graph uses the three existing read capabilities. The Playwright fixture runs on ephemeral IPv4 loopback with an isolated SQLite database and a controlled Downloads response. It tests desktop and iPhone-size layouts.
- Frontend: From `frontend`, `npm.cmd test` passed 33 tests and `npm.cmd run build` passed. `.\node_modules\.bin\playwright.cmd test` passed all 14 cases, including successful workflow evidence and a failed Downloads check that leaves the later project step unstarted after reload.
- Verification adjustment: Unpack SQLAlchemy rows directly to keep warnings-as-errors clean. The final `.\node_modules\.bin\playwright.cmd test --grep 'PWA shows verified workflow progress'` rerun passed all four workflow cases.
- Backend: From `backend`, `.venv\Scripts\python.exe -m pytest -q -ra --tb=short -W error` passed 719 tests and skipped four (three opt-in live Ollama cases and Windows symbolic-link privilege). The suite covers invalid graphs, policy denial, cancellation, timeout and restart with no downstream execution. Ruff (including the E2E Python fixture) and mypy passed.
- Devboard: Phase 0–7 remains 58/58 and Version 2 is 7/13. `backend/.venv/Scripts/python.exe tools/devboard/devboard.py --check` and all four Devboard tests passed.
- Next: P11-01, isolated CLI editing modes.

### 2026-12-31 — codex — P9-01
- Changed: Pushed P8-04 to GitHub `main` at `4368672` and verified the remote commit. Added bilingual scoped read planning, a bounded metric follow-up, and full-command Downloads open paraphrases using the existing approval path (ADR-040). No new dependency was needed.
- Tests: From `backend`, `.venv\Scripts\python.exe -m pytest -q -ra --tb=short -W error` passed 711 tests and skipped four (three opt-in live model cases and Windows symbolic-link privilege). Backend Ruff and mypy passed. Replayed the original routing corpus and verified the API path for a natural tool request and both Downloads paraphrases.
- Evaluation: The initial cold run on Ollama 0.40.25 scored 20/22 for both Qwen3 variants. Each selected 6/6 actions correctly, found 6/8 intended actions, and produced no unintended action. Both asked for a project when the host had already selected it. The final path binds explicit references to the selected project to the verified host selection before model planning.
- Live verification: From `backend`, with `AURA_TEST_LIVE_INTENT=1`, `.venv\Scripts\python.exe -m pytest tests/test_chat_intent_v2.py -k live_bilingual -q -s -ra --tb=short -W error` passed both model cases. Each matched 22/22 intent or tool outcomes with 8/8 action precision, 8/8 recall and zero unintended plans. Qwen3 1.7B had planner latency p50/max of 225/5363 ms, 12517 MiB sampled peak host RAM, and 1511 MiB sampled peak GPU memory. Qwen3 4B had 1546/8427 ms, 13601 MiB RAM and 2317 MiB GPU memory. The final run used a short keep-alive and unloaded the models at the end, so its latency has a different residency policy from the initial cold run.
- Scope: Live evaluation measured plan classification with synthetic context. It did not dispatch real tools or grade reply quality. Retain the Qwen3 1.7B default for this corpus and host.
- Devboard: `backend/.venv/Scripts/python.exe tools/devboard/devboard.py --check` and four Devboard tests passed. Phase 0–7 remains 58/58 and Version 2 is 6/13, with no warnings.
- Next: P10-01, validated workflow graphs.

### 2026-12-30 — codex — P8-04
- Changed: Pushed P8-03 to GitHub `main` at `4966e1a` and verified the remote commit. Added a scoped Playwright MCP fixture through the tool registry and the existing approval service. The host-owned offline request hook serves only synthetic pages (ADR-039).
- Dependencies: Installed the owner-approved frontend dev dependency `@playwright/mcp@0.0.88` and updated its lockfile. The existing Playwright test runner remains on 1.66.1. Used the installed Edge and no HTTP or MCP network listener.
- Tests: From `backend`, `.venv\Scripts\python.exe -m pytest tests/test_playwright_mcp.py -q -ra --tb=short -W error` passed 6. The live offline Edge fixture verified form input and click against current snapshot refs, blocked cross-origin navigation and a client-side redirect, refused an approval for the wrong origin and refused replay. The test checked that MCP and Edge processes exited.
- Tests: From `frontend`, `npm.cmd test` passed 33 and `npm.cmd run build` passed. `node scripts/verify-workflow-browser.mjs <edge> <temp-dir>` confirmed the existing pairing-form smoke. Backend Ruff and mypy passed.
- Scope: The partner origin is simulated and separately approved. Live website access, form submission over the network, and production chat exposure are outside this fixture.
- Regression: From `backend`, `.venv\Scripts\python.exe -m pytest -q -ra --tb=short -W error` passed 680 tests with 2 skips for Windows symbolic-link privilege and opt-in live Ollama.
- Devboard: Phase 0–7 remains 58/58 and Version 2 is 5/13. The check reported no warnings and the four Devboard tests passed.
- Next: P9-01, typed natural-language planning for Thai and English.

### 2026-12-30 — codex — P8-03
- Changed: Pushed P8-02 to GitHub `main` at `66b1a98` and verified the remote commit. Added an optional `--windows-mcp-runtime` preflight for the dedicated host checkbox handoff. ADR-038 records the handle-specific UIA adapter and native input boundary.
- Runtime: Owner-approved uv 0.14.0 installed Python 3.14.11, Windows-MCP 0.9.1, and its dependencies in an isolated temporary runtime with process-local install paths. `uv pip check` passed. The backend remains on Python 3.12.
- Tests: With `AURA_TEST_WINDOWS_MCP_PYTHON` set to the isolated interpreter, `backend\.venv\Scripts\python.exe -m pytest desktop_helper/tests -q -ra --tb=short -W error` passed 76 tests with 1 skip for optional Thai OCR data. The fixture started real stdio subprocesses, used upstream UIA to observe the native checkbox before and after one native toggle, and verified subprocess teardown. Fixture focus was controlled in the input tests. Ownership, stop, expired lease, stale geometry, stale identity, and unrelated HWND cases were checked.
- Scope: The optional reader was exercised against a disposable Win32 fixture. The stock Windows-MCP tool server and its general input tools were outside the runtime test. Host input still uses the existing one-shot Desktop Helper controller.
- Regression: From `backend`, `.venv\Scripts\python.exe -m pytest -q -ra --tb=short -W error` passed 674 tests and skipped 2 for Windows symbolic-link privilege and opt-in live Ollama. Backend and Desktop Helper Ruff, backend mypy, pip check and `git diff --check` passed. The Desktop Helper rerun also verified that CLI preflight leaves ownership at `NONE` before handoff.
- Devboard: Phase 0–7 remains 58/58 and Version 2 is 4/13. The check reported no parser warnings.
- Next: P8-04, scoped Playwright MCP adapter.

### 2026-12-30 — codex — P8-02
- Changed: Pushed P8-01 at `db34c7b` and verified GitHub `main`. Added the official MCP SDK stdio client, disabled-by-default synthetic echo, exact approval scope, strict fixture schema/result validation, and an opt-in doctor probe (ADR-037).
- Dependencies: Installed the owner-approved `mcp==2.4.1` and its dependencies in `backend/.venv`. `python -m pip check` passed. Production adapters and HTTP transport were outside this work item.
- Doctor: `.\scripts\doctor.ps1` reported `VERSION mcp 2.4.1`. `.\scripts\doctor.ps1 -McpProbe` additionally reported `STATUS mcp_fixture ready`. Claude was not resolved by the existing PATH lookup.
- Evidence: Real stdio sessions tested catalog drift, unknown or paginated discovery, altered and expired approval, stale lease, replay refusal, invalid results, timeout, and cancellation through both AnyIO and `asyncio.Task.cancel()`. The process checks verified the fixture exited.
- Tests: From `backend`, `.venv\Scripts\python.exe -m pytest -q -ra --tb=short -W error` passed 674 tests, including 15 MCP integration cases. Two existing skips cover Windows symbolic-link privilege and opt-in live Ollama. Backend Ruff and mypy passed. Updated the existing settings key assertion for the new MCP group and added explicit configuration rejection coverage before rerunning the suite.
- Devboard: `backend\.venv\Scripts\python.exe tools/devboard/devboard.py --check` reports 58/58 baseline and 3/13 upgrade, with no parser warnings. The four Devboard tests passed.
- Next: P8-03, evaluate the separately hosted Windows-MCP runtime and scoped adapter.

### 2026-12-30 — codex — P8-01 Windows acceptance
- Changed: The owner replaced the physical iPhone acceptance test with Windows verification. The paired FastAPI test now uses the real stop subprocess and Windows named pipe, the Explorer controller, and a disposable native Win32 window.
- Result: With stop paused before dispatch, no minimize message was sent and the window stayed unminimized. With stop received after the native message but before verification, the API returned `stopped_unconfirmed`, the Helper latched `HUMAN`, and both running the same ticket again and requesting a fresh preview were refused. Releasing verification confirmed the first minimize and the fixture observed exactly one native message.
- Tests: From `backend`, `.venv\Scripts\python.exe -m pytest tests/test_desktop_api.py -q -ra --tb=short -W error` passed 17 tests. Backend Ruff and mypy passed. `backend\.venv\Scripts\python.exe -m pytest desktop_helper/tests -q -ra --tb=short -W error` passed 69 tests with 1 skip for optional Thai OCR data.
- Tests: The full backend `.venv\Scripts\python.exe -m pytest -q -ra --tb=short -W error` run passed 655 with 2 skips for Windows symbolic-link privilege and opt-in live Ollama.
- Scope: The paired HTTP exchange ran in-process on Windows. No phone, Tailnet, or local HTTP listener was used in this acceptance run.
- Devboard: Phase 0–7 58/58, Version 2 2/13, with no blocked tasks or parser warnings.
- Next: P8-02, official MCP Python client integration.

### 2026-12-30 — codex — P8-01
- Changed: Pushed P8-00 to GitHub `main` at `a8d1ebd` and verified the remote commit. Added two paired API integration tests that run the real stop client over the Windows named pipe to a fixture Desktop Helper controller.
- Tests: From `backend`, `.venv\Scripts\python.exe -m pytest -q -ra --tb=short -W error` passed 655 tests and skipped 2 (Windows symbolic-link privilege and opt-in live Ollama). `.venv\Scripts\ruff.exe check .` and `.venv\Scripts\mypy.exe app` passed.
- Tests: `backend\.venv\Scripts\python.exe -m pytest desktop_helper/tests -q -ra --tb=short -W error` passed 69 tests and skipped 1 (optional Thai OCR data). From `frontend`, `npm.cmd run build` passed and `.\node_modules\.bin\playwright.cmd test --project=iphone-size` passed 5 PWA regressions with an isolated loopback fixture.
- Result: Stop before dispatch revoked ownership and prevented the fixture action. Stop after fixture dispatch latched `HUMAN`, returned `stopped_unconfirmed`, and refused another run and a fresh preview. The action callback was simulated. The Desktop Helper suite separately exercised a disposable native window.
- Devboard: Phase 0–7 remains 58/58. Version 2 has 1/13 complete. P8-01 is blocked pending the owner-assisted physical iPhone check. Tailscale Serve was not started for this run.
- Next: Resume P8-01 when the owner can press Emergency Stop from the physical iPhone. Use a disposable Windows fixture, observe the in-flight response and verify that the next action is refused.

### 2026-12-30 — codex — P8-00
- Changed: Audited the Phase 0–7 source and documentation, mapped Version 2 U00–U12 into `TASKS.md`, and split the Devboard summary and validation output by roadmap scope.
- Tests: From `backend`, `.venv\Scripts\python.exe -m pytest -q -ra --tb=short -W error` passed 653 tests with 2 skips (Windows symbolic-link privilege and opt-in live Ollama). `.venv\Scripts\ruff.exe check .` and `.venv\Scripts\mypy.exe app` passed.
- Tests: `backend\.venv\Scripts\python.exe -m pytest desktop_helper/tests -q -ra --tb=short -W error` passed 69 with 1 skip (optional Thai OCR data). From `frontend`, `npm.cmd test` passed 33 and `npm.cmd run build` passed. `node scripts/verify-workflow-browser.mjs <edge> <temp-dir>` reported `pairing_form_visible` in offline Edge.
- Doctor: `.\scripts\doctor.ps1` reported Python 3.12.10, Node 26.15.1, Git 2.56.1, NVIDIA-SMI 566.07 and Tailscale 1.106.6. Ollama and Codex were detected. Claude was not resolved by the doctor's current PATH lookup. This check does not exercise provider sign-in or connectivity.
- Routing replay: `backend\.venv\Scripts\python.exe evals/run_eval.py --repeat 5` matched the eligibility oracle on 240/240 trials per strategy. Verified outcomes were 110 local-only, 50 fixed-cloud, 110 fixed-rules and 150 adaptive. Adaptive harness p50/p95 was 0.0112/0.0136 ms in the sampled run. Provider calls were zero.
- Devboard: `backend\.venv\Scripts\python.exe tools/devboard/devboard.py --check` reported 58/58 baseline, 1/13 upgrade, 14 phases and no warnings. `backend\.venv\Scripts\python.exe -m pytest tools/devboard/test_devboard.py -q -W error` passed 4 tests. `backend\.venv\Scripts\ruff.exe check tools/devboard --config backend/pyproject.toml` passed. Offline Edge rendered both summary counters and all 14 phase rows with the actual status payload.
- Historical live evidence: P0-05 measured Qwen3 1.7B at 2.42–3.13 s median first-token latency by language and 1,507 MiB observed peak VRAM at 2048 context. P2-07 recorded 24/24 live routing matches after its fixes. The CLI spikes recorded read-only synthetic runs. These runs were not repeated in this audit. A physical iPhone stop during an active helper action remains open in P8-01. Browser E2E with a loopback server, live providers and live model/resource measurements were outside this run.
- Sources: Version 2 proposal, existing repository docs and upstream releases. No integration package was installed. Windows-MCP v0.9.1 declares Python >=3.14, which needs an isolated runtime evaluation against AURA's Python 3.12 baseline.
- Next: P8-01 verifies the emergency stop and ownership path. P8-02 is ready independently for fake-server MCP client integration.

### 2026-12-28 — codex — P7-09
- Changed: Pushed P7-08 to GitHub `main` at `88b47b3` and verified the remote commit. Added the fixed Downloads workflow with intermediate checkpoints, durable step events, approval-gated Explorer dispatch, and a versioned replay receipt after verified success (ADR-035).
- Tests: Backend `python -m pytest -q -ra --tb=short -W error` passed 653 and skipped 2 (Windows symbolic-link privilege and opt-in Ollama evaluation). Ruff and mypy passed. Frontend `npm.cmd test` passed 33 and `npm.cmd run build` passed.
- Smoke: An in-process paired API run used a temporary database, the actual registered AURA repository and actual offline Edge. It verified the project listing and pairing form, then called the simulated Explorer action once and recorded the reusable workflow. The owner's Explorer was not operated.
- Devboard: `python tools/devboard/devboard.py --check` reported 58 of 58 tasks done with no warnings.
- Next: All planned tasks are complete. P7-09 commit pending owner approval.

### 2026-12-28 — codex — P7-08
- Changed: Pushed P7-07 to GitHub `main` at `b6dd95b` and verified the remote commit. Added the exact action and target approval, one-shot Explorer IPC ticket, native verification and localized chat result for opening or minimizing Downloads (ADR-034).
- Tests: Backend `python -m pytest -q -ra --tb=short -W error` passed 647 and skipped 2. Desktop Helper `python -m pytest desktop_helper/tests -q -ra --tb=short -W error` passed 69 and skipped the optional Thai OCR fixture. Backend Ruff and mypy and Ruff for changed helper files passed. Frontend `npm.cmd test` passed 32 and `npm.cmd run build` passed.
- Verification: Real Windows named-pipe tests passed outside the Codex sandbox. The native minimize check used a synthetic Windows window. Launch and Shell discovery for opening Downloads used fixtures. Emergency stop, human input, changed target, expiry, denial, and cancellation were covered. Live actions against the owner's Explorer and Playwright were not run.
- Devboard: `python tools/devboard/devboard.py --check` reported 57 of 58 tasks done with no warnings.
- Next: P7-09 after owner approval. P7-08 commit pending owner approval.

### 2026-12-28 — codex — P7-07
- Changed: Pushed P7-06 to GitHub `main` at `c0c7942` and verified the remote commit. Added provider and project selection, explicit file lists, expiring per-task approval, digest-verified stdin delivery over the cloud lease, and bounded CLI results in chat (ADR-033).
- Tests: Backend `python -m pytest -q -ra --tb=short -W error` passed 641 and skipped 2 (Windows symbolic-link privilege and opt-in Ollama evaluation). Ruff and mypy passed. Frontend `npm.cmd test` passed 31 and `npm.cmd run build` passed.
- Verification: Eight paired-chat fixture cases checked the two real adapter code paths with stubbed runners, including approval and hash mismatch, cancel for both providers, denial, changed source, authentication failure, rate limit and success. Provider network calls and Playwright were not run for this task.
- Devboard: `python tools/devboard/devboard.py --check` reported 56 of 58 tasks done with no warnings.
- Next: P7-08 after owner approval. P7-07 commit pending owner approval.

### 2026-12-28 — codex — P7-06
- Changed: Added the fixed Python syntax check from chat, including exact argv and workspace preview, task approval, source digest validation, Job Object timeout and cancellation, and bounded chat output (ADR-032). P7-05 was committed and pushed to GitHub `main` at `d1424f6`.
- Tests: Backend `python -m pytest -q -ra --tb=short -W error` passed 631 and skipped 2 (Windows symlink privilege and opt-in Ollama evaluation). The first sandboxed run failed at the existing Windows hard-link fixture. The suite passed outside the sandbox. Ruff and mypy passed. Frontend `npm.cmd test` passed 30 and `npm.cmd run build` passed.
- Smoke: A paired in-process HTTP run with a temporary database and the actual AURA project waited for approval, checked 88 Python files with zero syntax failures, and cleaned up the workspace. The frontend result renderer was tested in Vitest.
- Devboard: `python tools/devboard/devboard.py --check` reported 55 of 58 tasks done with no warnings.
- Next: P7-07 after owner approval. P7-06 commit pending owner approval.

### 2026-12-26 — codex — P7-05
- Changed: Recorded the desktop, Terminal, CLI worker, and workflow follow-ups in TASKS.md. Added an opt-in Downloads read to the existing paired chat, leased tool registry, and authenticated helper pipe (ADR-031). The result card shows known Explorer button and menu labels without traversing the file list.
- Tests: On Windows, backend `python -m pytest -q -ra --tb=short -W error` passed 623 tests and skipped 2. Desktop helper pytest passed 57 tests. Frontend `npm test` passed 29, `npm run build` passed, and Playwright passed 10/10. Ruff and mypy passed for the affected Python code.
- Live browser: A paired Chromium chat against a temporary AURA server requested the real Downloads window through the opt-in Desktop Helper and rendered System, Minimize, Maximize, and Close. The test used an isolated database.
- Devboard: `python tools/devboard/devboard.py --check` reported 54 of 58 tasks done with no warnings.
- Next: P7-06 (scoped Terminal tasks), pending owner approval.

### 2026-12-26 — codex — P2-08
- Changed: Recognize Thai hardware shorthand, including ASCII metric names adjacent to Thai text, and common follow-up prefixes. Capability questions describe the available read-only catalog.
- Tests: `python -m pytest -q -ra --tb=short -W error` passed 620 backend tests with 2 skips. Ruff and mypy passed. Qwen3 1.7B matched 24/24 live routing fixtures. Chromium on an isolated AURA instance displayed CPU meters for both reported messages, returned an informational capability reply, and kept the CPU definition in chat.
- Next: Owner retries on the restarted local instance. Commit pending owner approval.

### 2026-12-25 — codex — P2-07
- Changed: Added deterministic routing for explicit status and project-list reads, with catalog validation and the existing policy gate. General conversation uses a text-only schema and the existing bounded context. Added regression tests for context, injected model action fields, ambiguous scope, and unavailable named workers (ADR-030).
- Live routing: `AURA_TEST_LIVE_ROUTING=1 python -m pytest tests/test_routing_fixtures.py -k live_ollama_routing -q -s -W error` on Qwen3 1.7B and Ollama 0.40.25 reported 9/24 exact matches before and 24/24 after. Thai improved from 4/12 to 12/12 and English from 5/12 to 12/12. The dataset and exact-match criteria were kept.
- Browser: Four independent live cases matched the expected behavior and history survived reload. In the iPhone-size browser the model acknowledged and recalled `BLUE MANGO`, expanded RAM correctly in Thai, and attempted a VRAM follow-up. None of the conversational turns queued a task. The VRAM explanation was imprecise.
- Tests: The full backend suite (`python -m pytest -q -ra --tb=short -W error`) passed 614 tests and skipped 2 (Windows symlink privilege and opt-in live evaluation). Ruff and mypy passed. Frontend Vitest passed 28 tests, the production build passed, and Playwright passed 10 tests on desktop and iPhone-size.
- Devboard: `python tools/devboard/devboard.py --check` reported 52 of 52 tasks done with no warnings.
- Next: Owner review of the routing and conversation changes.

### 2026-12-25 — codex — P7-04
- Scope: Runtime verification on `redesign` with a temporary loopback AURA server, isolated database, installed Chromium, and local Ollama 0.40.25 running `qwen3:1.7b`.
- Tests: `frontend/node_modules/.bin/playwright test --reporter=line` passed 10 desktop and iPhone-size tests with the fixture model. A separate real browser smoke with Qwen3 passed four independent cases: Thai reply, English reply, system status with CPU/RAM meters and task detail, and clarification for a vague request. Chat history survived reload.
- Live routing: `AURA_TEST_LIVE_ROUTING=1 python -m pytest tests/test_routing_fixtures.py -k live_ollama_routing -q -s -W error` completed and reported 9/24 exact matches (Thai 4/12, English 5/12); the pytest result confirms the measurement ran, not that accuracy passed. In a single live conversation, Qwen3 queued work on a request to remember a synthetic label, then returned clarification for the label and echoed the follow-up Thai RAM question.
- Emergency stop: In the iPhone-size browser, cancellation sent no request. Confirmation called the real paired API and displayed inactive with no helper running. A separate simulated unresolved-action reply rendered the warning. A physical phone and a live active helper were outside this run.

### 2026-12-25 — codex — P7-04
- Changed: Addressed the desktop-control review on `redesign` (ADR-029). Emergency stop revokes the lease and reports an unresolved dispatched action through the helper, paired API, and Settings. Replaced global Space injection with opt-in, time-bounded `BM_CLICK` on the approved checkbox. Verify checkbox state before recording a confirmed toggle. Fixed import ordering in three desktop-control tests.
- Tests: From the root, `backend\.venv\Scripts\python.exe -m pytest desktop_helper/tests -q -ra --tb=short -W error` with `AURA_TEST_TESSDATA` set passed 56 tests, including a native click on a hidden synthetic checkbox and stop during dispatch. From `backend/`, `.venv\Scripts\python.exe -m pytest -q -ra --tb=short -W error` passed 609 tests and skipped 2 (Windows symlink privilege and opt-in live Ollama evaluation). From `frontend/`, `npm test` passed 28 tests and `npm run build` passed. Ruff and mypy passed for the backend and desktop helper production code, and Ruff passed for the three desktop-control test files.
- Devboard: `backend\.venv\Scripts\python.exe tools/devboard/devboard.py --check` verified 51 of 51 tasks done without warnings.
- Next: Owner review on `redesign`. The paired phone stop procedure on a real device remains pending.

### 2026-12-25 — claude — P4-10
- Changed: Chat showed only "ส่งงานเข้าคิวในเครื่องแล้วครับ" and the result was a collapsed JSON on the Tasks page. `GET /conversations/{id}/messages` now includes `task_id` on the user turn that queued a task (read from the stored response; `response_json` is still not exposed). The chat renders a card under the matching reply that follows the task and shows CPU/RAM/GPU meters or the file list, with a button to the task page. New `components/task-result.tsx` parses tool output defensively. The old transient "ดูงานที่สร้าง" button was removed; the e2e scenario now asserts the meters in chat.
- Tests: `backend: pytest tests/test_chat.py tests/test_pwa.py -q -W error` → 9 passed; ruff and mypy passed. `frontend: npm test` → 28 passed; `npm run build` passed; `npx playwright test` → 10 passed (an earlier run failed 3 because the e2e still clicked the old button; one Tasks scenario failure in that run did not reproduce). Full backend suite not re-run. Not checked by eye: the card in the owner's browser.
- Next: owner reloads the demo page and tries a status request. Separate open problem: `qwen3:1.7b` copies earlier queued turns for vague messages (see chat history); options are a larger planner model or a pre-router.

### 2026-12-25 — claude — P2-06
- Changed: The owner's chat answered "สวัสดี" and "สถานะระบบ" with the clarification question. A live probe of `qwen3:1.7b` showed it chose the right intent but set `requires_clarification: true` beside a reply or steps, so strict validation rejected both attempts. `Planner` now clears that one contradictory flag before validation (`_normalize`), the repair prompt names our own validation message without echoing model text, and the system prompt states when to ask and shows three JSON shapes. `parse_plan`, the catalog check, and the policy gate are unchanged.
- Tests: `cd backend; .venv\Scripts\python.exe -m pytest tests/test_planner.py tests/test_routing_fixtures.py tests/test_chat.py -q -W error` → 63 passed, 1 skipped. Ruff and mypy passed. Live measurement against the local Ollama model (10 messages, 3 runs per prompt): intent correct 30/30 versus 19/30 for the old prompt; first-try validity 30/30 versus 26/30; reply language correct 14/18 (not fixed). Full backend suite not re-run for this change.
- Next: owner retries the chat; consider a replayable live-eval task if more prompt changes are planned.

### 2026-12-25 — claude — P4-09
- Changed: Applied `design/AURA-DESIGN.md` to the UI layer on branch `redesign`. Rewrote `frontend/src/index.css`, the shell in `App.tsx`, and all pages; added `components/icons.tsx` and `components/ui.tsx`. Added devDependencies `@fontsource/anuphan` and `@fontsource/ibm-plex-mono` (owner approved self-hosting; ADR-028). The backend asset route and the service-worker build now accept versioned `woff2` files. Hold-to-confirm became a two-step dialog by owner choice, and the Playwright approval scenario now confirms in the dialog. API client, auth, SSE, polling, and approval hash checks are unchanged. The Settings page keeps the emergency stop independent of the other settings requests.
- Tests: `cd frontend; npm test` → 25 passed. `npm run build` passed (type check included). `npx playwright test` → 10 passed (6 existing scenarios, with approval backed out then confirmed, plus theme persistence and reduced motion on desktop and iPhone-size). `cd backend; .venv\Scripts\python.exe -m pytest -q -W error` → 599 passed, 2 skipped. Ruff and mypy passed. Temporary screenshots at 360, 390, 700, and 1280 px in light and dark showed no horizontal scroll (one transient +8 px during a message animation was fixed with `overflow-x: clip`).
- Not run: installing and using the PWA on a real iPhone, full keyboard walkthrough by a person, and the owner's visual review. After deploying, close old tabs once so the service worker replaces the previous cached shell.
- Next: owner review of the `redesign` branch, then commit approval and merge.

### 2026-12-25 — claude — P7-04
- Changed: Finished the uncommitted P7-04 implementation (ADR-027): `desktop_helper/control.py`, `windows_control.py`, control IPC frames, `--approve-toggle`/`--identify-checkbox`/`--control`, `POST /api/v1/desktop/stop`, and the Settings stop button. Reviewed the ownership logic (arm cannot be retried, stop and takeover are final, audit failure blocks dispatch). Added tests for the controller, IPC, native synthetic checkbox, and stop API plus a frontend stop-button test. Fixed mypy typing in the helper modules. Documented the workflow in the helper README and ARCHITECTURE.md. No new dependencies.
- Tests: `backend\.venv\Scripts\python.exe -m pytest desktop_helper/tests -q -W error` → 52 passed, 1 skipped (opt-in Thai OCR data not set). `cd backend; .venv\Scripts\python.exe -m pytest -q -W error` → 599 passed, 2 skipped. `cd frontend; npm test` → 21 passed; `npm run build` passed. Ruff check passed in `backend/`; mypy passed on `app` and the five helper modules. `ruff format --check` still lists four files from earlier work (`app/main.py`, `app/security/paths.py`, `tests/test_health.py`, `tests/test_paths.py`), left unchanged. Devboard `--check` → OK (48 of 48 done).
- Not run: the SendInput Space fallback against a live foreground window, and the owner-run host and phone stop procedure with a real helper. Automated tests use a hidden synthetic checkbox only.
- Next: owner review and commit approval. Nothing is committed.

### 2026-12-25 — codex — P7-03
- Changed: Pushed P7-02 to `Montrinut/AURA` and verified local HEAD and remote `main` at `b47d630`. Added owner-invoked OCR for bounded PNGs, optional Thai fallback, and opt-in internal Ollama vision through the shared GPU slot. Installed PyWinRT 3.2.1, tesserocr 2.13.0, and official `tha.traineddata` in the backend virtual environment for testing with owner approval. ADR-005 and ADR-010 cover the existing design.
- Review: Claude Code reviewed the OCR, configuration, and Ollama source with tools disabled. Shared PNG validation now caps encoded bytes and decoded dimensions on both paths. Vision uses Ollama's explicit local model selector, checks model capabilities before sending an image, and bounds metadata and image replies independently. The Thai fallback validates the grayscale buffer length and uses Tesseract's cooperative recognition budget.
- Tests: From the root, `backend\.venv\Scripts\python.exe -m pytest desktop_helper/tests -q -ra --tb=short -W error` with `AURA_TEST_TESSDATA` set passed 28 tests. Native Windows OCR returned `AURA 123` and listed only `en-US`. Windows rejected `th-TH`; the explicit Tesseract fallback returned `ทดสอบภาษาไทย`. From `backend/`, `.venv\Scripts\python.exe -m pytest -q -ra --tb=short -W error` passed 587 tests and skipped 2 (Windows symlink privilege and opt-in live Ollama evaluation). Ruff lint and format checks and mypy passed for backend and the new helper code.
- Devboard: `backend\.venv\Scripts\python.exe tools/devboard/devboard.py --check` → OK. Verified 47 of 48 tasks done, P7-04 ready, and no warnings.
- Next: P7-04 (input control with ownership and emergency stop), pending owner approval.

### 2026-12-25 — codex — P7-02
- Changed: Pushed P7-01 to `Montrinut/AURA` and verified local HEAD and remote `main` at `56b56da`. Added an opt-in UIA reader, three fixed named-pipe requests, a bounded COM child process, and a Windows-only comtypes requirement (ADR-026). Installed comtypes 1.5.1 in the backend virtual environment with owner approval.
- Review: Claude Code reviewed UIA, IPC, and the CLI with tools disabled. Added native provider deadlines where UIA2 is available, a shared IPC deadline calculation, short read pacing, and a host console indicator for each read. Password filtering retains fail-closed behavior for unavailable ancestry or protection state.
- Tests: From the root, `backend\.venv\Scripts\python.exe -m pytest desktop_helper/tests -q -ra --tb=short -W error` passed 21 tests. Native Windows UIA verified a hidden synthetic password control was excluded and a regular button was read. Tests also verified bounded traversal and opt-in IPC. Ruff lint and format checks, mypy for the three helper modules, and `python -m desktop_helper --help` passed with the backend environment. From `backend/`, `.venv\Scripts\python.exe -m pytest -q -ra --tb=short -W error` passed 579 tests and skipped 2 (Windows symlink privilege and opt-in live Ollama evaluation).
- Devboard: `backend\.venv\Scripts\python.exe tools/devboard/devboard.py --check` → OK. Verified 46 of 48 tasks done, P7-03 next, and no warnings.
- Next: P7-03 (Windows OCR and optional vision), pending owner approval.

### 2026-12-25 — codex — P7-01
- Changed: Pushed P6-02 to `Montrinut/AURA` and verified local HEAD and remote `main` at `5860fb0`. Added the foreground Windows desktop helper, a logon-scoped named pipe, and a read-only status client (ADR-025).
- Review: Claude Code reviewed two scoped source files with tools disabled. Tightened the access mask, added client logon and pipe owner verification, and bounded handling of connected-client errors. A sandbox-token run was denied by the logon DACL, and the regular-token run verified the pipe without widening it.
- Tests: From the root, `backend\.venv\Scripts\python.exe -m pytest desktop_helper/tests -q -ra --tb=short -W error` passed 10 tests with the regular Windows token. The tests covered an actual cross-process pipe, mismatched peer identity, idle and invalid clients, one listener, and the manual-start/indicator behavior. `backend\.venv\Scripts\python.exe -m desktop_helper --help`, Ruff lint and format, and mypy for the helper sources passed. From `backend/`, `.venv\Scripts\python.exe -m pytest -q -ra --tb=short -W error` passed 579 tests and skipped 2 (Windows symlink privilege and opt-in live Ollama evaluation).
- Devboard: `backend\.venv\Scripts\python.exe tools/devboard/devboard.py --check` → OK. Verified 45 of 48 tasks done, P7-02 next, and no warnings.
- Next: P7-02 (UI Automation reader), pending owner approval.

### 2026-12-25 — codex — P6-02
- Changed: Pushed P6-01 to `Montrinut/AURA` and verified local HEAD and remote `main` at `f8c9f40`. Added SQLite checkpoints (migration `0005`), isolated edit scopes, unified previews, and separately approved apply and rollback. Windows handles protect the changed set while byte comparisons and writes run (ADR-024).
- Review: Claude Code reviewed four scoped source files with tools disabled. Added lease validation before taking write handles, isolated per-attempt workspaces, a no-change state, and explicit recovery checks. Fresh same-project tasks can obtain their own operation approval after the original task ends.
- Tests: From `backend/`, `.venv\Scripts\python.exe -m pytest tests/test_checkpoints.py -q -ra --tb=short -W error` passed 9 tests. `.venv\Scripts\python.exe -m pytest -q -ra --tb=short -W error` passed 579 tests and skipped 2 (Windows symlink privilege and opt-in live Ollama evaluation). The suite covered migration upgrade/downgrade and schema drift, conflict checks, held write handles, approval scope, and failed-write compensation. Ruff and mypy passed (54 source files).
- Devboard: `backend\.venv\Scripts\python.exe tools/devboard/devboard.py --check` → OK. Verified 44 of 48 tasks done, P7-01 next, and no warnings.
- Next: P7-01 (Desktop helper process and IPC), pending owner approval.

### 2026-12-25 — codex — P6-01
- Changed: Pushed P5-03 to `Montrinut/AURA` and verified local HEAD and remote `main` at `025c2b5`. Added trusted review submission, fixture dispatch, and migration `0004` for project facts and step handoff memory (ADR-023).
- Review: Claude Code reviewed three scoped source files with tools disabled. Checked its cancellation and recovery findings against the existing queue transitions. Added pre-start cancellation/deadline checks and revalidation of project scope and fact snapshots before step start and completion.
- Tests: From `backend/`, `.venv\Scripts\python.exe -m pytest -q -ra --tb=short -W error` passed 570 tests and skipped 2 (Windows symlink privilege and opt-in live Ollama evaluation). The suite covered migration upgrade/downgrade and schema drift, Claude-to-Codex fixture handoff, scope changes, failed dependencies, cancellation, and recovery. Ruff lint, format checks for changed Python files, and `.venv\Scripts\mypy.exe app` passed (53 source files).
- Devboard: `backend\.venv\Scripts\python.exe tools/devboard/devboard.py --check` → OK. Verified 43 of 48 tasks done, P6-02 next, and no warnings.
- Next: P6-02 (Worktree changes, diff preview, apply and rollback), pending owner approval.

### 2026-12-24 — codex — P5-03
- Changed: Pushed P5-02 to `Montrinut/AURA` and verified local HEAD and remote `main` at `5661434`. Added the offline evaluation CLI, bilingual corpus, report tests, and measured results in `evals/README.md`.
- Evaluation: From the repository root, `python evals/run_eval.py --help` passed. `backend\.venv\Scripts\python.exe evals/run_eval.py --repeat 5 --output <temporary-report.json>` completed 960 fixture trials. Verified results out of 240 per strategy were 110 local-only, 50 fixed cloud, 110 fixed rules, and 150 adaptive. All routes matched their fixture eligibility expectations. The run made zero live provider calls. Measured harness timings, environment, source hashes, and limitations are in the report.
- Tests: From `backend/`, `.venv\Scripts\python.exe -m pytest -q -ra --tb=short -W error` passed 562 tests and skipped 2 (Windows symlink privilege and opt-in live Ollama evaluation). Ruff lint and format checks passed. Mypy passed for backend (52 source files) and the two evaluation modules.
- Devboard: `backend\.venv\Scripts\python.exe tools/devboard/devboard.py --check` → OK. Verified 42 of 48 tasks done, P6-01 next, and no warnings.
- Next: P6-01 (Multi-step DAG execution), pending owner approval.

### 2026-12-24 — codex — P5-02
- Changed: Pushed P5-01 to `Montrinut/AURA` and verified local HEAD and remote `main` at `6d9e8cc`. Added the pure router with §10 weights, fail-closed constraints, explicit-worker handling, account-group rate-limit rules, and explainable assessments (ADR-022). The existing Chat and dispatcher entry points do not call this selector.
- Tests: From `backend/`, `.venv\Scripts\python.exe -m pytest tests/test_router.py -q -ra --tb=short -W error` passed 36 tests. `.venv\Scripts\python.exe -m pytest -q -ra --tb=short -W error` passed 559 tests and skipped 2 (Windows symlink privilege and opt-in live Ollama evaluation). Ruff lint, Ruff format check for the routing files, and `.venv\Scripts\mypy.exe app` passed (52 source files).
- Devboard: `backend\.venv\Scripts\python.exe tools/devboard/devboard.py --check` → OK. Verified 41 of 48 tasks done, P5-03 next, and no warnings.
- Next: P5-03 (Evaluation harness), pending owner approval.

### 2026-12-24 — codex — P5-01
- Changed: Pushed P4-08 to `Montrinut/AURA` and verified local HEAD and remote `main` at `356cbd8`. Added a lifespan monitor with a configurable 15-second default interval, battery readings, cached dashboard snapshots, and worker availability/rate-limit signals (ADR-021).
- Benchmark: From `backend/`, `.venv\Scripts\python.exe -m app.monitoring.benchmark --samples 30 --spacing 0.5` on Windows after one warm-up sample. Wall time was 278.268 ms median and 797.722 ms p95. Python process CPU averaged 8.333 ms per sample, 250.0 ms total. All 30 samples reported host, NVIDIA, and battery data, and the local model-list probe reported available throughout. Wall time includes the child process and local HTTP request. Python CPU time excludes child CPU and the run did not measure battery drain.
- Tests: From `backend/`, `.venv\Scripts\python.exe -m pytest -q -ra --tb=short -W error` passed 523 tests and skipped 2 (Windows symlink privilege and opt-in live Ollama evaluation). `.venv\Scripts\ruff.exe check .` and `.venv\Scripts\mypy.exe app` passed (50 source files). From `frontend/`, `npm.cmd test` passed 20 tests.
- Devboard: `backend\.venv\Scripts\python.exe tools/devboard/devboard.py --check` → OK. Verified 40 of 48 tasks done, P5-02 next, and no warnings.
- Next: P5-02 (Router: hard constraints then scoring), pending owner approval.

### 2026-12-24 — codex — P4-08
- Changed: Pushed the initial P4-06 coverage to `Montrinut/AURA` and verified local HEAD and remote `main` at `a7daeae`. Added the approval-required task form on Tasks and moved the MVP Playwright workflow to that visible entry point. Retrying a draft after a lost response reuses its idempotency key.
- Tests: From `frontend/`, `npm.cmd run build` passed with TypeScript checking, `npm.cmd test` passed 20 tests, and `npx.cmd playwright test` passed 6 tests across desktop and iPhone-size Chromium. The browser verified waiting for approval before execution, the displayed scope hash, SSE resume, result persistence after reload, and duplicate prevention when the submission response was lost.
- Tests: From `backend/`, `.venv\Scripts\python.exe -m pytest tests/test_api_tasks.py tests/test_policy.py tests/test_phase1_demo.py -q -ra --tb=short -W error` passed 33 tests.
- Devboard: `backend\.venv\Scripts\python.exe tools/devboard/devboard.py --check` → OK. Verified 39 of 48 tasks done, no blocked tasks, and no warnings.
- Next: P5-01 (Monitor and worker signals), pending owner approval.

### 2026-12-24 — codex — P4-06
- Changed: Pushed P4-05 to `Montrinut/AURA` and verified local HEAD and remote `main` at `408d2f2`. Added Playwright browser scenarios with a temporary SQLite database, loopback FastAPI, fake model replies, and MockWorker. Recorded the plan §13 verification matrix in `frontend/e2e/README.md`.
- Tests: From `frontend/`, `npm.cmd run build` passed and `npm.cmd test` passed 20 tests. From `backend/`, `.venv\Scripts\python.exe -m pytest -q -ra --tb=short -W error` passed 510 tests and skipped 2 outside the workspace sandbox (Windows symlink privilege and opt-in live Ollama). The sandbox run had a hard-link permission failure and the unrestricted rerun passed that check. `.venv\Scripts\ruff.exe check .` and `.venv\Scripts\mypy.exe app` passed (48 source files).
- Browser tests: From `frontend/`, `npx.cmd playwright test` → 4 passed across desktop Chromium and iPhone-size Chromium. The tests confirmed resume with Last-Event-ID against the backend after truncating an SSE response. From the repo root, Ruff check and format check passed for `frontend/e2e/serve_fixture.py`.
- Devboard: `backend\.venv\Scripts\python.exe tools/devboard/devboard.py --check` → OK. Verified 37 of 48 tasks done, P4-06 blocked, P4-08 next, and no warnings.
- Next: P4-06 is blocked on P4-08 for the end-to-end mobile submission and approval workflow. P4-08 is pending owner approval.

### 2026-12-24 — codex — P4-05
- Changed: Added the private Tailscale Serve guide and the local maintenance command. It snapshots committed SQLite data via the backup API, checks the standalone copy before publication, and applies independent retention settings to managed backups and rotated logs. No production storage, Tailscale configuration, or scheduler was changed (ADR-020).
- Tests: From `backend/`, `.venv\Scripts\python.exe -m pytest tests/test_maintenance.py tests/test_config.py -ra --tb=short -W error` → 16 passed. `.venv\Scripts\python.exe -m pytest -q -ra --tb=short -W error -k 'not test_listing_omits_secret_and_hardlink_entries_and_does_not_recurse'` → 505 passed, 6 skipped, 1 deselected (existing Windows hard-link sandbox limitation). Ruff and mypy (48 source files) passed. The CLI was also invoked against a temporary synthetic database and the snapshot was read back.
- Owner phone check: The owner confirmed access to authenticated AURA Chat over Tailscale Serve on an iPhone using 4G. After disconnecting Tailscale, AURA showed its host-unreachable message and Safari reported that the server could not be found when opening `/health`. Fresh pairing was not separately confirmed during this phone check.
- Devboard: `backend\.venv\Scripts\python.exe tools/devboard/devboard.py --check` → OK. Verified 37 of 47 tasks done and no warnings.
- Next: P4-06 (Playwright E2E and MVP acceptance), pending owner approval.

### 2026-12-24 — codex — P4-07
- Changed: Applied a route-level 128 KiB request-body limit to task creation. Oversized declared lengths are rejected before reading the body. The ASGI receive guard checks actual bytes and stops on the first oversized chunk. The cap applies locally and remotely. Normal requests still follow FastAPI validation.
- Tests: From `backend/`, `.venv\Scripts\python.exe -m pytest tests/test_api_tasks.py tests/test_auth.py -ra --tb=short -W error` → 30 passed. Exact-limit acceptance, early declared-length rejection, and streamed rejection with missing or inaccurate headers passed. `.venv\Scripts\python.exe -m pytest -q -ra --tb=short -W error -k 'not test_listing_omits_secret_and_hardlink_entries_and_does_not_recurse'` → 500 passed, 6 skipped, 1 deselected (pre-existing Windows hard-link fixture blocked by the sandbox). Ruff and mypy (47 files) passed.
- Devboard: `backend\.venv\Scripts\python.exe tools/devboard/devboard.py --check` → OK. Verified 36 of 47 tasks done, P4-07 done, P4-05 next, and no warnings.
- Next: P4-05 (Tailscale serve guide and backup/retention), pending owner approval.

### 2026-12-24 — codex — P4-04
- Changed: Added explicit FastAPI routes for the production app shell, manifest and icons, build-generated shell precache, and production-only service worker registration. Precache omits credentials, rejects private or no-store responses, and leaves API, SSE, health, and mutation requests to the network. No new dependencies (ADR-019).
- Tests: From `frontend/`, `npm test` → 20 passed in 6 files and `npm run build` → TypeScript, Vite, and service worker generation passed. From `backend/`, `.venv\Scripts\python.exe -m pytest tests/test_pwa.py tests/test_auth.py -q -ra --tb=short -W error` → 17 passed. `.venv\Scripts\python.exe -m pytest -q -ra --tb=short -W error -k 'not test_listing_omits_secret_and_hardlink_entries_and_does_not_recurse'` → 496 passed, 6 skipped, 1 deselected (pre-existing Windows hard-link fixture). Ruff and mypy (47 files) passed. An in-process FastAPI check served all six generated shell entries with matching content types. Browser installation was not exercised.
- Devboard: `backend\.venv\Scripts\python.exe tools/devboard/devboard.py --check` → OK. Verified 35 of 47 tasks done, P4-04 done, P4-07 next, and no warnings.
- Next: P4-07 (Bound task request bodies before parsing), pending owner approval. P4-05 depends on P4-07.

### 2026-12-23 — codex — P4-03
- Changed: Added Resources and Settings screens and authenticated read-only metrics, worker, and settings snapshots (ADR-018). CPU, RAM, and NVIDIA telemetry reuse the existing collector. Ollama availability checks the configured model through a bounded loopback model-list request. CLI probes are unconfigured and their health remains unknown. The inactive cloud workers stay disabled. Absolute workspace paths are omitted. No new dependencies.
- Tests: From `frontend/`, `npm test` → 17 passed in 5 files. `npm run build` → TypeScript and Vite passed. From `backend/`, `.venv\Scripts\python.exe -m pytest tests/test_auth.py tests/test_ollama.py tests/test_tools.py -q -ra --tb=short -W error -k 'not test_listing_omits_secret_and_hardlink_entries_and_does_not_recurse'` → 42 passed, 1 deselected. `.venv\Scripts\python.exe -m pytest -q -ra --tb=short -W error -k 'not test_listing_omits_secret_and_hardlink_entries_and_does_not_recurse'` → 494 passed, 6 skipped, 1 deselected (pre-existing hard-link fixture blocked by the sandbox). Ruff and mypy (46 source files) passed. An in-process host snapshot returned CPU, RAM, and NVIDIA readings. No live browser session was run.
- Devboard: `backend\.venv\Scripts\python.exe tools/devboard/devboard.py --check` → OK. Verified 34 of 47 tasks done, P4-03 done, P4-04 next, and no warnings.
- Next: P4-04 (Serve PWA from backend; service worker), pending owner approval.

### 2026-12-23 — codex — P4-02
- Changed: Integrated conversation history and message sending, task listing and cancellation, task details and resumable SSE, and approval cards with the exact server scope and scope hash. Tasks and pending approvals refresh from the REST API. Progress and results come from the server. No new dependencies or backend changes.
- Tests: From `frontend/`, `npm test` → 13 passed across 4 test files. `npm run build` → TypeScript and Vite production build passed. From `backend/`, `.venv\Scripts\python.exe -m pytest tests/test_chat.py tests/test_api_tasks.py tests/test_policy.py tests/test_auth.py -q -ra --tb=short -W error` → 47 passed. The browser UI was not exercised against a live server.
- Devboard: `backend\.venv\Scripts\python.exe tools/devboard/devboard.py --check` → OK. Verified 33 of 47 tasks done, P4-02 done, P4-03 next, and no warnings.
- Next: P4-03 (Resources and settings screens), pending owner approval.

### 2026-12-23 — codex — P4-01
- Changed: Replaced the placeholder with the responsive app shell, pairing and reconnect states, light and dark themes, and a typed same-origin client. Auth uses the existing session cookie and sends the in-memory CSRF token on protected mutations. Stale unauthorized responses cannot displace a new pairing. The four destinations contain only shell content. No new dependencies.
- Tests: From `frontend/`, `npm test` → 8 passed across 2 test files, and `npm run build` → TypeScript and Vite build passed. From `backend/`, `.venv\Scripts\python.exe -m pytest tests/test_auth.py -q -ra --tb=short -W error` → 14 passed. Frontend checks used React server rendering and mocked fetch; no live browser pairing was run.
- Devboard: `backend\.venv\Scripts\python.exe tools/devboard/devboard.py --check` → OK. Verified 32 of 47 tasks done, P4-01 done, P4-02 next, and no warnings.
- Next: P4-02 (Chat, tasks, task detail and approvals screens), pending owner approval.

### 2026-12-23 — codex — P3-08
- Changed: Integrated the approved stdin path into the Codex adapter and existing Job Object runner. The in-memory approval list, Windows handle checks, digest checks, and input limits restrict the serialized context. Added ADR-017 and regression coverage for scope, changed contents, invalid text, size limits, and UTF-8 delivery. Dispatcher registration was not added.
- Live verification: Codex CLI 0.179.0 received only the approved synthetic README and guide, returned the exact README value, and made zero model command calls. CLI exit 0, no truncation, unchanged source and export, and export cleanup were verified.
- Tests: From `backend/`, `.venv\Scripts\python.exe -m pytest tests/test_codex.py tests/test_claude.py tests/test_resolve.py tests/test_process_runner.py tests/test_workspace.py -ra --tb=short -W error` → 83 passed, 1 skipped (Windows sandbox denied hard-link creation). `.venv\Scripts\python.exe -m pytest -q -ra --tb=short -W error -k 'not test_listing_omits_secret_and_hardlink_entries_and_does_not_recurse'` → 488 passed, 6 skipped, 1 deselected (pre-existing hard-link test requiring sandbox permissions). Ruff lint and mypy (45 source files) passed.
- Devboard: `backend\.venv\Scripts\python.exe tools/devboard/devboard.py --check` → OK. Verified 31 of 47 tasks done, zero blocked, P3-08 done, and P4-01 next.
- Next: P4-01 (App shell, auth screen and API client), pending owner approval.

### 2026-12-23 — codex — P3-08
- Changed: Recorded an owner-approved live comparison between a direct read and stdin context from the digest-approved synthetic README. The stdin case matched the fixture with zero model commands. The direct case remained `failed / command_unavailable`. Both used the existing Codex flags, exporter, and Job Object and left the source and exported content unchanged. No adapter or policy changes.
- Tests: From `backend/`, `.venv\Scripts\python.exe -m pytest tests/test_codex.py tests/test_resolve.py tests/test_process_runner.py tests/test_workspace.py -ra --tb=short -W error` → 62 passed, 1 skipped (Windows sandbox denied hard-link creation). `.venv\Scripts\ruff.exe check .` and `.venv\Scripts\mypy.exe app` (45 source files) passed.
- Devboard: `backend\.venv\Scripts\python.exe tools/devboard/devboard.py --check` → OK. Verified 30 of 47 tasks done, P3-08 blocked, and no warnings.
- Next: P3-08 remains blocked on opening the file directly. The approved stdin comparison establishes a read-only way to supply the contents. Codex remains disabled.

### 2026-12-23 — codex — P3-08
- Changed: Normalized a failed Codex command with no reported exit code to `command_unavailable` after a completed turn. Added a regression test for CLI exit code 0 and verified that failed command diagnostics are excluded. Kept the original read-only arguments and workspace and process isolation.
- Live verification: The patched adapter reported `failed / command_unavailable` for the approved synthetic README read while the CLI itself exited 0. The no-tool control returned its exact expected value. Both source files were unchanged and both exports were cleaned up. The read acceptance criterion remains unmet.
- Tests: From `backend/`, `.venv\Scripts\python.exe -m pytest tests/test_codex.py tests/test_claude.py tests/test_resolve.py tests/test_process_runner.py -ra --tb=short -W error` → 61 passed on rerun. The initial run passed 60, with a timeout in the existing process-tree test. `.venv\Scripts\ruff.exe check .`, Ruff formatting for both touched Python files, and `.venv\Scripts\mypy.exe app` (45 source files) passed.
- Devboard: `backend\.venv\Scripts\python.exe tools/devboard/devboard.py --check` → OK. Verified 30 of 47 tasks done and P3-08 blocked with no warnings.
- Next: P3-08 remains blocked pending a supported in-policy read path. Keep Codex disabled.

### 2026-12-23 — codex — P3-07
- Changed: Added sanitized diagnostic results for the Codex read-only smoke mismatch and tracked remediation in P3-08. The failed read and completed turn explain the mismatch. The underlying command failure did not expose a diagnostic. No runtime code or worker registration changed.
- Tests: Four live read-only invocations on synthetic repositories. Two adapter baseline runs and a Windows environment control failed the fixture check. A no-tool prompt control passed. All four exports were cleaned up and the source fixture stayed unchanged. From `backend/`, `.venv\Scripts\python.exe -m pytest tests/test_codex.py tests/test_resolve.py tests/test_process_runner.py -ra --tb=short -W error` → 46 passed. `.venv\Scripts\ruff.exe check .` and `.venv\Scripts\mypy.exe app` (45 source files) passed.
- Devboard: `backend\.venv\Scripts\python.exe tools/devboard/devboard.py --check` → OK. Verified 30 of 47 tasks done, P3-07 done, and P3-08 next with no warnings.
- Next: P3-08 (Resolve Codex read-only file-read failure), pending owner approval.

### 2026-12-23 — codex — P3-05
- Changed: Recorded owner-approved live read-only adapter runs on synthetic repositories. Claude Code returned the expected fixture value. Codex failed the fixture check twice despite exit code 0 and remains disabled. Both adapters remain unregistered. Added P3-07 to track the Codex mismatch. No runtime code changed.
- Tests: Manual smoke run through the existing adapters, runner, and exporter → Claude Code passed one run, Codex failed two content checks. All three exports were removed and the source fixture stayed unchanged. From `backend/`, `.venv\Scripts\python.exe -m pytest tests/test_codex.py tests/test_claude.py tests/test_resolve.py tests/test_process_runner.py tests/test_workspace.py -ra --tb=short -W error` → 75 passed, 1 skipped (hard-link creation denied by the Windows sandbox). `.venv\Scripts\ruff.exe check .`, `.venv\Scripts\mypy.exe app` (45 source files), and `.venv\Scripts\python.exe -m pip check` passed.
- Devboard: `backend\.venv\Scripts\python.exe tools/devboard/devboard.py --check` → OK. Verified 29 of 46 tasks done, P3-05 done, and P3-07 next with no warnings.
- Next: P3-07 (Diagnose Codex read-only smoke mismatch), pending owner approval.

### 2026-12-22 — codex — P3-04
- Changed: Added the internal Claude Code Worker implementation and synthetic stream-json fixtures. It uses trusted executable resolution, a leased task with a backend-authorized workspace context, and the bounded process runner. It selects restricted mode, the read-only tool set, and permission handling that declines unattended prompts. It disables customizations, slash commands, and MCP tools for runs. It keeps the answer from a successful result and redacts unknown events and raw diagnostics. The adapter remains unregistered in the application dispatcher. No new dependencies.
- CLI verification: The installed Claude Code binary reported 2.1.353. Verified the selected flags using its local `--help` and checked the documented result and error fields. No model prompt or live cloud test was run. [CLI reference](https://code.claude.com/docs/en/cli-reference) and [programmatic mode](https://code.claude.com/docs/en/headless)
- Tests: From `backend/`, `.venv\Scripts\python.exe -m pytest tests/test_claude.py tests/test_codex.py tests/test_resolve.py tests/test_process_runner.py -ra --tb=short -W error` → 60 passed, including 14 Claude adapter tests. `.venv\Scripts\python.exe -m pytest -q -ra --tb=short -W error -k 'not test_listing_omits_secret_and_hardlink_entries_and_does_not_recurse'` → 480 passed, 6 skipped, 1 deselected. The deselected pre-existing test requires hard-link creation denied by this sandbox. Ruff lint and formatting for touched Python files, mypy (45 source files), and `pip check` passed.
- Devboard: `backend\.venv\Scripts\python.exe tools/devboard/devboard.py --check` → OK. Verified P3-04 done, P3-05 next, and 28 of 45 tasks done with no warnings.
- Next: P3-05 (Manual read-only smoke tests), pending explicit owner approval for real CLI runs.

### 2026-12-22 — codex — P3-03
- Changed: Added the internal Codex Worker implementation, JSONL fixtures, and tests. It uses trusted executable resolution, a leased request with a backend-authorized workspace context, and the existing bounded process runner. Unknown events retain only a count and redacted marker. Raw diagnostics and tool output are excluded from results. The adapter remains unregistered in the application dispatcher. No new dependencies.
- CLI verification: The installed Codex CLI reported version 0.179.0. Verified the approval option in `codex --help`, and checked JSONL, read-only sandbox mode, ephemeral sessions, configuration isolation, and exported-directory support in `codex --ask-for-approval never exec --help`. No model prompt or live cloud test was run. [Codex non-interactive mode](https://developers.openai.com/codex/noninteractive)
- Tests: From `backend/`, `.venv\Scripts\python.exe -m pytest tests/test_codex.py tests/test_resolve.py tests/test_process_runner.py -ra --tb=short -W error` → 46 passed, including 11 adapter tests. `.venv\Scripts\python.exe -m pytest -q -ra --tb=short -W error -k 'not test_listing_omits_secret_and_hardlink_entries_and_does_not_recurse'` → 466 passed, 6 skipped, 1 deselected. The deselected pre-existing test requires hard-link creation denied by this sandbox. Ruff lint and formatting for touched Python files, mypy (44 source files), and `pip check` passed.
- Devboard: `backend\.venv\Scripts\python.exe tools/devboard/devboard.py --check` → OK. Verified P3-03 done, P3-04 next, and 27 of 45 tasks done with no warnings.
- Next: P3-04 (Claude Code adapter), pending owner approval.

### 2026-12-22 — codex — P3-06
- Changed: Applied the existing worker deadline and cancellation to asynchronous Proactor launcher startup. Waits for cleanup of a partially opened transport or a launcher returned during cancellation. Rechecks the stop condition after Job Object assignment and before sending argv. Added four Windows regression cases that use real launchers and synthetic worker commands. Synchronous Windows calls remain non-preemptible by asyncio.
- Tests: From `backend/`, `.venv\Scripts\python.exe -m pytest tests/test_process_runner.py tests/test_resolve.py -ra --tb=short -W error` → 35 passed. `.venv\Scripts\python.exe -m pytest -q -ra --tb=short -W error -k 'not test_listing_omits_secret_and_hardlink_entries_and_does_not_recurse'` → 455 passed, 6 skipped, 1 deselected. The deselected pre-existing test requires hard-link creation denied by this sandbox. `.venv\Scripts\ruff.exe check .`, `.venv\Scripts\ruff.exe format --check app/workers/process_runner.py tests/test_process_runner.py`, `.venv\Scripts\mypy.exe app` (43 source files), and `.venv\Scripts\python.exe -m pip check` passed.
- Devboard: `backend\.venv\Scripts\python.exe tools/devboard/devboard.py --check` → OK. Verified P3-06 done, P3-03 next, and 26 of 45 tasks done with no warnings.
- Next: P3-03 (Codex adapter), pending owner approval.

### 2026-12-22 — codex — P3-02
- Changed: Added trusted Windows CLI resolution and bounded local health probes for Codex and Claude Code. Native executables take precedence. Supported npm shims resolve to absolute Node and package entry point paths. Tests use recorded or synthetic output through a fake runner. No new dependencies.
- Tests: From `backend/`, `.venv\Scripts\python.exe -m pytest tests/test_resolve.py -ra --tb=short -W error` → 21 passed. `.venv\Scripts\python.exe -m pytest -q -ra --tb=short -W error -k 'not test_listing_omits_secret_and_hardlink_entries_and_does_not_recurse'` → 451 passed, 6 skipped, 1 deselected. The deselected pre-existing test requires hard-link creation denied by this sandbox. `.venv\Scripts\ruff.exe check .`, `.venv\Scripts\mypy.exe app` (43 source files), and `.venv\Scripts\python.exe -m pip check` passed. Live CLI execution was not run.
- Devboard: `backend\.venv\Scripts\python.exe tools/devboard/devboard.py --check` → OK. Phase 3 has P3-02 done and P3-06 next, with 25 of 45 tasks done overall and no warnings.
- Next: P3-06 (Bound worker startup deadline), required by both adapters and pending owner approval.

### 2026-12-22 — codex — P3-01
- Changed: Added the internal Windows workspace exporter. It validates paths through the active project registry, checks open handles for path changes, reparse points, and hard links, and checks approved SHA-256 values before writing copies. Publishes complete snapshots with a sibling manifest and cleans up on context exit unless retention was requested. No new dependencies or provider integration.
- Tests: From `backend/`, `.venv\Scripts\python.exe -m pytest tests/test_workspace.py -ra --tb=short -W error` → 15 passed, 1 skipped (Windows sandbox denied hard-link creation). Simulated hard-link and reparse-point handle checks passed. `.venv\Scripts\python.exe -m pytest -ra --tb=short -W error -k 'not test_listing_omits_secret_and_hardlink_entries_and_does_not_recurse'` → 430 passed, 6 skipped, 1 deselected. The deselected pre-existing test requires hard-link creation denied by this sandbox. Ruff, mypy (42 source files), and `pip check` passed.
- Devboard: `backend\.venv\Scripts\python.exe tools/devboard/devboard.py --check` → OK. Parsed dashboard data showed Phase 3, P3-01 done, P3-02 next, 24 of 45 tasks done, and no warnings.
- Next: P3-02 (Trusted executable resolution and health checks), pending owner approval. P3-01 commit pending owner approval.

### 2026-12-22 — codex — P2-05
- Changed: Added `evals/datasets/routing_basic.jsonl` and `backend/tests/test_routing_fixtures.py`. The 12 Thai and 12 English prompts cover local replies, eligible local actions, dependency order, clarification, unavailable manual cloud workers, rejected references, and one repair. Recorded outputs are authored fixtures. No runtime code or dependencies changed for P2-05.
- Tests: From `backend/`, `.venv\Scripts\python.exe -m pytest tests/test_routing_fixtures.py -ra --tb=short -W error` → 25 passed and 1 opt-in live case skipped. `.venv\Scripts\python.exe -m pytest -ra --tb=short -W error` → 415 passed, 5 skipped, 1 failed because the Windows sandbox denied hard-link creation in the existing P2-03 test. Automatic permission review timed out when requesting the same suite outside the sandbox. Adding `-k 'not test_listing_omits_secret_and_hardlink_entries_and_does_not_recurse'` → 415 passed, 5 skipped, 1 deselected. Ruff, mypy (41 source files), and `pip check` passed.
- Live evaluation: Not run. With `AURA_TEST_LIVE_ROUTING=1`, `.venv\Scripts\python.exe -m pytest tests/test_routing_fixtures.py -s -k live_ollama_routing` reports actual exact-match counts and accuracy overall and by language against local Ollama.
- Git: P2-04 commit and push are pending. Automatic permission review timed out twice, and the sandbox denied writes to `.git`. The owner approved completing P2-05 separately while Git is blocked. `main` and `origin/main` still point to P2-03 commit `acc3de1`.
- Devboard: `backend\.venv\Scripts\python.exe tools/devboard/devboard.py --check` → OK. Parsed data confirmed P2-05 done, P3-01 ready, 23 of 45 tasks done, and no warnings. The sandbox's live HTTP check timed out.
- Next: P3-01 (Isolated workspace export), pending owner approval. P2-05 commit pending owner approval.

### 2026-12-21 — codex — P2-04
- Changed: Added authenticated conversation and message routes, bounded recent context and rolling summaries, and atomic per-conversation idempotent responses. Ordinary replies use the local planner. Auto and manual local actions are gated before queueing and checked again during leased execution of the registered tools. Explicit cloud actions report the unavailable worker. No raw planner replies or reasoning fields are persisted.
- Migration: Added revision `0003` on top of `0002`. Verified downgrade to `0002`, upgrade with existing conversation and message rows, and Alembic schema consistency on temporary SQLite databases. The owner's runtime database was not migrated.
- Tests: From `backend/`, `.venv\Scripts\python.exe -m pytest tests/test_chat.py -q --tb=short -W error` → 7 passed. `.venv\Scripts\python.exe -m pytest tests/test_chat.py tests/test_db.py -q --tb=short -W error` → 13 passed. `.venv\Scripts\python.exe -m pytest -ra --tb=short -W error` → 394 passed, 1 skipped (existing Windows symlink privilege error 1314). `.venv\Scripts\ruff.exe check .` → passed. `.venv\Scripts\mypy.exe app` → no issues in 41 source files. `.venv\Scripts\python.exe -m pip check` → no broken requirements. ASGI tests exercised the actual queue, local worker, SSE, and database with HTTPX-simulated model responses.
- Devboard: `backend\.venv\Scripts\python.exe tools/devboard/devboard.py --check` → OK. The running `/api/status` reported P2-04 done, P2-05 next, 22 of 45 tasks done, and no warnings.
- Next: P2-05 (Thai/English routing fixtures), pending owner approval. P2-04 commit pending owner approval.

### 2026-12-21 — codex — P2-03
- Changed: Added an internal registry for `get_system_status` and `list_project_files`. Both require policy authorization for the current local task lease. Project listings validate the directory and each visible entry through the Windows path guard and cap output at 100 entries. System metrics use psutil and an optional, fixed NVIDIA query. Installed psutil 7.2.2 in `backend/.venv` with owner approval. No endpoints or migrations added.
- Tests: From `backend/`, `.venv\Scripts\python.exe -m pytest tests/test_tools.py -q --tb=short -W error` → 9 passed. `.venv\Scripts\python.exe -m pytest -ra --tb=short -W error` → 387 passed, 1 skipped (existing Windows symlink privilege error 1314). `.venv\Scripts\ruff.exe check .` → passed. `.venv\Scripts\mypy.exe app` → no issues in 38 source files. `.venv\Scripts\python.exe -m pip check` → no broken requirements.
- Live smoke: Ran the policy-gated system status tool with a temporary SQLite task and a standard Windows token. CPU and RAM readings and NVIDIA VRAM data were available after passing `ProgramFiles` and `SystemRoot` to the NVIDIA driver utility. The Windows administrator check returned false.
- Devboard: `backend\.venv\Scripts\python.exe tools/devboard/devboard.py --check` → OK. The running `/api/status` reported P2-03 done, P2-04 next, 21 of 45 tasks done, and no warnings.
- Next: P2-04 (Chat API and conversation context), pending owner approval. P2-03 commit pending owner approval.

### 2026-12-21 — codex — P2-02
- Changed: Added the Pydantic plan and step contract, closed intent/tool/worker enums, a three-step limit, DAG validation, and backend-catalog validation for worker, tool, and project references. The planner uses the shared Ollama client with `think=false`, makes at most one repair request, and returns a clarification with no steps if repair fails. It returns proposals only. No dependencies added.
- Tests: From `backend/`, `.venv\Scripts\python.exe -m pytest tests/test_planner.py -q --tb=short -W error` → 24 passed. `.venv\Scripts\python.exe -m pytest -ra --tb=short -W error` → 378 passed, 1 skipped (existing Windows symlink privilege error 1314). `.venv\Scripts\ruff.exe check .` → passed. `.venv\Scripts\mypy.exe app` → no issues in 34 source files. `.venv\Scripts\python.exe -m pip check` → no broken requirements. Planner tests used simulated responses and HTTPX mock transport. Live model inference was not run.
- Devboard: `backend\.venv\Scripts\python.exe tools/devboard/devboard.py --check` → OK. The running `/api/status` reported P2-02 done, P2-03 next, 20 of 45 tasks done, and no warnings.
- Next: P2-03 (Tool registry with scoped local tools), pending owner approval. P2-02 commit pending owner approval.

### 2026-12-21 — codex — P2-01
- Changed: Added a loopback-only Ollama chat client and a shared async GPU slot owned by the backend lifespan. The streamed response holds the slot until it closes, including early exit and cancellation. Configured `qwen3:1.7b`, `num_ctx = 2048`, `keep_alive = "5m"`, and `think = false` as defaults. Requests fail with a clear error and no automatic retry. Moved the existing HTTPX dependency to runtime. No packages were installed in this session.
- Tests: From `backend/`, `.venv\Scripts\python.exe -m pytest tests/test_ollama.py -q --tb=short -W error` → 14 passed. `.venv\Scripts\python.exe -m pytest -ra --tb=short -W error` → 354 passed, 1 skipped (existing Windows symlink privilege error 1314). `.venv\Scripts\ruff.exe check .` → passed. `.venv\Scripts\mypy.exe app` → no issues in 30 source files. `.venv\Scripts\python.exe -m pip check` → no broken requirements. Tests used a fake ASGI Ollama server and simulated HTTP transport errors. Live model inference was not run.
- Devboard: `backend\.venv\Scripts\python.exe tools/devboard/devboard.py --check` → OK. The running `/api/status` reported Phase 2, P2-01 done, P2-02 next, 19 of 45 tasks done, and no warnings.
- Next: P2-02 (Planner schema and validation), pending owner approval. P2-01 commit pending owner approval.

### 2026-12-21 — codex — P1-11
- Changed: Added a Windows demo launcher and walkthrough. Added opt-in mock approvals on the existing task API. Task creation and approval preparation are atomic, and the queue consumes the exact approved scope when claiming the task. Added end-to-end coverage and kept direct mock submissions compatible. No new dependencies or migrations.
- Tests: From `backend/`, `.venv\Scripts\python.exe -m pytest -ra --tb=short -W error` → 340 passed, 1 skipped (existing Windows symlink privilege error 1314). `.venv\Scripts\ruff.exe check .` → passed. `.venv\Scripts\mypy.exe app` → no issues in 27 source files. From `frontend/`, `node .\node_modules\vitest\vitest.mjs run` → 1 passed. `node .\node_modules\typescript\bin\tsc --noEmit` and `node .\node_modules\vite\bin\vite.js build` → passed.
- Live demo: From `backend/`, with `AURA_TEST_LIVE_DEMO=1`, `.venv\Scripts\python.exe -m pytest tests/test_phase1_demo.py -q --tb=short -W error` → 3 passed. The live test verified pairing, an approved result, SSE resume, denial, no rerun after restart, and stale approval rejection. Separately, `start.ps1` on PowerShell 7 migrated fresh SQLite and served `/health` on loopback. Windows PowerShell 5.1 used `Restricted` on this host, so the README includes direct startup commands. PowerShell client walkthrough commands were not run verbatim.
- Prompt F review: Read the roadmap, Phase 1 Git changes, and tests before implementation. Connected the approval-to-queue path required by the demo. No new dependencies or runner exposure were needed. The following findings are triaged as prerequisites for later phases.
- Medium (P4-07): `backend/app/api/tasks.py:66` parses the JSON body before validating the bounded `message` field. An oversized authenticated request reaches parsing before rejection. Add a byte limit before JSON decoding and test normal and oversized requests before enabling remote access.
- Low (P3-06): `backend/app/workers/process_runner.py:152` sets a deadline but awaits launcher creation at line 167 before checking it. A delayed launch exceeds the caller's timeout before cleanup starts. Use a controlled delayed-launch fixture and bound startup while preserving launcher cleanup before enabling CLI adapters.
- Devboard: `backend\.venv\Scripts\python.exe tools/devboard/devboard.py --check` → OK. The running `/api/status` reported all 11 Phase 1 tasks done, P2-01 next, 18 of 45 total tasks done including the two review follow-ups, and no warnings.
- Next: P2-01 (Ollama client and GPU slot), pending owner approval. P1-11 commit pending owner approval.

### 2026-12-21 — codex — P1-10
- Changed: Added the Proactor process runner with trusted argv, an explicit working directory, a minimal environment, and a shared byte budget for captured and streamed output. Starts a gated launcher with the base Python interpreter, assigns it to the Job Object, then releases worker argv. Assignment failure prevents worker startup. Added ADR-016 and installed Windows-only pywin32 312 in `backend/.venv` with owner approval.
- Tests: From `backend/`, `.venv\Scripts\python.exe -m pytest tests/test_process_runner.py -q --tb=short -W error` → 10 passed. Verified real process handles for Python descendants on event cancellation, coroutine cancellation, timeout, and normal exit. `.venv\Scripts\python.exe -m pytest -ra --tb=short -W error` → 337 passed, 1 skipped (Windows symlink privilege error 1314). `.venv\Scripts\ruff.exe check .` → passed. `.venv\Scripts\mypy.exe app` → no issues in 27 source files. `.venv\Scripts\python.exe -m pip check` → no broken requirements. Tests used local Python subprocesses. No provider adapters or endpoints were connected to the runner.
- Devboard: `backend\.venv\Scripts\python.exe tools/devboard/devboard.py --check` → OK. The running `/api/status` reported P1-10 done, P1-11 next, 17 of 43 tasks done, and no warnings.
- Next: P1-11 (Phase 1 demo and review), pending owner approval. P1-10 commit pending owner approval.

### 2026-12-21 — codex — P1-09
- Changed: Added the default-deny policy table, a scope-bound approval service with ten-minute expiry, and authenticated approval review and decision routes. Authorization rechecks the exact scope and current lease and consumes an approval atomically with its audit entry. Reused the SQLite writer reservation and project path guard. Current mock execution performs no protected I/O. No schema or dependency changes.
- Tests: From `backend/`, `.venv\Scripts\python.exe -m pytest tests/test_policy.py -q --tb=short -W error` → 15 passed. `.venv\Scripts\python.exe -m pytest -ra --tb=short -W error` → 327 passed, 1 skipped (Windows symlink privilege error 1314). `.venv\Scripts\ruff.exe check .` → passed. `.venv\Scripts\mypy.exe app` → no issues in 25 source files. Tests used temporary files and SQLite with no real runner or provider calls.
- Devboard: `backend\.venv\Scripts\python.exe tools/devboard/devboard.py --check` → OK. The running `/api/status` reported P1-09 done, P1-10 next, 16 of 43 tasks done, and no warnings.
- Next: P1-10 (Process runner with Job Object cancellation), pending owner approval. P1-09 commit pending owner approval.

### 2026-12-21 — codex — P1-08
- Changed: Added authenticated task creation, list, detail, and cancel routes. Direct task creation is idempotent and pins admitted jobs to MockWorker. SSE replays and polls SQLite events using an exclusive `Last-Event-ID` cursor and closes after the final event or session invalidation. Documented the API contract in `ARCHITECTURE.md`. No dependency or schema changes.
- Tests: From `backend/`, `.venv\Scripts\python.exe -m pytest tests/test_api_tasks.py -q --tb=short -W error` → 11 passed. `.venv\Scripts\python.exe -m pytest -ra --tb=short -W error` → 312 passed, 1 skipped (Windows symlink privilege error 1314). `.venv\Scripts\ruff.exe check .` → passed. `.venv\Scripts\mypy.exe app` → no issues in 22 source files. API checks ran in-process against temporary SQLite databases. Live proxy and provider checks were not run.
- Devboard: `backend\.venv\Scripts\python.exe tools/devboard/devboard.py --check` → OK. The running Devboard `/api/status` reported P1-08 done, P1-09 next, 15 of 43 tasks done, and no warnings.
- Next: P1-09 (Policy engine and approvals), pending owner approval. P1-08 commit pending owner approval.

### 2026-12-20 — codex — P1-07
- Changed: Added a worker protocol, a deterministic MockWorker, and an in-process dispatcher using the existing local SQLite lease. Starts after backend recovery when the database exists. Progress and terminal worker results include `mock: true`. Cancellation stops progress and ends in `CANCELLED`, and expired job deadlines end in `TIMED_OUT`. No schema or dependency changes.
- Tests: From `backend/`, `.venv\Scripts\python.exe -m pytest tests/test_dispatcher.py -q --maxfail=1 --tb=short -W error` → 9 passed. `.venv\Scripts\python.exe -m pytest -ra --tb=short -W error` → 301 passed, 1 skipped (Windows symlink privilege error 1314). `.venv\Scripts\ruff.exe check .` → passed. `.venv\Scripts\mypy.exe app` → no issues in 20 source files. Dispatcher tests used temporary SQLite databases and no provider calls.
- Devboard: `backend\.venv\Scripts\python.exe tools/devboard/devboard.py --check` → OK, 0 warnings. Parsed snapshot confirmed P1-07 done and P1-08 next.
- Next: P1-08 (Task API and SSE stream), pending owner approval. P1-07 commit pending owner approval.

### 2026-12-20 — codex — P1-06
- Changed: Added a SQLite queue with unique idempotency keys, transactional task events, and one lease per cloud or local pool. Worker updates are fenced by the current lease ID. Startup recovery interrupts persisted non-terminal tasks, and lease expiry releases the slot without retrying interrupted work. Added migration `0002` to preserve published revision `0001` (ADR-015).
- Tests: From `backend/`, `.venv\Scripts\python -m pytest tests/test_queue.py --tb=short -W error` → 10 passed. `.venv\Scripts\python -m pytest -ra --tb=short -W error` → 292 passed, 1 skipped (existing Windows symlink privilege limitation). `.venv\Scripts\ruff check .` → passed. `.venv\Scripts\mypy app` → no issues in 16 source files.
- Migration: On a temporary SQLite database, `.venv\Scripts\alembic upgrade 0001` and `.venv\Scripts\alembic upgrade head` → passed. `.venv\Scripts\alembic current` → `0002 (head)`. `.venv\Scripts\alembic check` → no new upgrade operations. Existing rows were preserved in the migration fixture. Owner runtime migration was not run.
- Devboard: `backend\.venv\Scripts\python tools/devboard/devboard.py --check` → OK, 0 warnings. Parsed snapshot confirmed P1-06 done, P1-07 next, and ADR-015 visible.
- Next: P1-07 (MockWorker and dispatcher loop), pending owner approval.

### 2026-12-20 — codex — P1-05
- Changed: Added typed task states and events, a pure transition table, and terminal-state classification. Covered every state and event pair, including interruption of tasks with cancellation pending.
- Tests: From `backend/`, `.venv\Scripts\python -m pytest tests/test_state_machine.py -W error` → 199 passed. `.venv\Scripts\python -m pytest -ra --tb=short -W error` → 282 passed, 1 skipped (existing Windows symlink privilege limitation). `.venv\Scripts\ruff check .` → passed. `.venv\Scripts\mypy app` → no issues in 14 source files.
- Devboard: `backend\.venv\Scripts\python tools/devboard/devboard.py --check` → OK, 0 warnings. Parsed snapshot confirmed P1-05 done and P1-06 next.
- Next: P1-06 (persistent queue, events, and recovery), pending owner approval.

### 2026-12-20 — codex — P1-04
- Changed: Added five-minute single-use console pairing, hashed 12-hour sessions with HttpOnly cookies, the API authentication and CSRF gate, session recovery and logout endpoints, and host-wide revocation. Used the existing session schema and dependencies.
- Tests: From `backend/`, `.venv\Scripts\python -m pytest tests/test_auth.py --tb=short` → 14 passed, including concurrent pairing, proxy-aware cookies, expiry, CSRF, and revocation. `.venv\Scripts\python -m pytest -ra --tb=short` → 83 passed, 1 skipped (existing Windows symlink privilege limitation). `.venv\Scripts\ruff check .` → passed. `.venv\Scripts\mypy app` → no issues in 12 source files. `.venv\Scripts\python -m app.main --help` → passed. Live HTTP and Tailscale checks not run (ASGI and proxy middleware tests used temporary SQLite databases).
- Devboard: `backend\.venv\Scripts\python tools/devboard/devboard.py --check` → OK, 0 warnings. Parsed snapshot confirmed P1-04 done and P1-05 next.
- Next: P1-05 (task state machine), pending owner approval.

### 2026-12-20 — codex — P1-03
- Changed: Added trusted project root registration using the existing SQLite projects table and project-ID lookups for Windows relative paths. Added credential-name, path syntax, canonical containment, reparse-point, and hard-link checks.
- Tests: From `backend/`, `.venv\Scripts\python -m pytest tests/test_paths.py -ra` → 51 passed, 1 skipped. `.venv\Scripts\python -m pytest -ra` → 69 passed, 1 skipped. `.venv\Scripts\ruff check .` → passed. `.venv\Scripts\mypy app` → no issues in 9 source files. Real junctions targeting directories inside and outside the test root passed, as did the hard-link test. The real symlink fixture was skipped because Windows returned permission error 1314. The simulated symlink metadata test passed.
- Devboard: `backend\.venv\Scripts\python tools/devboard/devboard.py --check` → OK, 0 warnings. Parsed snapshot confirmed P1-03 done and P1-04 next.
- Next: P1-04 (authentication, pairing, and sessions), pending owner approval.

### 2026-12-20 — codex — P1-02
- Changed: Added SQLAlchemy models with UUIDs, UTC timestamps, and monotonic task event IDs. Added a shared SQLite engine with WAL and foreign key enforcement plus Alembic baseline revision `0001`. Installed SQLAlchemy 2.1.10 and Alembic 1.20.1 in `backend/.venv` after owner approval.
- Tests: From `backend/`, `.venv\Scripts\python -m pytest tests/test_db.py` → 6 passed, including downgrade and re-upgrade on temporary databases. `.venv\Scripts\python -m pytest` → 18 passed. `.venv\Scripts\ruff check .` → passed. `.venv\Scripts\mypy app` → no issues in 6 source files. `.venv\Scripts\python -m pip check` → no broken requirements.
- Migration: With a temporary data directory, `.venv\Scripts\alembic upgrade head` → passed twice. `.venv\Scripts\alembic current` → `0001 (head)`. `.venv\Scripts\alembic check` → no new upgrade operations. Owner runtime migration: not run (verification used temporary databases).
- Devboard: `backend\.venv\Scripts\python tools/devboard/devboard.py --check` → OK, 0 warnings. Parsed snapshot confirmed P1-02 done and P1-03 next.
- Next: P1-03 (project registry and path guard), pending owner approval.

### 2026-12-20 — codex — P1-01
- Changed: Added Pydantic settings with environment, fixed-location TOML, and default precedence. FastAPI startup creates the runtime directory outside the repository. The CLI applies host and port settings and requires an explicit non-loopback flag with a warning (ADR-014).
- Tests: From `backend/`, `.venv\Scripts\python -m pytest tests/test_config.py` → 11 passed. `.venv\Scripts\python -m pytest` → 12 passed. `.venv\Scripts\ruff check .` → passed. `.venv\Scripts\mypy app` → no issues in 3 source files. `.venv\Scripts\python -m app.main --help` → passed. Live bind not tested (Uvicorn arguments and lifespan exercised without starting a server).
- Devboard: `backend\.venv\Scripts\python tools/devboard/devboard.py --check` → OK, 0 warnings. Parsed snapshot confirmed P1-01 done, P1-02 next, and ADR-014 visible.
- Next: P1-02 (database models and baseline migration), pending owner approval.

### 2026-12-20 — codex — P0-06
- Changed: Completed the owner-run CLI health checklist with version, help, sign-in status, and subscription review results.
- Owner results: `codex.cmd --version` → 0.179.0. `codex.cmd login status` → signed in with ChatGPT, exit 0. Top-level help lists sandbox and approval options, and exec help lists sandbox and JSONL options. `claude --version` → 2.1.353 after a session PATH update. `claude auth status --text` → Claude Pro sign-in, exit code not captured. Claude Code was not on PATH in a different shell, so the checklist includes an absolute-path help command.
- Owner help check: The Claude Code executable responded to `--help` by absolute path. The excerpt confirms print mode, stream JSON, permission mode, and tool options.
- Subscription review: The owner reported yes for both signed-in subscriptions on 2026-12-20. The owner's reply did not identify a specific provider clause.
- Tests: Version, help, and sign-in checks were run by the owner. Live worker smoke tests were not run (tracked in P3-05).
- Devboard: `backend\.venv\Scripts\python tools/devboard/devboard.py --check` → OK, 0 warnings. Parsed snapshot confirmed Phase 0 complete, Phase 1 current, and P1-01 next.
- Next: P1-01 (configuration and runtime paths), pending owner approval.

### 2026-12-20 — codex — P0-05
- Changed: Added the Windows Ollama benchmark and its measured report. Recommended `qwen3:1.7b` with `num_ctx=2048` as a provisional chat default based on latency, throughput, and observed VRAM.
- Tests: `backend\.venv\Scripts\python scripts/spike_ollama.py --help` → passed. `backend\.venv\Scripts\python -u scripts/spike_ollama.py --repeats 2` → 16 of 16 AC-powered trials completed on Ollama 0.40.25, all with timing and memory samples. `backend\.venv\Scripts\ruff check scripts/spike_ollama.py` → passed. `backend\.venv\Scripts\mypy --strict scripts/spike_ollama.py` → passed. Inline stream fixtures → 2 passed.
- Devboard: `backend\.venv\Scripts\python tools/devboard/devboard.py --check` → OK, 0 warnings. Parsed snapshot confirmed P0-05 done and P0-06 next.
- Next: P0-06 (owner-run CLI health checklist), pending owner approval.

### 2026-12-20 — codex — P0-04
- Changed: Added `scripts/doctor.ps1` with Windows executable discovery, local version probes, and availability-only checks for Ollama, Codex, and Claude. A missing tool does not make the doctor fail.
- Tests: `powershell -ExecutionPolicy Bypass -File scripts/doctor.ps1` → exit 0, 8 rows (4 VERSION, 1 OK, 3 MISSING). Inline PowerShell fixtures → 2 passed (all missing and mixed), confirming Store aliases are skipped and the availability-only tools are not executed.
- Devboard: `backend\.venv\Scripts\python tools/devboard/devboard.py --check` → OK, 0 warnings. Parsed snapshot confirmed P0-04 done and P0-05 next, with the P0-03 commit visible.
- Next: P0-05 (Ollama hardware spike), pending owner approval and owner-installed Ollama and models.

### 2026-12-20 — codex — P0-03
- Changed: Added the Vite, React, TypeScript, Tailwind, and Vitest skeleton, the dependency lockfile, and a loopback development proxy for `/api` and `/health`. Used bundled Node.js 24.24.0 and a temporary npm 11.6.2 CLI after owner approval.
- Tests: From `frontend/`, `npm test` → 1 passed. `npm run build` → strict TypeScript and Vite build passed, producing `frontend/dist`. A Node smoke check verified the resolved Vite proxy, production HTML, and generated Tailwind CSS. Live proxy smoke test: not run (no dev or backend server started).
- Devboard: `backend\.venv\Scripts\python tools/devboard/devboard.py --check` → OK, 0 warnings. Parsed snapshot confirmed P0-03 done and P0-04 next.
- Next: P0-04 (read-only environment doctor script), pending owner approval.

### 2026-12-20 — codex — P0-02
- Changed: Added the FastAPI backend skeleton, Uvicorn entry point, Python 3.12 package configuration, and health and loopback tests. Created `backend/.venv` with the bundled Windows Python 3.12.16 and installed the editable package with dev dependencies after owner approval.
- Tests: From `backend/`, `.venv\Scripts\python -m pytest` → 2 passed; `.venv\Scripts\ruff check .` → passed; `.venv\Scripts\mypy app` → no issues in 3 source files; `.venv\Scripts\python -m pip check` → no broken requirements. Pytest required sandbox approval for the Windows asyncio socket pair. Live HTTP smoke test: not run (ASGI and Uvicorn argument tests used without starting a server).
- Devboard: `backend\.venv\Scripts\python tools/devboard/devboard.py --check` → OK, 0 warnings. Parsed snapshot confirmed P0-02 done and P0-03 next.
- Next: P0-03 (frontend skeleton), pending owner approval.

### 2026-12-20 — claude — P0-01
- Changed: `git init -b main` (owner approved). Added .gitattributes (LF normalisation, CRLF for .ps1/.cmd/.bat) and .env.example (placeholders only). devboard: git fallback path for when git is not on PATH.
- Tests: `git check-ignore` → 12/12 sensitive/runtime paths ignored (.env, .env.local, venv, node_modules, dist, *.db, *.db-wal, logs, *.pem, *.key, .claude/settings.local.json, __pycache__); 15/15 source/doc paths stay tracked (incl. .env.example). Secret scan of the 14 files to commit (API key/token/private key patterns, emails, user paths, IPs) → no hits. `python tools/devboard/devboard.py --check` → OK, 0 warnings; git detected ("no commits yet").
- Commit: owner approved; `a4ecba6` "docs: add project plan, shared agent docs and devboard" (14 files). P0-01 → done.
- Next: P0-02 (backend skeleton). Do not start until the owner approves.

### 2026-12-20 — claude — P0-00
- Changed: Created AGENTS.md, CLAUDE.md, ARCHITECTURE.md, TASKS.md, PROGRESS.md, DECISIONS.md (ADR-001..013), README.md, .gitignore, tools/devboard/, scripts/devboard.ps1. Architecture review approved by owner.
- Tests: `python tools/devboard/devboard.py --check` → OK, 0 warnings (8 phases, 43 tasks, 13 ADRs). Negative test with a malformed TASKS.md/PROGRESS.md → 12 warnings, exit 1 (found and fixed a UTF-8 BOM bug). HTTP smoke: `/` 200, `/api/status` 200, foreign Host header 403, unknown path 404. Browser rendering not checked by the agent. No app tests exist yet.
- Next: P0-01 (git init, needs owner approval)
