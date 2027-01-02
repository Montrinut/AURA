# TASKS

Format is defined in `AGENTS.md` §6. Pick the first `todo` task whose
dependencies are all `done`. Never reuse IDs. Add new tasks at the end of
their phase with the next free number.

## Phase 0 — Setup & spike

### P0-00 Shared documentation system and dev dashboard
- status: done
- owner: claude
- depends_on: -
- goal: Create AGENTS/CLAUDE/ARCHITECTURE/TASKS/PROGRESS/DECISIONS/README and the zero-dependency devboard.
- files: AGENTS.md, CLAUDE.md, ARCHITECTURE.md, TASKS.md, PROGRESS.md, DECISIONS.md, README.md, .gitignore, tools/devboard/, scripts/devboard.ps1
- acceptance:
  - All listed docs exist and follow AGENTS.md §6 formats.
  - `python tools/devboard/devboard.py --check` parses all docs with zero warnings.
  - Dashboard serves on 127.0.0.1:8765 and works without a git repo.
- verify: `python tools/devboard/devboard.py --check`

### P0-01 Initialize git repository
- status: done
- owner: claude
- depends_on: P0-00
- goal: Turn the folder into a git repo with a sane .gitignore and an env template.
- files: .gitignore, .env.example, .gitattributes
- acceptance:
  - `git init` done with owner approval; default branch `main`.
  - `.gitignore` covers venvs, node_modules, dist, `.env`, SQLite files, logs.
  - `.env.example` contains only placeholder, non-secret keys.
  - `.gitattributes` normalises line endings (`* text=auto`, `*.ps1 text eol=crlf`).
  - First commit contains docs only, made after owner approval.
- verify: `git status --short`
- notes: git init done 2026-12-20 (owner approved). .gitignore and secret scan verified. Initial commit a4ecba6 made after owner approval (author identity from global git config, kept by owner's choice). Git is installed at C:\Program Files\Git\cmd but not on PowerShell PATH.

### P0-02 Backend skeleton and quality tooling
- status: done
- owner: codex
- depends_on: P0-01
- goal: Minimal FastAPI app with lint, typecheck, and test tooling.
- files: backend/pyproject.toml, backend/app/__init__.py, backend/app/main.py, backend/app/config.py, backend/tests/test_health.py
- acceptance:
  - Python 3.12 venv in `backend/.venv`; deps pinned with lower/upper bounds.
  - `GET /health` returns `{"status":"ok"}` and nothing sensitive.
  - ruff, mypy (strict on `app/`), pytest configured in pyproject.
  - Server binds 127.0.0.1 by default.
- verify: `cd backend; .venv\Scripts\python -m pytest; .venv\Scripts\ruff check .; .venv\Scripts\mypy app`
- notes: FastAPI provides the ASGI health endpoint; Uvicorn serves the app on loopback. From `backend/`, run `.venv\Scripts\python -m app.main` to start it. Tests exercise ASGI and assert the Uvicorn bind arguments without starting the server.

### P0-03 Frontend skeleton
- status: done
- owner: codex
- depends_on: P0-01
- goal: Vite + React + TypeScript + Tailwind skeleton with Vitest.
- files: frontend/package.json, frontend/package-lock.json, frontend/index.html, frontend/tsconfig.json, frontend/vite.config.ts, frontend/src/main.tsx, frontend/src/App.tsx, frontend/src/index.css, frontend/src/App.test.tsx
- acceptance:
  - `npm run build` produces `frontend/dist`.
  - `npm test` runs one passing Vitest test.
  - Dev server proxies `/api` and `/health` to 127.0.0.1:8000.
  - No UI beyond a placeholder page labelled "AURA (skeleton)".
- verify: `cd frontend; npm test; npm run build`
- notes: React defines the UI components. React DOM mounts them in the browser. Vite compiles Tailwind at build time and serves locally with `npm run dev`.

### P0-04 Read-only environment doctor script
- status: done
- owner: codex
- depends_on: P0-01
- goal: `scripts/doctor.ps1` reports versions/availability of required tools without installing anything.
- files: scripts/doctor.ps1
- acceptance:
  - Checks python, node, git, ollama, nvidia-smi, codex, claude, tailscale.
  - Prints OK / MISSING / VERSION per tool and exits 0 even if optional tools are missing.
  - Never installs, logs in, or prints credentials or environment dumps.
- verify: `powershell -ExecutionPolicy Bypass -File scripts/doctor.ps1`
- notes: Probes local versions where supported and checks only availability for Ollama, Codex, and Claude. Windows Store aliases are skipped. Python can fall back to the backend venv if no usable PATH entry is found.

### P0-05 Ollama hardware spike
- status: done
- owner: codex
- depends_on: P0-04
- goal: Measure real Qwen3 4B (and 1.7B) latency and memory on the target laptop.
- files: docs/spikes/ollama-spike.md, scripts/spike_ollama.py
- acceptance:
  - Script measures time-to-first-token, tokens/sec, VRAM/RAM peak for Thai and English prompts with `think=false`, num_ctx 2048/4096.
  - Results recorded with Ollama version, model tag, driver version, AC/battery.
  - Owner ran the model pull themselves; no numbers are estimated.
  - Recommendation for default model and num_ctx written.
- verify: `python scripts/spike_ollama.py --help`
- notes: The owner installed Ollama and pulled both models. The 16 AC-powered measurements and provisional chat default are recorded in docs/spikes/ollama-spike.md.

### P0-06 Owner-run CLI health checklist
- status: done
- owner: codex
- depends_on: P0-04
- goal: Document and record the results of the owner manually checking Codex and Claude Code CLI login/health.
- files: docs/spikes/cli-health.md
- acceptance:
  - Records `--version` and relevant `--help` output (non-interactive flags, JSON output, sandbox/permission flags) for each installed CLI.
  - Records whether the owner's subscription terms allow this automation (owner's own check).
  - Unavailable CLIs are marked so and mock mode remains the default.
- verify: `-`
- notes: Owner confirmed versions, sign-ins, and relevant help options for both CLIs and reported that both signed-in subscriptions permit the planned CLI automation. Mock mode remains the default.

## Phase 1 — Local backend foundation

### P1-01 Configuration and runtime paths
- status: done
- owner: codex
- depends_on: P0-02
- goal: Pydantic settings with precedence env > `%LOCALAPPDATA%\AURA\config.toml` > defaults.
- files: backend/app/config.py, backend/app/main.py, backend/pyproject.toml, backend/tests/test_config.py, backend/tests/test_health.py, .env.example, ARCHITECTURE.md, DECISIONS.md
- acceptance:
  - Data dir defaults to `%LOCALAPPDATA%\AURA`, overridable; created on startup.
  - Host defaults to 127.0.0.1; non-loopback host requires an explicit flag and logs a warning.
  - Config never contains or logs secrets.
- verify: `cd backend; .venv\Scripts\python -m pytest tests/test_config.py`
- notes: Pydantic is declared as a direct dependency for settings validation and was already installed via FastAPI. `python -m app.main` applies configured host and port. ADR-014 records the explicit startup flag required for a non-loopback bind.

### P1-02 Database models and baseline migration
- status: done
- owner: codex
- depends_on: P1-01
- goal: SQLAlchemy 2.x models for all plan §7 tables plus sessions; Alembic baseline; WAL mode.
- files: backend/app/db/, backend/alembic.ini, backend/alembic/, backend/pyproject.toml, backend/tests/test_db.py
- acceptance:
  - `alembic upgrade head` creates all tables and indexes `tasks(state)`, `task_events(task_id, id)`.
  - WAL mode and foreign keys enabled on every connection.
  - Tests use a temporary database.
- verify: `cd backend; .venv\Scripts\python -m pytest tests/test_db.py`
- notes: SQLAlchemy defines the ORM models and SQLite connection policy. Alembic applies the versioned schema under ADR-003. From `backend/`, run `.venv\Scripts\alembic upgrade head` to migrate `aura.db` in the configured runtime directory.

### P1-03 Project registry and path guard
- status: done
- owner: codex
- depends_on: P1-02
- goal: Register allowed project roots and resolve file paths safely on Windows.
- files: backend/app/security/__init__.py, backend/app/security/paths.py, backend/app/projects.py, backend/tests/test_paths.py
- acceptance:
  - Rejects traversal, out-of-root, UNC, `\\?\`, ADS, reserved device names, 8.3 short names, junctions/symlinks.
  - Blocks secret files (`.env*`, `*.pem`, `*.key`, `id_*`, credential dirs).
  - Project paths come from the registry by project ID, never from LLM text.
  - Security fixtures create real junctions in a temp dir (skipped with reason if not permitted).
- verify: `cd backend; .venv\Scripts\python -m pytest tests/test_paths.py`
- notes: The registry resolves existing paths by active project ID. Real junction and hard-link fixtures passed. Windows denied creation of a real symbolic link (1314), and the simulated symlink metadata check passed.

### P1-04 Authentication: pairing and sessions
- status: done
- owner: codex
- depends_on: P1-02
- goal: One-time pairing code → hashed session in DB → HttpOnly cookie; CSRF on mutations.
- files: backend/app/security/auth.py, backend/app/api/__init__.py, backend/app/api/auth.py, backend/app/main.py, backend/tests/test_auth.py, backend/tests/test_config.py, ARCHITECTURE.md
- acceptance:
  - Pairing code is single-use, expires (default 5 min), printed only on host console.
  - Cookie is HttpOnly, SameSite=Strict, Secure when served over HTTPS.
  - All `/api/v1/*` except pairing require a valid session; mutations require CSRF header.
  - Revoke command invalidates sessions; CORS has no wildcard.
- verify: `cd backend; .venv\Scripts\python -m pytest tests/test_auth.py`
- notes: The interactive entry point issues the pairing code after database migration. The host command `python -m app.main --revoke-sessions` revokes active sessions without starting a server. Authentication uses the existing sessions table and standard library primitives.

### P1-05 Task state machine
- status: done
- owner: codex
- depends_on: P0-02
- goal: Pure transition table for task states per ARCHITECTURE.md §4.
- files: backend/app/execution/__init__.py, backend/app/execution/state_machine.py, backend/tests/test_state_machine.py
- acceptance:
  - Every allowed transition tested; every illegal transition raises.
  - Terminal states have no outgoing transitions; no I/O in the module.
- verify: `cd backend; .venv\Scripts\python -m pytest tests/test_state_machine.py`
- notes: Covers all 196 state and event pairs (27 allowed). Cancellation in progress can complete or be interrupted by crash recovery. A repeated cancellation request is invalid at the state machine boundary.

### P1-06 Persistent queue, events and recovery
- status: done
- owner: codex
- depends_on: P1-02, P1-05
- goal: SQLite-backed queue with leases, idempotency keys, events written atomically with transitions, crash recovery.
- files: backend/app/execution/queue.py, backend/app/execution/events.py, backend/app/db/models.py, backend/alembic/versions/0002_queue_leases.py, backend/app/main.py, backend/tests/test_queue.py, backend/tests/test_db.py, ARCHITECTURE.md, DECISIONS.md
- acceptance:
  - Duplicate idempotency key returns the existing task.
  - On startup, non-terminal tasks become INTERRUPTED and are not rerun.
  - Lease expiry is detected; concurrency limits enforced (1 cloud, 1 local).
- verify: `cd backend; .venv\Scripts\python -m pytest tests/test_queue.py`
- notes: Run `alembic upgrade head` to apply the queue schema to an existing database. Revision `0001` is preserved under ADR-015. Leases expire after 30 seconds by default. The dispatcher owns worker cleanup and renewal scheduling in P1-07.

### P1-07 MockWorker and dispatcher loop
- status: done
- owner: codex
- depends_on: P1-06
- goal: Worker protocol + MockWorker simulating progress, success, error, timeout, and cancel.
- files: backend/app/workers/__init__.py, backend/app/workers/base.py, backend/app/workers/mock.py, backend/app/execution/dispatcher.py, backend/app/execution/queue.py, backend/app/execution/events.py, backend/app/main.py, backend/tests/test_dispatcher.py
- acceptance:
  - Mock results are labelled as mock in result payloads.
  - Cancel moves task to CANCELLED and stops emission; timeout → TIMED_OUT.
- verify: `cd backend; .venv\Scripts\python -m pytest tests/test_dispatcher.py`
- notes: The backend lifespan dispatches READY tasks requesting `auto` or `mock` through the local lease. Progress and terminal worker results are stored in task events.

### P1-08 Task API and SSE stream
- status: done
- owner: codex
- depends_on: P1-04, P1-07
- goal: Task REST endpoints and resumable SSE per plan §7.
- files: backend/app/api/tasks.py, backend/app/api/events.py, backend/app/execution/queue.py, backend/app/main.py, backend/tests/test_api_tasks.py, ARCHITECTURE.md
- acceptance:
  - POST creates task (202 + task_id); GET list/detail; POST cancel.
  - SSE resumes from `Last-Event-ID` with no gaps or duplicates.
  - Unauthenticated requests get 401.
- verify: `cd backend; .venv\Scripts\python -m pytest tests/test_api_tasks.py`
- notes: Direct task creation pins `auto` and `mock` to MockWorker. SSE uses existing SQLite events and requires an active session throughout the stream. No new dependencies.

### P1-09 Policy engine and approvals
- status: done
- owner: codex
- depends_on: P1-03, P1-06
- goal: Default-deny policy table (plan §11) and scope-hash approvals with expiry.
- files: backend/app/security/policy.py, backend/app/security/approvals.py, backend/app/api/approvals.py, backend/app/db/engine.py, backend/app/execution/queue.py, backend/app/main.py, backend/tests/test_policy.py, ARCHITECTURE.md
- acceptance:
  - Unknown tool/action denied. Disabled actions (delete, install, email, shell, admin) always denied.
  - Approval bound to SHA-256 of task, action, worker, file/data scope; scope change invalidates it.
  - Denied/expired approvals never execute; every decision audit-logged.
- verify: `cd backend; .venv\Scripts\python -m pytest tests/test_policy.py`
- notes: The gate checks the active lease and revalidates paths before consuming a scope-bound approval once. Existing mock tasks perform no protected I/O. No schema or dependency changes.

### P1-10 Process runner with Job Object cancellation
- status: done
- owner: codex
- depends_on: P0-02
- goal: Bounded async subprocess runner with streaming, timeout, max output, tree-kill.
- files: backend/app/workers/process_runner.py, backend/app/workers/_process_launcher.py, backend/tests/test_process_runner.py, backend/pyproject.toml, ARCHITECTURE.md, DECISIONS.md
- acceptance:
  - `shell=False`, explicit argv, explicit cwd and minimal env.
  - Concurrent stdout/stderr reads; output truncated at max bytes with a flag.
  - Cancel/timeout kills grandchildren (test spawns python → python → sleep).
  - Test documents the Proactor event loop requirement.
- verify: `cd backend; .venv\Scripts\python -m pytest tests/test_process_runner.py`
- notes: Adds pywin32 on Windows for mandatory Job Object containment (ADR-016). The runner is internal and has no worker or API integration yet.

### P1-11 Phase 1 demo and review
- status: done
- owner: codex
- depends_on: P1-08, P1-09, P1-10
- goal: End-to-end demo: pair → create mock task → approval → SSE → result; restart recovery.
- files: scripts/start.ps1, README.md, backend/app/api/tasks.py, backend/app/execution/dispatcher.py, backend/app/execution/events.py, backend/app/execution/queue.py, backend/app/security/approvals.py, backend/app/security/policy.py, backend/tests/test_phase1_demo.py, ARCHITECTURE.md
- acceptance:
  - Documented demo steps work on the owner's machine.
  - Full test suite, lint, typecheck pass; Prompt F review done and issues triaged.
- verify: `cd backend; .venv\Scripts\python -m pytest`
- notes: Verified the startup script on PowerShell 7 and the complete demo over loopback HTTP with a separate SQLite database. Prompt F follow-ups are tracked in P3-06 and P4-07.

## Phase 2 — Local chat & planner

### P2-01 Ollama client and GPU slot
- status: done
- owner: codex
- depends_on: P1-11, P0-05
- goal: Async Ollama client (chat, streaming, structured format) guarded by the GpuSlot lock.
- files: backend/app/workers/ollama.py, backend/app/monitoring/__init__.py, backend/app/monitoring/gpu_slot.py, backend/app/config.py, backend/app/main.py, backend/pyproject.toml, backend/tests/test_ollama.py, backend/tests/test_config.py, ARCHITECTURE.md
- acceptance:
  - Uses model, num_ctx, keep_alive, think from config; tests use a fake HTTP server.
  - Clear error when Ollama is down; no retries storm.
- verify: `cd backend; .venv\Scripts\python -m pytest tests/test_ollama.py`
- notes: Promotes the existing HTTPX test dependency to runtime for asynchronous HTTP and streamed responses.

### P2-02 Planner schema and validation
- status: done
- owner: codex
- depends_on: P2-01
- goal: Pydantic plan schema (plan §8) with enums, max 3 steps, DAG check, one repair attempt.
- files: backend/app/schemas/__init__.py, backend/app/schemas/plan.py, backend/app/agents/__init__.py, backend/app/agents/planner.py, backend/app/workers/ollama.py, backend/app/main.py, backend/tests/test_planner.py, ARCHITECTURE.md
- acceptance:
  - Malformed JSON, unknown worker/tool/project, cycles are rejected.
  - After failed repair → clarification response, never execution.
- verify: `cd backend; .venv\Scripts\python -m pytest tests/test_planner.py`
- notes: Planner emits proposals only. Available project IDs, tools, and worker hints are supplied by trusted callers. No new dependencies.

### P2-03 Tool registry with scoped local tools
- status: done
- owner: codex
- depends_on: P1-09
- goal: Registry with `get_system_status` and `list_project_files` (scoped by path guard).
- files: backend/app/tools/, backend/app/projects.py, backend/app/security/approvals.py, backend/app/main.py, backend/pyproject.toml, backend/tests/test_tools.py, ARCHITECTURE.md
- acceptance:
  - Unregistered tools cannot run; every tool call passes policy.
  - System status uses psutil (+ nvidia-smi if present), no admin rights.
- verify: `cd backend; .venv\Scripts\python -m pytest tests/test_tools.py`
- notes: Adds psutil for read-only CPU and physical-memory metrics from the current host.

### P2-04 Chat API and conversation context
- status: done
- owner: codex
- depends_on: P2-02, P2-03
- goal: Conversation/message endpoints, recent-messages + summary context, auto/manual worker selection.
- files: backend/app/api/chat.py, backend/app/agents/orchestrator.py, backend/app/agents/planner.py, backend/app/db/models.py, backend/app/execution/dispatcher.py, backend/app/execution/events.py, backend/app/main.py, backend/app/tools/registry.py, backend/app/workers/base.py, backend/app/workers/local_tools.py, backend/alembic/versions/0003_chat_context.py, backend/tests/test_chat.py, ARCHITECTURE.md
- acceptance:
  - Simple chat answered locally; action intents produce plans that go through policy.
  - Works with cloud workers offline; no chain-of-thought stored.
- verify: `cd backend; .venv\Scripts\python -m pytest tests/test_chat.py`
- notes: Ordinary replies use local Ollama. Available local actions pass policy before queueing and again at invocation. Manual cloud action selection reports unavailable until provider adapters exist. Migration 0003 adds conversation summaries, per-conversation message idempotency, and persisted tool names.

### P2-05 Thai/English routing fixtures
- status: done
- owner: codex
- depends_on: P2-04
- goal: At least 20 TH/EN prompts with expected intent/tool/worker outcomes.
- files: evals/datasets/routing_basic.jsonl, backend/tests/test_routing_fixtures.py
- acceptance:
  - Deterministic tests with recorded LLM outputs; optional live run against real Ollama reports actual accuracy.
- verify: `cd backend; .venv\Scripts\python -m pytest tests/test_routing_fixtures.py`
- notes: Includes 12 Thai and 12 English prompts with authored model-response recordings. Set `AURA_TEST_LIVE_ROUTING=1` and run the live pytest case with `-s -k live_ollama_routing` to report measured exact-match accuracy.

### P2-06 Make the planner tolerate small-model flag errors
- status: done
- owner: claude
- depends_on: P2-05
- goal: Stop valid chat and system-status intents from falling back to the clarification question because the local model sets requires_clarification inconsistently.
- files: backend/app/agents/planner.py, backend/tests/test_planner.py
- acceptance:
  - A proposal whose only contradiction is requires_clarification=true with a reply or steps and no question is accepted after the flag is cleared; every other invalid proposal is still rejected.
  - The repair prompt names the validation problem. The system prompt states when to ask and gives three examples.
  - Existing planner and routing-fixture tests pass; a live probe against the local model is recorded with its results.
- verify: `cd backend; .venv\Scripts\python -m pytest tests/test_planner.py tests/test_routing_fixtures.py tests/test_chat.py`
- notes: Found when the owner's chat answered "สวัสดี" and "สถานะระบบ" with the clarification question. The live probe showed correct intents with the wrong flag. The normalisation does not touch the catalog, tool, or policy checks. Live probe on qwen3:1.7b over 10 Thai and English messages, 3 runs per prompt: the original prompt chose the right intent 19/30 times and passed validation first time 26/30; the shipped prompt (rule plus three JSON-shape examples) chose 30/30 and passed first time 30/30. Alternatives that added a language rule or removed the chat example scored worse (21/30 and 15/30). Replies matched the user's language 14/18 times, so Thai/English language drift on this small model remains; that was not fixed. The probe scripts were scratch files and are not in the repo.

### P2-07 Separate local chat replies from read-only action routing
- status: done
- owner: codex
- depends_on: P2-05, P2-06, P4-10
- goal: Improve live routing accuracy and contextual follow-ups on Qwen3 1.7B.
- files: backend/app/agents/, backend/tests/, frontend/e2e/serve_fixture.py
- acceptance:
  - Compare exact routing on the same 24 cases and model before and after.
  - Verify Thai and English chat, conversation recall, and system-status results through the real browser.
  - Generated conversation replies cannot queue an action. Recognized actions still require a valid catalog and policy decision.
- verify: `cd backend; .venv\Scripts\python -m pytest` plus live routing evaluation and Playwright.
- notes: Qwen3 1.7B with Ollama 0.40.25 matched 9/24 exact routing cases before and 24/24 after. Supported read actions are recognized by deterministic rules. Live browser checks confirmed label recall and Thai questions within one conversation. The model's VRAM explanation remained imprecise.

### P2-08 Recognize shorthand and follow-up requests for host metrics
- status: done
- owner: codex
- depends_on: P2-07
- goal: Route Thai shorthand and follow-up requests for current host metrics without requiring a particular phrasing.
- files: backend/app/agents/chat_intent.py, backend/app/agents/planner.py, backend/tests/test_planner.py, backend/tests/test_chat.py
- acceptance:
  - The reported CPU shorthand and follow-up show real task results.
  - Definitions and negated requests stay conversational. Capability questions describe the active read-only tools.
- verify: `cd backend; .venv\Scripts\python -m pytest` and a local browser verification.
- notes: Verified both reported Thai phrases in one browser conversation. The CPU meter rendered for both. A definition stayed conversational and the capability answer listed registered read-only operations.

## Phase 3 — Official CLI workers

### P3-01 Isolated workspace export
- status: done
- owner: codex
- depends_on: P2-05
- goal: Copy only approved files into `%LOCALAPPDATA%\AURA\workspaces\<task_id>` and record the manifest (sha256).
- files: backend/app/execution/workspace.py, backend/tests/test_workspace.py
- acceptance:
  - Secret/blocked files never copied; manifest equals approved scope exactly.
  - Cleanup after task with retention option.
- verify: `cd backend; .venv\Scripts\python -m pytest tests/test_workspace.py`
- notes: Internal context manager exports a trusted approved path-and-digest list, writes the matching manifest, and cleans up by default. Provider execution is outside this task.

### P3-02 Trusted executable resolution and health checks
- status: done
- owner: codex
- depends_on: P1-10, P0-06
- goal: Resolve codex/claude binaries (incl. npm .cmd shims → node + entry js) and report health states.
- files: backend/app/workers/resolve.py, backend/tests/test_resolve.py, ARCHITECTURE.md
- acceptance:
  - Never executes via cmd.exe; health returns available/auth_required/unavailable/unknown honestly.
- verify: `cd backend; .venv\Scripts\python -m pytest tests/test_resolve.py`
- notes: Resolution requires backend-supplied trusted installation roots. Health behavior was verified with fixtures. Provider adapter wiring and live smoke tests are tracked separately.

### P3-03 Codex adapter
- status: done
- owner: codex
- depends_on: P3-01, P3-02, P3-06
- goal: Read-only `codex exec --json` adapter with JSONL parsing and error normalisation.
- files: backend/app/workers/codex.py, backend/tests/fixtures/codex/, backend/tests/test_codex.py
- acceptance:
  - Flags verified against installed `--help`; unknown events stored redacted.
  - Auth failure, rate limit, timeout map to clear error codes.
- verify: `cd backend; .venv\Scripts\python -m pytest tests/test_codex.py`
- notes: Verified flags using local Codex CLI 0.179.0 help. The internal adapter requires a task lease and a backend-supplied approved workspace context. Dispatcher registration and live smoke testing are outside this task.

### P3-04 Claude Code adapter
- status: done
- owner: codex
- depends_on: P3-01, P3-02, P3-06
- goal: `claude -p --output-format stream-json` adapter with restricted allowed tools.
- files: backend/app/workers/claude.py, backend/tests/fixtures/claude/, backend/tests/test_claude.py
- acceptance:
  - No bypass permission flags anywhere; read-only tool allowlist.
  - Errors normalised like Codex adapter.
- verify: `cd backend; .venv\Scripts\python -m pytest tests/test_claude.py`
- notes: Verified the CLI flags with local Claude Code 2.1.353 help. The internal adapter uses a leased request and a backend-authorized workspace context. Dispatcher registration and live smoke testing are outside this task.

### P3-05 Manual read-only smoke tests
- status: done
- owner: codex
- depends_on: P3-03, P3-04
- goal: Owner-approved real run of each available CLI on a synthetic repo.
- files: docs/spikes/cli-smoke.md
- acceptance:
  - Run only with explicit owner approval; results recorded verbatim; unavailable workers shown disabled.
- verify: `-`
- notes: Claude Code matched the synthetic fixture. Codex reported success twice without returning the expected fixture value and remains disabled pending P3-07. Both workers remain unregistered in the dispatcher.

### P3-06 Bound worker startup deadline
- status: done
- owner: codex
- depends_on: P1-10
- goal: Apply the worker timeout and cancellation to launcher startup before CLI integration.
- files: backend/app/workers/process_runner.py, backend/tests/test_process_runner.py
- acceptance:
  - A delayed subprocess startup obeys the configured deadline and leaves no launcher or worker running.
- verify: `cd backend; .venv\Scripts\python -m pytest tests/test_process_runner.py`
- notes: Startup and execution share one deadline. Startup cancellation reaps the launcher before returning. An in-progress synchronous Windows call cannot be preempted by asyncio.

### P3-07 Diagnose Codex read-only smoke mismatch
- status: done
- owner: codex
- depends_on: P3-05
- goal: Diagnose the Codex adapter's successful exit without the expected content from the approved synthetic workspace.
- files: docs/spikes/cli-smoke.md
- acceptance:
  - Establish the cause with sanitized evidence from an owner-approved synthetic smoke run.
  - Keep Codex disabled unless it returns the expected fixture value under the read-only policy.
- verify: `-`
- notes: The CLI reported a failed README command without a command exit code or output, then completed the turn. A no-tool control passed. AURA classified the completed turn as success. Codex remains disabled pending P3-08.

### P3-08 Resolve Codex read-only file-read failure
- status: done
- owner: codex
- depends_on: P3-07
- goal: Supply approved workspace text to Codex through stdin without weakening the read-only policy.
- files: backend/app/execution/workspace.py, backend/app/workers/codex.py, backend/app/workers/process_runner.py, backend/app/workers/_process_launcher.py, backend/tests/test_codex.py, backend/tests/test_process_runner.py, ARCHITECTURE.md, DECISIONS.md, docs/spikes/cli-smoke.md
- acceptance:
  - Capture sanitized evidence for the command failure and verify the expected file value on an explicitly approved read-only smoke run.
  - Cover the observed completed-turn and failed-read sequence with a regression test if adapter behavior changes.
  - Send only bounded, digest-verified text files from the trusted export approval list through stdin.
- verify: `cd backend; .venv\Scripts\python -m pytest tests/test_codex.py`
- notes: The Codex adapter sends only the export's digest-verified text as bounded stdin. The live synthetic test matched the README value and excluded an unapproved file. Direct file reads remain unverified under this policy. Dispatcher registration is separate.

## Phase 4 — Mobile PWA & remote connection

### P4-01 App shell, auth screen and API client
- status: done
- owner: codex
- depends_on: P1-11, P0-03
- goal: Responsive shell with bottom nav (Chat/Tasks/Resources/Settings), pairing screen, typed API client.
- files: frontend/src/, frontend/index.html
- acceptance:
  - CSRF header on mutations; session expiry handled; dark/light theme.
- verify: `cd frontend; npm test; npm run build`
- notes: Pairing and session recovery use the existing cookie API. The CSRF token stays in memory and the theme preference is stored locally. The four destinations provide shell navigation; their content is tracked in subsequent tasks.

### P4-02 Chat, tasks, task detail and approvals screens
- status: done
- owner: codex
- depends_on: P4-01, P2-04
- goal: Real event-driven screens with SSE reconnect and approval cards showing exact scope.
- files: frontend/src/pages/, frontend/src/components/, frontend/src/App.tsx, frontend/src/api.ts, frontend/src/index.css
- acceptance:
  - SSE resumes after reconnect without duplicate tasks; no fabricated metrics.
- verify: `cd frontend; npm test; npm run build`
- notes: Task detail uses the existing resumable SSE endpoint. The task list and pending approvals refresh through their REST endpoints. The UI shows only information exposed by the backend.

### P4-03 Resources and settings screens
- status: done
- owner: codex
- depends_on: P4-01, P2-03
- goal: CPU/RAM/GPU/VRAM, worker availability (known/estimated/unknown), workspaces, CLI health.
- files: frontend/src/pages/, frontend/src/App.tsx, frontend/src/index.css, backend/app/api/dashboard.py, backend/app/main.py, backend/app/workers/ollama.py, backend/tests/test_auth.py, backend/tests/test_ollama.py, ARCHITECTURE.md, DECISIONS.md
- acceptance:
  - Unknown values shown as unknown; mock data visibly labelled.
- verify: `cd frontend; npm test; npm run build`
- notes: Authenticated read-only snapshots expose available telemetry, the configured model, registered workspace names, and worker status. Missing quota and unprobed CLI health display as unknown. Mock Worker is labelled and unregistered cloud workers remain disabled.

### P4-04 Serve PWA from backend; service worker
- status: done
- owner: codex
- depends_on: P4-02, P4-03
- goal: FastAPI serves `frontend/dist`; manifest + service worker caching app shell only.
- files: backend/app/api/pwa.py, backend/app/main.py, backend/tests/test_pwa.py, frontend/index.html, frontend/package.json, frontend/public/, frontend/scripts/, frontend/src/main.tsx, frontend/src/service-worker.test.js, ARCHITECTURE.md, DECISIONS.md
- acceptance:
  - Authenticated API responses never cached by the service worker.
- verify: `cd backend; .venv\Scripts\python -m pytest`
- notes: The build generates an exact, versioned shell cache list. FastAPI serves only explicit public shell routes. Worker installation uses credential-free requests, and only listed GET URLs use the cache.

### P4-05 Tailscale serve guide and backup/retention
- status: done
- owner: codex
- depends_on: P4-04, P4-07
- goal: Document `tailscale serve` setup; implement SQLite backup and log retention.
- files: docs/security.md, backend/app/maintenance.py, backend/app/config.py, backend/tests/test_maintenance.py, backend/tests/test_config.py, ARCHITECTURE.md, DECISIONS.md
- acceptance:
  - No public exposure; guide tested by owner on their phone off-LAN.
  - Backup uses SQLite backup API; retention configurable.
- verify: `cd backend; .venv\Scripts\python -m pytest`
- notes: Backup and configurable retention were verified with synthetic storage. The owner accessed authenticated AURA Chat over Tailscale Serve on an iPhone using 4G. With Tailscale disconnected, Safari could not reach `/health`. Fresh pairing was not separately confirmed during this phone check.

### P4-06 Playwright E2E and MVP acceptance
- status: done
- owner: codex
- depends_on: P4-05, P4-08
- goal: Desktop + iPhone-size E2E of the MVP workflow; run plan §13 acceptance table.
- files: frontend/e2e/, frontend/playwright.config.ts, frontend/package.json, frontend/package-lock.json
- acceptance:
  - Phone assigns task → approval → worker runs → result; reload keeps state.
- verify: `cd frontend; npx playwright test`
- notes: Playwright is a development-only dependency for browser automation. Desktop and iPhone-size Chromium passed the full mock approval flow from PWA submission through persisted result, including SSE resume and reload. See frontend/e2e/README.md for the plan §13 verification matrix and later-phase criteria.

### P4-07 Bound task request bodies before parsing
- status: done
- owner: codex
- depends_on: P4-04
- goal: Limit task creation request bytes before JSON parsing in remote mode.
- files: backend/app/api/tasks.py, backend/tests/test_api_tasks.py, ARCHITECTURE.md
- acceptance:
  - Normal task requests still work and requests over the cap return 413 before validation.
  - The cap applies both with and without Content-Length.
- verify: `cd backend; .venv\Scripts\python -m pytest tests/test_api_tasks.py`
- notes: The task creation route enforces 128 KiB on local and remote requests. It rejects an oversized declared length early and enforces the same limit on actual incoming bytes.

### P4-08 Submit approval-required work from the PWA
- status: done
- owner: codex
- depends_on: P4-02, P4-07
- goal: Add a PWA path for a paired user to submit an approval-required MVP task through the existing API.
- files: frontend/src/pages/TasksPage.tsx, frontend/src/api.ts, frontend/e2e/
- acceptance:
  - A paired user can submit an approval-required task from the mobile PWA, and it remains waiting until the displayed scope is approved.
  - The Playwright scenario starts from the visible submission UI and verifies approval, execution, result, and reload without submitting the task through a test-side API call.
- verify: `cd frontend; npx playwright test`
- notes: The Tasks form submits mock work with approval required using the existing API. Retrying the same draft after losing a response reuses the task's idempotency key.

### P4-09 PWA visual redesign
- status: done
- owner: claude
- depends_on: P4-08
- goal: Apply the approved visual design (design/AURA-DESIGN.md) to the PWA UI layer without changing API, auth, SSE, polling, or approval security checks.
- files: frontend/src/, frontend/index.html, frontend/scripts/build-service-worker.mjs, frontend/e2e/mvp.e2e.ts, backend/app/api/pwa.py, backend/tests/test_pwa.py, design/
- acceptance:
  - Build, type check, unit tests, backend tests, and Playwright scenarios pass.
  - Approval and emergency stop use a visible two-step confirmation; short taps never send a decision.
  - Light and dark themes persist; no horizontal scroll at 360, 390, 700, and 1280 px; reduced motion disables animation.
  - Unknown values read "ไม่ทราบ"; mock items stay labelled; no prototype data or controls remain.
- verify: `cd frontend; npm test; npm run build; npx playwright test`, then `cd backend; .venv\Scripts\python -m pytest`
- notes: New devDependencies @fontsource/anuphan and @fontsource/ibm-plex-mono are bundled by Vite so the PWA needs no external font host. The bundle route and service worker precache accept versioned woff2 files (served as font/woff2). Hold-to-confirm was replaced by a visible two-step dialog (ADR-028). Real iPhone home-screen installation and the owner's visual review were not run; screenshots covered 360, 390, 700, and 1280 px in both themes using headless Chromium.

### P4-10 Show task results inside chat
- status: done
- owner: claude
- depends_on: P4-09, P2-04
- goal: When a chat turn queues a local task, show the task's outcome in the chat itself (CPU/RAM/GPU meters or the project file list) instead of only "queued".
- files: backend/app/api/chat.py, backend/tests/test_chat.py, frontend/src/components/task-result.tsx, frontend/src/components/task-result.test.tsx, frontend/src/pages/ChatPage.tsx, frontend/src/index.css, frontend/e2e/mvp.e2e.ts
- acceptance:
  - Message history exposes `task_id` on the user turn that queued a task; the stored response JSON stays private.
  - The assistant reply that follows shows progress, then the result, and a button to the full task page; history reloads show the same card.
  - Missing readings show "ไม่ทราบ", never 0; unrecognised output says so instead of guessing.
- verify: `cd backend; .venv\Scripts\python -m pytest tests/test_chat.py`, then `cd frontend; npm test; npm run build; npx playwright test`
- notes: No new dependency, no schema migration (task id is read from the stored turn response). The card polls the task every 1.5 s, at most 40 times. The Tasks detail page still shows the raw result unchanged.

## Phase 5 — Adaptive scheduling

### P5-01 Monitor and worker signals
- status: done
- owner: codex
- depends_on: P4-06
- goal: Periodic telemetry (psutil, nvidia-smi, battery) and rate-limit/availability signals.
- files: backend/app/monitoring/, backend/app/config.py, backend/app/main.py, backend/app/api/dashboard.py, backend/app/tools/system_status.py, backend/tests/
- acceptance:
  - Sampling interval configurable; overhead measured and logged.
- verify: `cd backend; .venv\Scripts\python -m pytest`
- notes: The interval defaults to 15 seconds and can be set in config.toml. The Windows benchmark recorded 30 samples with a median wall time of 278.268 ms, p95 of 797.722 ms, and mean Python process CPU time of 8.333 ms. The dashboard reads the cached observation and unregistered cloud workers stay disabled.

### P5-02 Router: hard constraints then scoring
- status: done
- owner: codex
- depends_on: P5-01
- goal: Pure router per plan §10 with explainable reason strings.
- files: backend/app/routing/, backend/tests/test_router.py, ARCHITECTURE.md, DECISIONS.md
- acceptance:
  - Unit test per hard constraint; unknown quota stays unknown (neutral + flag).
- verify: `cd backend; .venv\Scripts\python -m pytest`
- notes: The pure selector filters hard constraints, blocks rate-limited account aliases, and ranks eligible candidates with the §10 weights. Unknown quota stays absent with an explicit flag and a neutral contribution. Existing Chat and dispatcher callers do not use the selector yet.

### P5-03 Evaluation harness
- status: done
- owner: codex
- depends_on: P5-02
- goal: 40–60 task benchmark comparing local-only, fixed cloud, fixed rules, adaptive.
- files: evals/run_eval.py, evals/fixture_eval.py, evals/datasets/routing_benchmark.jsonl, evals/README.md, backend/tests/test_eval_harness.py
- acceptance:
  - Report contains only measured results with versions and conditions.
- verify: `python evals/run_eval.py --help`
- notes: An offline replay compared four routing strategies on 48 Thai and English tasks across five repetitions. The report records measured harness timings, routing correctness, verified fixture outcomes, coverage, and environment and source versions. Live worker performance and quota usage were unmeasured.

## Phase 6 — Multi-agent verification & recovery

### P6-01 Multi-step DAG execution
- status: done
- owner: codex
- depends_on: P5-02
- goal: Execute dependent steps with bounded handoff context and shared SQLite memory.
- files: backend/app/agents/orchestrator.py, backend/app/workers/review.py, backend/app/execution/dispatcher.py, backend/app/db/models.py, backend/alembic/versions/0004_review_memory.py, backend/tests/test_review_workflow.py, backend/tests/test_db.py
- acceptance:
  - Claude → Codex review workflow works with fixtures.
- verify: `cd backend; .venv\Scripts\python -m pytest`
- notes: The trusted backend submission path and dispatcher support leased fixture review DAGs. Steps read selected project facts and bounded direct-dependency summaries from SQLite. Fixture tests cover Claude → Codex handoff, failure, cancellation, recovery, stale leases, and scope changes. Default startup leaves review workflows and live providers unregistered.

### P6-02 Worktree changes, diff preview, apply and rollback
- status: done
- owner: codex
- depends_on: P6-01
- goal: Write tasks produce diffs in isolation; separate approval to apply; rollback snapshots.
- files: backend/app/execution/checkpoints.py, backend/app/execution/workspace.py, backend/app/security/approvals.py, backend/app/security/policy.py, backend/app/db/models.py, backend/alembic/versions/0005_change_checkpoints.py, backend/tests/test_checkpoints.py, backend/tests/test_db.py
- acceptance:
  - User edits never overwritten; conflicts detected; rollback restores only snapshotted files.
- verify: `cd backend; .venv\Scripts\python -m pytest`
- notes: Existing UTF-8 files are edited in an isolated export. Edit, apply, and rollback approvals are separate. Apply and rollback compare the whole changed set before writing. Failed writes are compensated when possible. Interrupted mixed contents retain both snapshots for manual recovery. The checkpoint service has no public API.

## Phase 7 — Desktop understanding & shared control

### P7-01 7a: desktop_helper process and IPC
- status: done
- owner: codex
- depends_on: P4-06
- goal: Separate helper in the interactive session with authenticated local IPC.
- files: desktop_helper/
- acceptance:
  - Helper starts only by owner action; host shows an active indicator.
- verify: `python -m pytest desktop_helper/tests -q`
- notes: The owner starts the helper in a foreground Windows console with an active indicator. Local status requests use a logon-scoped named pipe, a restricted DACL, and reciprocal same-logon process checks. Integration tests used the regular Windows logon token and separate test pipe names.

### P7-02 7a: UI Automation reader
- status: done
- owner: codex
- depends_on: P7-01
- goal: Read window list, focused element and bounded element tree via UIA.
- files: desktop_helper/uia.py, desktop_helper/ipc.py, desktop_helper/__main__.py, desktop_helper/tests/, desktop_helper/README.md, backend/pyproject.toml
- acceptance:
  - Output size bounded; password fields never read.
- verify: `python -m pytest desktop_helper/tests -q`
- notes: Windows-only comtypes supplies the native COM bindings. UIA is enabled explicitly per foreground run. Responses are bounded by node, call, depth, byte, and time limits. The reader omits password subtrees and elements with unknown protection and never queries values. Native tests used a hidden synthetic Win32 window.

### P7-03 7a: Windows OCR and optional vision
- status: done
- owner: codex
- depends_on: P7-01
- goal: On-demand OCR via Windows.Media.Ocr; opt-in vision model behind GPU slot.
- files: desktop_helper/ocr.py, desktop_helper/tests/, desktop_helper/README.md, backend/app/security/image_input.py, backend/app/config.py, backend/app/workers/ollama.py, backend/pyproject.toml, backend/tests/test_ollama.py, ARCHITECTURE.md
- acceptance:
  - Thai OCR support verified and documented; vision disabled by default.
- verify: `python -m pytest desktop_helper/tests -q` with `AURA_TEST_TESSDATA` set to the Thai model directory, then `cd backend; .venv\Scripts\python -m pytest`
- notes: Optional PyWinRT bindings provide Windows.Media.Ocr. Optional tesserocr provides Thai local recognition when Windows lacks a Thai recognizer. Windows en-US and the explicit Thai fallback were verified with synthetic PNGs. Vision is disabled by default; its local-only requests and shared GPU slot were verified with a mock transport. Live vision inference was not run.

### P7-04 7b: Input control with ownership and emergency stop
- status: done
- owner: claude
- depends_on: P7-02, P7-03
- goal: UIA Toggle first with opt-in targeted native checkbox fallback; NONE/HUMAN/AI lease; emergency stop on host and phone.
- files: desktop_helper/control.py, desktop_helper/windows_control.py, desktop_helper/ipc.py, desktop_helper/__main__.py, desktop_helper/uia.py, desktop_helper/README.md, desktop_helper/tests/, backend/app/api/desktop.py, backend/app/main.py, backend/tests/test_desktop_api.py, frontend/src/pages/SettingsPage.tsx, frontend/src/pages/Dashboard.test.tsx, ARCHITECTURE.md, DECISIONS.md
- acceptance:
  - Human input always wins; every action approved and audit-logged; stale lease releases control.
- verify: `python -m pytest desktop_helper/tests -q`, then `cd backend; .venv\Scripts\python -m pytest`, then `cd frontend; npm test; npm run build`
- notes: ADR-027 scopes control to one approved native checkbox toggle per helper run. ADR-029 replaces the global keyboard fallback with a targeted native click and distinguishes lease revocation from an unconfirmed Windows action. Native tests use a hidden synthetic checkbox. The owner-run phone stop procedure is pending acceptance. No new dependencies.

### P7-05 Read Downloads buttons and menus from chat
- status: done
- owner: codex
- depends_on: P7-02, P2-08
- goal: Show the commands exposed by the open Downloads window in a paired chat.
- files: desktop_helper/, backend/app/agents/chat_intent.py, backend/app/schemas/plan.py, backend/app/security/policy.py, backend/app/tools/, frontend/src/components/task-result.tsx
- acceptance:
  - A paired chat request uses a fixed, host-enabled Downloads read and displays the result in chat.
  - An unavailable helper or target has an explicit result. Only bounded structural command labels are emitted.
- verify: `python -m pytest desktop_helper/tests -q`, backend pytest, frontend tests and build, then real browser smoke.
- notes: Chromium submitted the paired chat request to a temporary AURA instance and rendered System, Minimize, Maximize, and Close from the real Desktop Helper. The opt-in helper checked the visible Explorer location against the owner's Downloads known folder.

### P7-06 Run scoped Terminal tasks from chat
- status: done
- owner: codex
- depends_on: P7-05, P1-10, P6-02
- goal: Run fixed project commands with preview, time limits, cancellation, and isolated test execution.
- files: backend/app/workers/terminal.py, backend/app/agents/orchestrator.py, backend/app/security/approvals.py, backend/app/security/policy.py, backend/app/execution/dispatcher.py, backend/app/execution/workspace.py, backend/app/main.py, backend/tests/test_chat.py, frontend/src/pages/ChatPage.tsx, frontend/src/pages/ApprovalsPage.tsx, frontend/src/components/task-result.tsx, frontend/src/components/task-result.test.tsx, ARCHITECTURE.md, DECISIONS.md
- acceptance:
  - Show the exact arguments, workspace, and approval requirement before execution. Return bounded output in chat.
- verify: `cd backend; .venv\Scripts\python.exe -m pytest -q -ra --tb=short -W error; .venv\Scripts\ruff.exe check .; .venv\Scripts\mypy.exe app` and `cd frontend; npm.cmd test; npm.cmd run build`
- notes: The first profile checks Python syntax on a verified copy with an explicit approval, a 10-second process deadline, cancellation and 4 KiB of output. Git commands and project-authored test execution require a separate execution boundary (ADR-032).

### P7-07 Dispatch approved Codex and Claude Code CLI jobs from chat
- status: done
- owner: codex
- depends_on: P7-06, P3-04, P3-08
- goal: Select a CLI worker, review the exact project scope and inputs, and surface results and provider failures in chat.
- files: backend/app/workers/chat_review.py, backend/app/workers/codex.py, backend/app/workers/claude.py, backend/app/agents/orchestrator.py, backend/app/api/chat.py, backend/app/api/dashboard.py, backend/app/config.py, backend/app/main.py, backend/app/execution/dispatcher.py, backend/app/security/approvals.py, backend/app/security/policy.py, backend/tests/test_chat.py, backend/tests/test_config.py, frontend/src/pages/ChatPage.tsx, frontend/src/pages/ApprovalsPage.tsx, frontend/src/pages/dashboard-data.ts, frontend/src/components/task-result.tsx, frontend/src/components/task-result.test.tsx, ARCHITECTURE.md, DECISIONS.md
- acceptance:
  - Each worker uses its existing adapter and separate scope approval. Local fixtures verify read-only dispatch and cancellation.
- verify: `cd backend; .venv\Scripts\python.exe -m pytest -q -ra --tb=short -W error; .venv\Scripts\ruff.exe check .; .venv\Scripts\mypy.exe app` and `cd frontend; npm.cmd test; npm.cmd run build`
- notes: Providers are disabled until configured by the host operator. The paired user must approve one provider, one project and explicitly selected UTF-8 files. Fixture runners make no provider calls (ADR-033).

### P7-08 Execute approved Explorer actions from chat
- status: done
- owner: codex
- depends_on: P7-05, P7-04
- goal: Open known locations, choose a supported window, and invoke a verified UI control.
- files: desktop_helper/__main__.py, desktop_helper/explorer.py, desktop_helper/windows_explorer.py, desktop_helper/ipc.py, desktop_helper/uia.py, desktop_helper/README.md, desktop_helper/tests/test_explorer.py, desktop_helper/tests/test_control_ipc.py, desktop_helper/tests/test_windows_control.py, backend/app/workers/explorer.py, backend/app/agents/orchestrator.py, backend/app/execution/dispatcher.py, backend/app/main.py, backend/app/security/approvals.py, backend/app/security/policy.py, backend/tests/test_chat.py, frontend/src/pages/ChatPage.tsx, frontend/src/pages/ApprovalsPage.tsx, frontend/src/components/task-result.tsx, frontend/src/components/task-result.test.tsx, ARCHITECTURE.md, DECISIONS.md
- acceptance:
  - Show the exact operation and target before approval. Verify the result and preserve emergency stop and human takeover.
- verify: `backend/.venv/Scripts/python.exe -m pytest desktop_helper/tests -q -ra --tb=short -W error`, backend pytest, Ruff and mypy, and frontend `npm.cmd test; npm.cmd run build`
- notes: ADR-034 limits the first actions to opening the Downloads known folder and minimizing one verified foreground Downloads window. The helper requires a dedicated host opt-in. Tests use a synthetic Windows window and fixture Explorer discovery.

### P7-09 Link desktop and project tools into verified workflows
- status: done
- owner: codex
- depends_on: P7-07, P7-08, P6-02
- goal: Run bounded desktop, browser, and project workflows with intermediate checks and reusable skills.
- files: backend/app/workers/workflow.py, backend/app/workers/workflow_browser.py, backend/app/workers/explorer.py, backend/app/agents/orchestrator.py, backend/app/execution/dispatcher.py, backend/app/main.py, backend/app/security/approvals.py, backend/app/security/policy.py, backend/app/tools/registry.py, backend/app/tools/project_files.py, backend/tests/test_chat.py, frontend/scripts/verify-workflow-browser.mjs, frontend/src/pages/ChatPage.tsx, frontend/src/pages/ApprovalsPage.tsx, frontend/src/pages/TasksPage.tsx, frontend/src/components/task-result.tsx, frontend/src/components/task-result.test.tsx, ARCHITECTURE.md, DECISIONS.md
- acceptance:
  - Each action has a declared scope. Save a reusable skill only after verification and ask for approval before external effects.
- verify: Backend pytest, Ruff and mypy, frontend `npm.cmd test; npm.cmd run build`, and an offline Windows Edge smoke through the browser worker.
- notes: ADR-035 implements a fixed project root check, an offline AURA pairing-screen check, and an approval-gated Downloads open. The helper must be opted in and the frontend built. Successful verified runs enable replay with a fresh approval.


## Phase 8 — MCP integration

### P8-00 Reconcile the completion baseline and Devboard
- status: done
- owner: codex
- depends_on: -
- goal: Map reusable modules, rerun baseline checks, and display both roadmap scopes.
- files: tools/devboard/devboard.py, tools/devboard/index.html, tools/devboard/test_devboard.py, ARCHITECTURE.md, DECISIONS.md, PROGRESS.md, AGENTS.md
- acceptance:
  - Show the original 58 completed tasks and all 13 Version 2 items separately, with reproducible test evidence and live gaps.
- verify: Backend pytest, Ruff and mypy, Desktop Helper pytest, frontend Vitest and build, doctor, routing replay, Devboard `--check` and pytest, and offline Edge rendering.
- notes: Version 2 U00. See the P8-00 session in PROGRESS.md for automated results and historical live evidence. No new runtime integration was required by this task.

### P8-01 Verify emergency stop and desktop ownership
- status: done
- owner: codex
- depends_on: P8-00, P7-04
- goal: Exercise stop and takeover with a disposable native Windows window through the paired API.
- files: backend/tests/test_desktop_api.py, desktop_helper/tests/, PROGRESS.md
- acceptance:
  - Verify that stop blocks subsequent input while a live helper action is in flight, and report ambiguous effects.
- verify: Desktop Helper and backend regressions, including paired API stop against a disposable native Windows window.
- notes: Version 2 U01. The owner approved Windows verification in place of the physical iPhone test. The real stop client and named pipe blocked later actions and reported the outstanding result while the first native minimize was awaiting verification.

### P8-02 Integrate the official MCP Python client
- status: done
- owner: codex
- depends_on: P8-00, P2-03, P1-09
- goal: Integrate SDK sessions, health checks, schema filtering and the existing approval boundary.
- files: backend/app/tools/mcp_client.py, backend/app/tools/mcp_fixture.py, backend/app/tools/registry.py, backend/app/config.py, backend/app/main.py, backend/app/security/policy.py, backend/app/security/approvals.py, backend/pyproject.toml, backend/tests/test_mcp.py, backend/tests/test_config.py, backend/tests/fixtures/mcp_stdio_server.py, scripts/doctor.ps1, README.md, ARCHITECTURE.md, DECISIONS.md, PROGRESS.md
- acceptance:
  - Exercise disabled settings, bounded calls, expiry, cancellation, unsafe schemas, output validation and teardown against a fake MCP server.
- verify: Backend pytest with stdio fixtures, Ruff, mypy, pip check, doctor with and without `-McpProbe`, and Devboard `--check`.
- notes: Version 2 U02 and ADR-037. Pin the official MCP Python SDK at 2.4.1 for stdio and session lifecycle. Declare AnyIO for the bounded cancellation scope used by the transport. Production tool adapters are separate tasks.

### P8-03 Add a scoped Windows-MCP adapter
- status: done
- owner: codex
- depends_on: P8-01, P8-02, P7-08
- goal: Add typed observation and approved input for a disposable Windows fixture.
- files: desktop_helper/windows_mcp.py, desktop_helper/__main__.py, desktop_helper/tests/test_windows_control.py, desktop_helper/README.md, ARCHITECTURE.md, DECISIONS.md, PROGRESS.md
- acceptance:
  - Verify explicit target, current desktop ownership and stale-target rejection before input. Keep the existing helper path available.
- verify: Desktop Helper pytest with `AURA_TEST_WINDOWS_MCP_PYTHON` set to the isolated runtime, backend pytest, Ruff, mypy and Devboard `--check`.
- notes: Version 2 U03 and ADR-038. Windows-MCP 0.9.1 supplies handle-scoped UIA in a separate Python 3.14 runtime. The fixed read-only MCP capability is limited to the synthetic fixture. The existing native Helper handles the approved toggle.

### P8-04 Add a scoped Playwright MCP adapter
- status: done
- owner: codex
- depends_on: P8-02, P7-09
- goal: Integrate Playwright MCP for authorized browser targets and disposable sessions.
- files: backend/app/tools/playwright_mcp.py, backend/app/tools/registry.py, backend/app/security/policy.py, backend/app/security/approvals.py, backend/tests/test_playwright_mcp.py, frontend/scripts/playwright-mcp-fixture.cjs, frontend/package.json, frontend/package-lock.json, README.md, ARCHITECTURE.md, DECISIONS.md, PROGRESS.md
- acceptance:
  - Verify local fixtures, navigation boundaries, explicit external authorization and teardown.
- verify: Backend pytest incl. Playwright MCP fixture and browser policy cases, frontend Vitest and build, offline Edge pairing smoke, Ruff, mypy and Devboard `--check`.
- notes: Version 2 U04 and ADR-039. Pin Microsoft Playwright MCP 0.0.88 for the offline browser capability. Separate origin approval is exercised with a synthetic partner fixture. General live browsing remains outside this fixture.


## Phase 9 — Natural-language planning

### P9-01 Plan scoped tool actions from Thai and English
- status: done
- owner: codex
- depends_on: P8-00, P8-02, P2-08
- goal: Extend existing intent and plan validation to handle natural tool requests.
- files: backend/app/agents/chat_intent.py, backend/app/agents/planner.py, backend/app/workers/explorer.py, backend/tests/test_chat.py, backend/tests/test_chat_intent_v2.py, evals/datasets/chat_intent_v2.jsonl, evals/README.md, ARCHITECTURE.md, DECISIONS.md, PROGRESS.md
- acceptance:
  - Keep legacy commands and measure paraphrases and follow-ups with small local models. Evaluate Pydantic AI only if justified.
- verify: Backend planner tests and routing fixtures with an opt-in local model run.
- notes: Version 2 U05 and ADR-040. Reuse the existing Pydantic plan, Ollama transport, and Explorer approval. The scoped fallback permits one local read and one repair. No additional framework dependency.


## Phase 10 — Dynamic workflows

### P10-01 Execute validated workflow graphs
- status: done
- owner: codex
- depends_on: P9-01, P8-03, P8-04, P7-09
- goal: Extend the current dispatcher and PWA to show and execute bounded workflow steps.
- files: backend/app/agents/chat_intent.py, backend/app/workers/local_tools.py, backend/app/workers/workflow.py, backend/app/execution/queue.py, backend/app/api/tasks.py, backend/tests/test_local_workflow.py, frontend/src/components/task-data.ts, frontend/src/components/task-result.tsx, frontend/src/pages/TasksPage.tsx, frontend/e2e/, ARCHITECTURE.md, DECISIONS.md, PROGRESS.md
- acceptance:
  - Verify authorization, cancellation, step dependencies, evidence and safe stop after failure.
- verify: Backend workflow tests and PWA E2E.
- notes: Version 2 U06 and ADR-041. Dynamic graphs use existing local read tools with up to three steps. The approved fixed Downloads workflow retains its existing browser and Explorer ticket. No new dependency.


## Phase 11 — Scoped coding workers

### P11-01 Add isolated CLI editing modes
- status: done
- owner: codex
- depends_on: P8-00, P7-07, P6-02
- goal: Add approved edits to isolated workspaces using existing CLI adapters.
- files: backend/app/workers/, backend/app/execution/workspace.py, backend/app/security/, backend/app/agents/orchestrator.py, backend/app/api/chat.py, backend/tests/, frontend/src/pages/, frontend/src/components/
- acceptance:
  - Prove read-only compatibility and provide fixture evidence that edits cannot reach the original project.
- verify: Backend CLI adapter fixtures and workspace isolation tests.
- notes: Version 2 U07 and ADR-042. A separate approval binds the provider, request, project and exact file digests. AURA stages typed replacements only in disposable copies and retains the diff and digests. No new dependency.

### P11-02 Expose reviewed diffs, tests, apply and rollback
- status: done
- owner: codex
- depends_on: P11-01, P6-02
- goal: Expose existing coding safety primitives through the paired API and PWA.
- files: backend/app/api/checkpoints.py, backend/app/execution/, backend/app/security/, backend/app/workers/, backend/app/main.py, backend/tests/test_chat.py, frontend/src/pages/, frontend/e2e/
- acceptance:
  - Verify separate approval for exact diff application and scoped rollback, including drift and test failures.
- verify: Backend checkpoint tests and PWA E2E.
- notes: Version 2 U08 and ADR-043. The fixed verifier checks Python and JSON in a disposable copy. Apply requires a passing verification. Each operation needs its own exact, single-use approval. No new dependency or migration.

### P11-03 Coordinate scoped coding workers
- status: done
- owner: codex
- depends_on: P10-01, P11-02, P6-01
- goal: Reuse separate provider scopes in one verified workflow.
- files: backend/app/api/coding_workflows.py, backend/app/execution/, backend/app/db/models.py, backend/app/main.py, backend/alembic/versions/0006_coding_workflows.py, backend/tests/
- acceptance:
  - Use synthetic evidence to verify provider boundaries, failures and approvals across roles.
- verify: Backend multi-worker integration fixtures.
- notes: Version 2 U09 and ADR-044. The paired workflow uses separate approvals and immutable provider inputs. The local checkpoint verifier is the final role. Apply and rollback use the checkpoint API. No new dependency.


## Phase 12 — Resource-aware routing

### P12-01 Route work using resource and policy constraints
- status: done
- owner: codex
- depends_on: P9-01, P5-01, P5-02
- goal: Use measured local capacity and existing worker signals to pick eligible workers.
- files: backend/app/monitoring/, backend/app/routing/live.py, backend/app/agents/, backend/app/api/chat.py, backend/app/config.py, backend/app/main.py, frontend/src/pages/, backend/tests/, frontend/e2e/serve_fixture.py
- acceptance:
  - Show route reasons and test permission, privacy, resource, availability and explicit worker choice constraints.
- verify: Router and monitor tests and frontend tests.
- notes: Version 2 U10 and ADR-045. Chat admission uses measured host headroom, sampler freshness, worker readiness, the GPU slot, and explicit privacy and approval rules. Route receipts are stored with chat turns. No new dependency or migration.

### P12-02 Benchmark the adaptive router
- status: done
- owner: codex
- depends_on: P12-01, P5-03
- goal: Compare routing quality, time and resource use against reproducible baselines.
- files: evals/run_eval.py, evals/fixture_eval.py, evals/host_eval.py, evals/README.md, backend/tests/test_eval_harness.py
- acceptance:
  - Use seeded fixtures, separate live metrics from replay, and adopt extra scoring only with evidence.
- verify: Routing replay and approved live resource measurements.
- notes: Version 2 U11 and ADR-046. Seeded replay and measured Windows router workloads have separate reports. Existing scoring is retained. No new dependency.


## Phase 13 — Conditional personal assistant extensions

### P13-01 Evaluate optional integrations against measured need
- status: done
- owner: codex
- depends_on: P12-02
- goal: Assess requested extensions against real workflow gaps and resource budgets.
- files: TASKS.md, PROGRESS.md, DECISIONS.md, evals/optional_integrations.md, evals/README.md
- acceptance:
  - Record the use case and permission model before selecting any tool or dependency.
- verify: Review evidence and run acceptance checks for any accepted integration.
- notes: Version 2 U12 and ADR-047. The assessment selected zero integrations. The report records use cases, permission boundaries, resource measurements needed and acceptance for any owner-approved pilot.
