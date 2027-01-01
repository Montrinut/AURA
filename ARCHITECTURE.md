# AURA — Architecture

> Technical design derived from `AURA_PROJECT_PLAN.md` (v0.1). Deviations from
> that plan are recorded in `DECISIONS.md`. Status: **design only — nothing is
> implemented yet** (see `PROGRESS.md`).

## 1. Goals and constraints

- Personal, single-user AI command center running on the owner's Windows PC,
  controlled from a phone over a private network.
- Local LLM (Ollama, Qwen3 4B) handles conversation and proposes plans; the
  backend enforces policy and performs all actions.
- Delegates coding work to the **official** Codex CLI and Claude Code CLI.
- Windows-first, local-first, minimal resource use.

| Resource | Value | Budget rule |
|---|---|---|
| CPU | Ryzen 7 5800HS (8C/16T) | Backend idle < 2% CPU |
| RAM | 16 GB | Backend + DB < 300 MB; Ollama model < 4 GB RAM spill |
| GPU | RTX 3050 Ti Laptop, 4 GB VRAM | **One** model loaded at a time (GPU slot) |
| Power | Laptop | Defer heavy local inference on battery (configurable) |

## 2. Component overview

```mermaid
flowchart TD
    U[Mobile PWA / Desktop browser] -->|tailscale serve HTTPS| API
    subgraph Host["Windows host — single Python process (uvicorn, 127.0.0.1)"]
      API[FastAPI: auth, REST, SSE, static files]
      ORC[Orchestrator / state machine]
      PLN[Planner: Ollama client + schema]
      POL[Policy & approval engine]
      RT[Router: rules → scoring]
      Q[Persistent queue + dispatcher loop]
      TR[Tool registry]
      MON[Monitor: psutil / nvidia-smi]
      RUN[Process runner + Job Object]
      GPU[GPU slot lock]
      DB[(SQLite WAL)]
    end
    API --> ORC --> PLN --> GPU
    ORC --> POL --> RT --> Q
    MON --> RT
    Q --> TR
    Q --> W1[MockWorker]
    Q --> RUN --> W2[Codex CLI] & W3[Claude Code CLI]
    ORC --> DB
    API --> DB
    DH[desktop_helper process — Phase 7] -. local IPC .-> TR
```

### Responsibilities

| Component | Module (planned) | Responsibility |
|---|---|---|
| API | `backend/app/api/` | Auth, request validation, REST, SSE, serve built PWA |
| Orchestrator | `app/agents/orchestrator.py` | Drives the task state machine; never trusts LLM output |
| Planner | `app/agents/planner.py` | Calls Ollama with a Pydantic JSON schema; 1 repair attempt |
| Policy | `app/security/policy.py` | Default-deny checks on tool, path, data sensitivity, action |
| Approvals | `app/security/approvals.py` | Scope-hash approvals with expiry |
| Router | `app/routing/` | Hard constraints filter, then deterministic ranking |
| Queue | `app/execution/queue.py` | SQLite-backed queue, lease, cancel, timeout, recovery |
| Tools | `app/tools/` | Deterministic local tools (system status, scoped file list) |
| Workers | `app/workers/` | Uniform `Worker` interface; mock, Ollama, Codex, Claude adapters |
| Runner | `app/workers/process_runner.py` | Bounded subprocess streaming, Job Object tree-kill |
| Monitor | `app/monitoring/` | CPU/RAM/GPU/VRAM, battery, worker health |
| Desktop helper | `desktop_helper/` (Phase 7) | UIA tree, Windows OCR, optional vision; separate process |

## 3. Process model

- **One backend process** (`python -m app.main` from `backend/`), no
  `--reload` in normal runs (see §9). Inside it:
  - FastAPI request handlers.
  - One asyncio **dispatcher loop** that leases tasks from SQLite and runs at
    most `1` cloud worker job and `1` local LLM job concurrently (MVP).
- Ollama runs as its own service (installed by the owner).
- Run `npm run build` from `frontend/` to produce the PWA in `frontend/dist`.
  FastAPI serves the build at `/` along with its static assets, manifest, and
  service worker. Node is needed for the build and development.
- Runtime data (`aura.db`, `logs/`, `workspaces/`) defaults to
  `%LOCALAPPDATA%\AURA\`. Startup creates the configured data directory
  outside the repository.
- Configuration precedence is process environment (`AURA_DATA_DIR`,
  `AURA_HOST`, `AURA_PORT`), then `%LOCALAPPDATA%\AURA\config.toml` with
  top-level `data_dir`, `host`, and `port`, then defaults. Overriding
  `data_dir` keeps the TOML lookup at its fixed location. Configuration
  accepts only these settings and omits raw input from startup errors.

## 4. Task lifecycle

```text
QUEUED → PLANNING → WAITING_APPROVAL → READY → RUNNING → VERIFYING → SUCCEEDED
              └────────────────────→ READY            (policy allows, no approval needed)
RUNNING | VERIFYING → FAILED | TIMED_OUT
WAITING_APPROVAL → DENIED | EXPIRED
any non-terminal → CANCEL_REQUESTED → CANCELLED
non-terminal at startup (crash recovery) → INTERRUPTED  (manual retry only)
```

- The state machine is a pure function `transition(state, event) -> state`
  with an explicit allowed-transition table; illegal transitions raise.
- Every transition writes a `task_events` row in the same DB transaction.
- A claim attaches a lease and starts a ready task atomically. SQLite permits
  one active lease per worker pool. Worker updates require the current lease ID
  while a lease is active. Expired leases become `INTERRUPTED` and the
  dispatcher stops the affected jobs before dispatching more work.
- Tasks with uncertain side effects are never retried automatically.
- Idempotency: `POST /messages` requires a client `idempotency_key`; a repeat
  key returns the existing task.

## 5. Data model

Tables per plan §7: `conversations, messages, projects, tasks, task_steps,
task_events, approvals, artifacts, worker_status, telemetry, audit_logs`, plus
`sessions` (auth).

- UUID primary keys; `task_events.id` is an autoincrement integer used as the
  SSE event id.
- UTC timestamps. Indexes: `tasks(state)`, `task_events(task_id, id)`.
- No secrets, provider tokens, or full environment dumps stored anywhere.
- SQLite in WAL mode, SQLAlchemy 2.x, and Alembic. Schema changes use new
  revisions after the published baseline (ADR-015).
- Run `python -m app.maintenance` from `backend/` for a verified online
  backup of `aura.db` and retention of managed backups and rotated logs.
  Each retention period defaults to 30 days and can be configured
  separately. Nightly scheduling is operator-managed (ADR-020).
  [Private access and storage maintenance](docs/security.md)

## 6. API (v1)

Per plan §7 (`/api/v1/...`), plus:

| Method | Path | Notes |
|---|---|---|
| POST | `/api/v1/auth/pair` | Exchange one-time pairing code → session cookie |
| GET | `/api/v1/auth/session` | Recover the session's CSRF token after a client reload |
| POST | `/api/v1/auth/logout` | Revoke current session |
| POST | `/api/v1/conversations` | Create a conversation with an optional `title`. |
| GET | `/api/v1/conversations` | List conversations, most recently updated first. |
| POST | `/api/v1/conversations/{id}/messages` | Post a `message` with an `idempotency_key`, optional `project_id`, and `worker` selection. Returns `200` for a local reply or `202` with `task_id` for a queued local action. |
| GET | `/api/v1/conversations/{id}/messages` | Read user-visible messages, with `limit` and `offset` applied from newest to oldest and each page returned in chronological order. |
| POST | `/api/v1/tasks` | Create a mock task from `message`, `idempotency_key`, and optional `project_id` and `worker`. Returns `202` with `task_id`. |
| GET | `/api/v1/tasks` | List tasks newest first with `limit` and `offset`. |
| GET | `/api/v1/tasks/{id}` | Read task status, details, and any persisted worker result. |
| POST | `/api/v1/tasks/{id}/cancel` | Request cancellation. Returns `202` with the current state, or `409` if the task ended without being cancelled. |
| GET | `/api/v1/tasks/{id}/events` | SSE, resumable with `Last-Event-ID` |
| GET | `/api/v1/approvals` | List current pending approvals with their scope, hash, and expiry. |
| POST | `/api/v1/approvals/{id}/decision` | Submit `decision` (`approve` or `deny`) and the displayed `scope_hash`. |
| GET | `/api/v1/system/metrics` | Read the latest CPU, RAM, NVIDIA GPU, and battery telemetry. |
| GET | `/api/v1/workers` | Read worker availability and quota state. |
| GET | `/api/v1/settings` | Read configured model, registered workspace names, and CLI health state. |
| GET | `/health` | Liveness only, no sensitive data, no auth |

The pairing endpoint accepts the console code in a JSON body. The interactive
backend startup prints a single-use code that expires in five minutes. Run
`alembic upgrade head` before pairing and restart the backend from its host
console to issue a new code. Sessions expire after 12 hours.

Other `/api/v1` requests require the session cookie. Mutations also require
the session's `X-CSRF-Token` header, returned as `csrf_token` by pairing and
the session endpoint. Cookies are host-only, HttpOnly, SameSite=Strict, and
Secure for HTTPS. The backend trusts forwarded scheme information from
loopback proxies. From `backend/`, run `python -m app.main --revoke-sessions`
to revoke active sessions in the configured database.

The direct task creation endpoint accepts `auto` and `mock` and pins both to
the mock worker. Reusing an idempotency key returns the existing task ID.
Its request body is capped at 128 KiB before JSON parsing on both local and
remote connections. The route checks both the declared length and the bytes
delivered by the HTTP server.
With `require_approval: true`, the Phase 1 demo creates a mock task and its
pending approval in one transaction. The task stays in `WAITING_APPROVAL`
until an owner decision. The SQLite queue consumes a matching approval when
claiming the task. Reusing an idempotency key with a different approval mode
returns `409`.
The event stream replays persisted events strictly after `Last-Event-ID`, or
from the first event when the header is absent. It polls for new events and
closes after delivering all terminal task events. An exhausted reconnect for
a terminal task returns `204`. An active stream also closes when its session
expires or is revoked.

Conversation message keys are scoped to one conversation. An identical retry
replays the stored response with its original task ID, and a key reused for
different input returns `409`. Accepted tool plans, user messages and visible
assistant replies are committed together. Basic conversation is local for
all worker selections. `auto` and `local` can queue registered local tools.
An action explicitly assigned to `codex` or `claude` reports the unavailable
worker without queueing or rerouting the action in Phase 2.

## 7. Local LLM and GPU slot

- The Ollama service uses `OLLAMA_MAX_LOADED_MODELS=1` and
  `OLLAMA_NUM_PARALLEL=1` (ADR-005). AURA connects to `127.0.0.1:11434`.
- AURA reads its local model defaults from `[ollama]` in the existing
  `%LOCALAPPDATA%\AURA\config.toml`. The defaults follow the
  [Phase 0 hardware spike](docs/spikes/ollama-spike.md) for interactive chat.

  ```toml
  [ollama]
  model = "qwen3:1.7b"
  num_ctx = 2048
  keep_alive = "5m"
  think = false
  ```

- Planner calls use `format=<JSON schema>` and `think=false` for Qwen3.
- The planner checks the response against the Pydantic contract and a
  backend-supplied catalog of available tools, worker hints, and registered
  project IDs. It rejects cyclic dependencies and limits plans to three
  steps. An invalid proposal allows one repair using the original request,
  followed by a clarification with no steps if repair fails. Valid plans are
  proposals for downstream policy checks.
- The chat orchestrator passes up to six recent user-visible excerpts and a
  bounded rolling summary of earlier turns as conversation context. The
  worker's reasoning fields and raw planner responses are not stored.
- Chat actions are confined to explicit current-turn status or project-list
  reads. A project list needs a trusted selected project or a registered ID.
  Other turns use an Ollama text-only schema with no action fields
  (ADR-030).
- A backend `GpuSlot` asyncio lock serialises every GPU consumer (chat LLM,
  planner, optional vision model). Requests wait or are deferred; they never
  load a second model concurrently.
- The Ollama client holds the shared slot until the HTTP response closes,
  including early stream exits and cancellation. It sends one request per call
  and forwards assistant content. Callers validate structured content locally.
- If Ollama is unreachable: chat returns a clear error and the UI offers
  explicit worker selection; deterministic tools still work.

## 8. Workers

```python
class Worker(Protocol):
    name: str
    async def health(self) -> WorkerHealth: ...
    async def run(self, req: WorkerRequest, emit: EventSink) -> WorkerResult: ...
    async def cancel(self, task_id: str) -> None: ...
```

- `MockWorker` first; all automated tests use it or recorded fixtures.
- Health states: `available | auth_required | rate_limited | unavailable |
  disabled | unknown`. Quotas are shown only when the provider reports them.
- Codex: `codex exec --json --sandbox read-only ...` (verify flags against the
  installed version's `--help`). The worker can receive up to 64 KiB of JSON
  context through stdin. It includes only UTF-8 copies on the export's trusted
  approval list after Windows handle and digest verification (ADR-017).
- Claude Code: `claude -p --output-format stream-json` with a restricted
  `--allowedTools` list and a supported non-bypass permission mode.
- **Isolation**: cloud workers always run inside an isolated copy under
  `%LOCALAPPDATA%\AURA\workspaces\<task_id>\` that contains only the files the
  owner approved. The provider sandbox is defence-in-depth, not the boundary.
  The exporter receives an approved list of project-relative paths and SHA-256
  digests from trusted backend callers. It verifies the open Windows handle and
  the approved digest before copying each file into `files/`. It publishes the
  complete snapshot together with a sibling `manifest.json` and removes the
  workspace on exit unless retention was requested. Worker integration is separate.
- No automatic fallback to paid APIs. No credential reuse outside official CLIs.

### Project Terminal

An explicit paired chat request such as `check Python syntax for AURA`
selects a registered project by name or ID. If exactly one project is
registered and active, its name can be omitted. Chat previews the actual
argument list and generated workspace. The approval binds those values,
the trusted stdin checker, the time limit, the project root and the exact
file digests.

The leased Windows worker rechecks scope, exports Python files from
`backend/app`, `backend/tests`, `src` and `tests`, and consumes approval
before starting the process. It runs the built-in syntax checker in the
export using the Job Object runner with a 10-second deadline and 4 KiB
output limit. The checker parses source bytes without importing the project
or running its tests. The regular task cancellation and workspace cleanup
paths apply. Chat renders the exit code and bounded diagnostics.

### Approved CLI reviews from chat

Both providers start disabled. To opt in, the host operator supplies
trusted installation directories in the local AURA `config.toml`. An
empty list disables that provider. The existing resolver supports a native
executable, or the official npm installation with a trusted Node root.

```toml
[cli_workers]
codex_roots = ['C:\Trusted\Codex']
claude_roots = ['C:\Trusted\Claude']
```

Paired chat selects the configured provider and an active project and
supplies one to eight relative paths to source or text files, up to 16 KiB
per file and 64 KiB of serialized CLI input. The approval displays the
provider, registered root, exact instruction and file list. It binds each
path and digest to the task and expires after ten minutes. Changed inputs
require a new approval.

The dispatcher holds a cloud lease and consumes the approval once on a
verified export. Chat-mode adapters use a separate empty working directory
and supply the instruction and approved UTF-8 text on stdin. Codex keeps
its read-only sandbox with shell and integrations disabled. Claude runs
with built-in tools disabled and MCP blocked. Results contain the bounded
answer or a normalized provider failure. Cancellation reuses the
dispatcher and process-tree lifetime controls.

The option names follow the [Codex configuration reference](https://developers.openai.com/codex/config-reference)
and the [Claude Code CLI reference](https://code.claude.com/docs/en/cli-reference).

### Adaptive routing

`app/routing/router.py` is a pure selector governed by ADR-022. Callers supply
the task capability and privacy requirement, observed host headroom, and
trusted candidate eligibility, demand, and ranking inputs. CPU is expressed
as a fraction of capacity, RAM and VRAM in MiB, and concurrency as free
slots. Unknown headroom blocks candidates that need that resource.

Only eligible candidates receive the §10 weighted score. Capability, speed,
and reliability arrive as normalized scores for the task category. Hardware
uses the smallest fraction of measured headroom left after the candidate's
demand.
The weights sum to 0.95 as written in the plan. Unknown quota stays absent
from the observations, carries a flag, and contributes at the neutral value
of 0.5 during ranking. An explicit worker request restricts the candidate set.

Each decision includes a reason and candidate assessments. Policy decisions
and scoped approval evidence come from trusted callers. The selector has no
runtime side effects.

The live chat adapter admits deterministic reads through the local dispatcher
and checks resource and readiness observations before calling Ollama. The
`[routing]` settings accept `local_model_min_available_ram_mib` (1024 by
default), `local_model_min_available_cpu_percent` (5), `local_model_min_free_vram_mib`
(0), and `local_model_min_battery_percent` (15 while on battery). The RAM and
CPU values are admission reserves. Unknown, invalid, or stale readings cannot
satisfy a positive reserve. A configured VRAM reserve uses a single valid GPU
reading. The shared GPU slot still serializes the actual model calls.

Requests admitted by the deterministic reader do not wait for model health or
hardware observations. Inference that cannot be admitted returns a deferred
receipt. Explicit CLI requests retain the selected provider and require its
existing exact file approval. A paired client can submit `local_only: true`
to disallow that cloud proposal. Configured CLI adapters have unknown readiness
until verified, and no quota values are fabricated. Chat receipts contain the
route status, worker, and bounded reason strings. They survive chat reloads.

### Read-only review workflows

Trusted backend callers can queue a validated review graph of up to three
steps through `enqueue_review_workflow`. The task claim uses the existing
local lease. An explicitly configured review worker can run named Claude
and Codex fixtures in dependency order. The public task API has no
review submission path, and default startup leaves the worker unregistered.

Migration `0004` adds project facts, a task-level snapshot of explicitly
selected facts, and step summaries. Fact writes come from trusted backend
callers. Each step receives structured JSON with its instruction, the frozen
fact snapshot, and summaries of successful direct dependencies. A summary
has a limit of 768 UTF-8 bytes and the full packet has a 4096-byte limit.
Step start and completion verify the task lease and project scope. On
failure or interruption, the queue finalizes unfinished steps and keeps
completed summaries for inspection. Recovery does not automatically rerun
interrupted tasks. See ADR-023.

### Verified Downloads workflow

Use `run Downloads workflow for AURA` with a registered project name. The
workflow previews the project root, the fixed offline AURA browser check,
and the one-shot Downloads ticket in one approval. It runs these checks
in order under the existing local task lease:

1. List direct children of the approved root through the scoped project
   tool. Record a count, with file names omitted from the workflow result.
2. Use the installed Microsoft Edge and the frontend's Playwright package
   to render the trusted built AURA shell in a temporary profile. Fulfill
   only fixed public assets and a synthetic unauthenticated session
   response. Network connections and downloads are disabled.
3. Consume the approved Explorer ticket after both earlier checks have
   succeeded. Verify the Downloads result through the existing helper.

Step events and bounded evidence are persisted. A checked success records
the versioned workflow for that project. `rerun verified Downloads workflow
for AURA` requires an earlier verified receipt and requests a fresh
approval with a fresh Explorer ticket. Start the helper in its dedicated
Explorer mode before requesting the workflow. A failed check stops the
workflow. No automatic retry or external browser URL is accepted.

## 9. Windows-specific design

- **Event loop**: asyncio subprocesses require the Proactor event loop (default
  on Windows). `uvicorn --reload` can switch to a selector loop and break
  subprocesses → Phase 1 includes a test; dev reload is only for API work.
- **Process tree**: the base Python launcher waits for argv on a private pipe
  until assigned to a Job Object with `JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE`
  (via `pywin32`). The runner stops the entire job on cancellation, timeout,
  or launcher exit. Job assignment failure prevents worker startup (ADR-016).
  Tests wait on real child and grandchild process handles to verify termination.
- **Process I/O**: the internal runner accepts trusted argv and an absolute
  working directory and gives the worker only the OS-required `SystemRoot`
  environment value. It concurrently drains stdout and stderr, with a shared
  byte budget for captured and streamed output. Job Objects manage process
  lifetime. Filesystem and provider isolation are enforced separately (§8).
- **Executables**: resolve `codex`/`claude` once at startup to trusted absolute
  paths. npm `.cmd` shims are resolved to `node.exe <entry.js>`; never launch
  through `cmd.exe /c` with untrusted arguments.
  The resolver accepts trusted installation directories from the backend. It
  does not search PATH or read shim contents. It prefers native executables and
  validates both Node and the known package entry point for npm installations.
  Health probes use fixed version and sign-in status commands with bounded
  output and a neutral temporary working directory. They return the parsed
  version and local status without exposing probe output or establishing
  subscription eligibility. Provider adapter wiring is separate.
- **Paths**: canonicalise with `Path.resolve(strict=True)`; reject UNC, `\\?\`,
  alternate data streams (`:` after drive), reserved device names, 8.3 short
  names, and any component that is a reparse point (junction/symlink); then
  require the result to be inside a registered project root.
- **Sleep**: call `SetThreadExecutionState(ES_CONTINUOUS|ES_SYSTEM_REQUIRED)`
  only while a task is RUNNING; clear it afterwards.
- **Battery**: monitor reports AC/battery; router may defer local LLM jobs.

### Host and worker monitoring

The backend takes one sample at startup and refreshes it every 15 seconds by
default. Paired dashboard clients share the most recent completed sample.
Set the interval in `%LOCALAPPDATA%\AURA\config.toml` and restart the backend.
The accepted range is 5 to 3600 whole seconds.

```toml
[monitoring]
interval_seconds = 15
```

Unavailable GPU and battery readings are returned as null. The local Ollama
check reads its model list and reports an observed HTTP 429 as rate-limited.
Codex and Claude Code remain disabled while unregistered. Reported quota
remains unknown. Per-sample wall and process CPU times are available at debug
log level. See ADR-021 for the sampling lifecycle.

Run the standalone overhead benchmark from `backend/`:

```powershell
.venv\Scripts\python.exe -m app.monitoring.benchmark --samples 30 --spacing 0.5
```

It includes one discarded warm-up sample. Wall time includes the optional
NVIDIA subprocess and local Ollama request. The reported CPU time covers the
Python process and its threads.

## 10. Security architecture

| Layer | Control |
|---|---|
| Network | Default bind is `127.0.0.1`. Phone access uses `tailscale serve` (HTTPS, tailnet only). Local development can opt into a non-loopback address with the startup flag in ADR-014. |
| Auth | One-time pairing code printed on host console → random session id in HttpOnly, Secure, SameSite=Strict cookie; sessions revocable from host. CSRF header on mutations. Strict CORS (same origin only). |
| Policy | Default-deny rule table (plan §11). LLM output is only a proposal. |
| Approvals | Bound to SHA-256 of {task, action, worker, file scope, data scope}, with expiry. Any scope change → new approval. |
| Files | Path guard (§9) + secret denylist (`.env*`, `*.pem`, `*.key`, `id_*`, credential dirs). |
| Data egress | Exact file list shown before any cloud dispatch. Redaction of secrets in prompts, logs, events. |
| Audit | Append-only `audit_logs` for auth, approvals, dispatch, cancel, desktop actions. |
| Limits | Max 3 plan steps, per-task timeout, max output bytes, 1 repair attempt, no auto-retry of side-effecting tasks. |
| Emergency stop | Stops dispatch, cancels active jobs, revokes desktop control. |

Threat model: see plan §11. Security tests start in Phase 1.

The approval service accepts proposals only from backend callers. Scope hashes
cover the task, tool, action, worker, project, ordered relative paths, input
digests, sensitivity flag, and expiry. Review records expire after ten minutes.
The authorization gate checks the running task and its current lease, resolves
declared paths through the project registry, and consumes a matching approval
once in the same transaction as the audit entry. Cloud sharing and source
writes require a host-verified isolated workspace. Source writes also require
a checkpoint and separate authorization for applying or merging changes.
Decision and authorization audits store outcomes and task IDs.

The current mock task path performs no protected I/O. A protected runner must
recompute scope from its exact inputs and call the authorization gate before
acting. The service does not provision a workspace or perform any action.

### Isolated changes and rollback

Trusted backend callers use `CheckpointService` to prepare a bounded
snapshot of selected existing, regular UTF-8 files. An edit approval opens
a digest-checked copy outside the project. The service stores the proposed
contents and exposes a unified diff through its internal preview interface.
Migration `0005` stores snapshots and operation state in SQLite.

The edit, apply, and rollback approvals are separate and single-use. Apply
and rollback bind the operation, active task, path list, and both exact
versions of the change. A fresh task in the same project can obtain its own
approval after the original task ends. Paired clients can review and request
the scoped CLI checkpoint operations described below.

Apply compares all changed files to their snapshot. Rollback compares
those files to the applied version. Both acquire Windows file handles
that prevent competing writes and deletion during the comparison and
operation. A mismatch aborts before modifying any file. The service
writes through the held handles and attempts to restore all touched
files on a write error. [Win32 file share modes](https://learn.microsoft.com/en-us/windows/win32/api/fileapi/nf-fileapi-createfilew)

SQLite records an intent before file writes. Recovery can reconcile an
interrupted operation when the entire set matches one known side. For
mixed or changed content, the trusted caller can inspect the retained
versions through `recovery_snapshot` and resolve the files manually.
See ADR-024.

The local tool registry exposes `get_system_status` and `list_project_files`
to backend callers. Both require a current local task lease and a successful
policy check. A directory listing is tied to the task's registered project and
returns at most 100 direct entries after applying the path guard to each name.
It does not open file contents. System status uses psutil and an optional
read-only `nvidia-smi` query from a Windows driver directory. Missing NVIDIA
metrics are reported as unavailable while CPU and RAM remain available.
Chat action plans pass the local tool policy before queueing. The dispatcher
executes their persisted steps in dependency order, and each invocation
rechecks policy and its task lease through the registry. Structured tool
results are available in task detail and the final SSE event.

## 11. Desktop control (Phase 7)

Separate `desktop_helper` process running in the owner's interactive session,
with a local named pipe scoped to the Windows logon SID (ADR-025). The owner
starts it manually in a foreground console, which displays its active status.
The importable IPC client queries the existing helper. Status is enabled by
default. UIA reads require a separate foreground opt-in and the backend has
no generic HTTP route for helper actions. Paired chat can queue a fixed
Downloads command read when the host enables `--enable-chat-downloads`
(ADR-031). The read uses the local task lease and the same-logon pipe.
[Windows named pipe access control](https://learn.microsoft.com/en-us/windows/win32/ipc/named-pipe-security-and-access-rights)

- **7a — read-only**
  - Windows UI Automation via `comtypes`: window list, focused element, and
    a bounded foreground-window tree. A short-lived client checks elements
    and raw ancestors for password protection before fetching structural
    names or traversing a branch (ADR-026).
  - OCR: The owner-facing console command processes one bounded PNG via
    `Windows.Media.Ocr`. The test host supports `en-US`; explicit Tesseract
    fallback handles Thai when Windows OCR lacks a Thai recognizer.
  - Optional Ollama vision is **disabled by default**. The internal client
    accepts an approved bounded PNG, requires a local vision model, and
    shares the chat and planner GPU slot. See the
    [desktop helper guide](desktop_helper/README.md) for host settings.
  - Screenshots only on explicit request, never continuous; host shows an
    indicator while capturing.
- **7b — control (after 7a is accepted)**
  - Prefer UIA Toggle. The opt-in fallback sends a bounded native click to
    the approved checkbox handle (ADR-029).
  - Input ownership `NONE | HUMAN | AI` with lease + heartbeat; human input
    always wins; AI never takes control back automatically.
  - Every action passes policy + approval and is audit-logged.
  - Scope (ADR-027): one owner-approved toggle of one named native checkbox
    per helper run. Approval is the host console launch; the phone can only
    call the CSRF-protected `POST /api/v1/desktop/stop`, which latches until a
    new helper starts. The stop reply distinguishes revoked control from an
    already dispatched action with an unconfirmed outcome. See the
    [desktop helper guide](desktop_helper/README.md).

### Approved Downloads actions

The dedicated `--enable-chat-explorer` helper mode accepts two explicit chat
requests. Open Downloads targets the Windows Downloads known folder on a
fixed local drive. Minimize Downloads binds a single visible Explorer
window and requires that window to be foreground on the host. Chat previews
the operation and the target before the paired owner approves.

The approval binds a one-shot helper ticket to the task ID and window ID.
The helper checks the folder, window identity, enabled minimize control, and
host input before dispatch. Opening is confirmed by Shell window discovery.
Minimizing is confirmed by the selected window's iconic state after the
native system command. Native work is asynchronous so the authenticated
`stop` and `takeover` commands remain available. Once a native action has
crossed the dispatch boundary a stop may leave the result unconfirmed.
See the [Windows system command reference](https://learn.microsoft.com/en-us/windows/win32/menurc/wm-syscommand)
and the [desktop helper guide](desktop_helper/README.md).

## 12. Frontend

React + TypeScript + Vite + Tailwind, built to static files. Screens: Chat,
Tasks, Task detail, Approvals, Resources, Settings (plan §4). SSE with
`Last-Event-ID` reconnect. The service worker caches only the app shell, never
authenticated API responses (ADR-019). The production build generates a
versioned list of exact public shell URLs. Precache fetches omit credentials.
The worker does not handle API, SSE, health, or mutation requests. Offline use
can load the shell and requires the host for authenticated data. Mock data
must be visibly labelled.

## 13. Testing strategy

| Level | Tooling | When |
|---|---|---|
| Unit (pure logic) | pytest | From Phase 1 |
| API / integration | pytest + httpx ASGI client, temp SQLite | From Phase 1 |
| Security fixtures | pytest (traversal, junction, secrets, scope mutation, auth) | From Phase 1 |
| Worker adapters | Recorded JSON/JSONL fixtures | Phase 3 |
| Frontend unit | Vitest | From Phase 0 skeleton |
| E2E / mobile layout | Playwright | Phase 4 |
| Evaluation | `evals/run_eval.py` | Phase 5 |

Normal test runs never call real cloud services.

## 14. Dev tooling (not part of AURA)

`tools/devboard/` — a zero-dependency local dashboard that parses
`TASKS.md`, `PROGRESS.md`, `DECISIONS.md` and `git log` to show development
progress. Run `python tools/devboard/devboard.py` → http://127.0.0.1:8765.

### Version 2 baseline and integration map

The completed Phase 0–7 baseline is Git `6ea01cf` with 58 tasks.
`TASKS.md` maps the 13 Version 2 work items to phases 8–13. The Devboard
calculates both scopes from task status, and `PROGRESS.md` records automated
and live evidence separately. See ADR-036 for the integration boundary.

| Existing path | Reuse in Version 2 |
| --- | --- |
| `api/auth.py`, `api/chat.py`, `api/tasks.py`, `api/approvals.py`, `api/events.py` | Keep pairing, sessions, chat, task previews, decisions and resumable SSE as the user-facing entry points. |
| `agents/chat_intent.py`, `agents/orchestrator.py`, `agents/planner.py`, `schemas/plan.py`, `tools/registry.py` | Keep known intents and the scoped tool catalog. Validate model-selected typed actions through the same boundary. |
| `projects.py`, `security/paths.py`, `security/policy.py`, `security/approvals.py` | Keep registered roots, path checks, exact approval scope and one-use dispatch checks. |
| `execution/state_machine.py`, `execution/queue.py`, `execution/dispatcher.py`, `execution/events.py`, `workers/base.py` | Keep persisted task state, leases, cancellation and evidence. Use the same worker interface for new adapters. |
| `api/desktop.py`, `desktop_helper/control.py`, `desktop_helper/ipc.py`, `desktop_helper/uia.py` | Keep Windows ownership, emergency stop and native observation. Verify live stop before adding desktop input. |
| `workers/workflow.py`, `workers/workflow_browser.py`, `workers/explorer.py` | Keep the fixed Downloads workflow and offline browser check. Add typed MCP capabilities and step graphs incrementally. |
| `workers/codex.py`, `workers/claude.py`, `workers/chat_review.py`, `workers/terminal.py`, `execution/workspace.py`, `execution/checkpoints.py` | Keep approved read-only reviews and restricted syntax checks. Reuse isolated exports and checkpoint guards for future edits. |
| `workers/ollama.py`, `monitoring/gpu_slot.py`, `monitoring/monitor.py`, `routing/router.py`, `evals/run_eval.py` | Keep the single GPU slot, measured signals and hard constraints. Reuse fixture replay for comparison. |
| `frontend/src/pages/`, `frontend/e2e/` | Extend the paired PWA with actual previews, approvals, step evidence and route explanations. |

Paths above are relative to `backend/app/` unless they name a repository
directory. The audited runtime uses Python 3.12 and the existing frontend
Playwright 1.66.1 lockfile. MCP adoption candidates, pending compatibility testing:

| Candidate | Upstream release observed | License | Adoption gate |
| --- | --- | --- | --- |
| [Official MCP Python SDK](https://github.com/modelcontextprotocol/python-sdk) | [v2.4.1](https://github.com/modelcontextprotocol/python-sdk/releases/tag/v2.4.1) | MIT | Declares Python >=3.11. P8-02 pins it for the Windows Python 3.12 stdio fixture. |
| [Windows-MCP](https://github.com/CursorTouch/Windows-MCP) | [v0.9.1](https://github.com/CursorTouch/Windows-MCP/releases/tag/v0.9.1) | MIT | Declares Python >=3.14. P8-03 uses its handle-specific UIA lookup in a separate runtime. |
| [Microsoft Playwright MCP](https://github.com/microsoft/playwright-mcp) | [v0.0.88](https://github.com/microsoft/playwright-mcp/releases/tag/v0.0.88) | Apache-2.0 | P8-04 pins the CLI for a disposable offline browser fixture. |
| [Pydantic AI](https://pydantic.dev/docs/ai/overview/) | Conditional evaluation | | P9-01 first measures the existing Pydantic planner. |

The release references are research inputs. Each adoption task records the
tested version, installation, schema compatibility and license at its pin.

### MCP fixture transport

P8-02 uses official SDK stdio and session APIs with a fixed Python
interpreter and module launch. The fixture is disabled by default. The
normal doctor reports the SDK version and its explicit probe checks readiness
using a temporary stdio session. The application registers the internal
fixture separately from the planner tool catalog.

The registry produces a scope digest from its `ping` or `pong` request.
Discovery requires one matching versioned tool, exact schemas and a single
bounded catalog page. Immediately before the call the existing policy
requires a running local lease and consumes the exact unexpired approval.
The client accepts only the matching structured echo. It closes each session
after use, on failure or timeout, and on cancellation. The transport is used
only with the trusted bundled fixture and test servers. External adapters
need a separate reviewed transport budget for untrusted wire data.

### Scoped Windows-MCP observation

P8-03 uses Windows-MCP 0.9.1 on Python 3.14 alongside AURA's Python 3.12
runtime. The optional Desktop Helper preflight binds one disposable native
fixture checkbox to its HWND, parent window, PID and process creation time.
The observer rechecks that identity and returns a typed boolean via its fixed
stdio capability. The [stock Snapshot UI tree](https://github.com/CursorTouch/Windows-MCP/blob/v0.9.1/src/windows_mcp/tools/_snapshot_helpers.py)
includes information about other desktop windows, so the wrapper directly
uses the upstream `ControlFromHandle`/ToggleState UIA APIs for the approved
fixture.

Input follows the existing host-approved checkbox controller. The observer
does not grant a lease. Foreground ownership, target revalidation, pre-input
audit, emergency stop and native postconditions remain in charge of the
single toggle. See ADR-038.

### Scoped Playwright MCP fixture

P8-04 starts the pinned Microsoft Playwright MCP CLI over stdio with a fresh
headless Edge context. AURA owns its init-page hook. The hook fulfills fixed
fixture responses locally, aborts all other requests, and closes WebSockets.
The context is offline with service workers and downloads disabled.
No HTTP fixture listener is necessary.

The registry binds approval to the exact synthetic form URL and consumes it
under the existing local worker lease. The second synthetic origin requires
its own approval. Input acts only on a known fixture textbox and button found
in successive accessibility snapshot revisions. The backend reports
verification only after the expected postcondition appears on the scoped
page. The fixture is internal, and its scratch directory and browser are
disposable. See ADR-039 for the boundary around future live browse routes.

### Bilingual scoped chat planning

P9-01 keeps exact commands and adds a scoped model path for Thai and
English paraphrases that ask for current metrics, top-level files or
controls in Downloads. Only one local read and its explicit project
selection can enter the model catalog. The intent, tool, worker hint and
project must match the host scope after validation. One repair is allowed.
An explicit reference to the selected project uses the verified selection
directly.
The action prompt receives the current request and host scope. Ordinary
chat keeps its conversation context and reply-only schema.

A short named-metric follow-up requires a preceding user request for
system metrics. The Downloads open paraphrases use the original
Explorer approval and dispatch path. Ambiguous requests can produce a
clarification. ADR-040 records the boundary between chat and proposed action.

### Verified local read workflows

The chat planner can turn a Thai or English sequence of up to three
distinct supported reads into ordered task steps. For example, ask to
check system status, then list files in a registered project identified
by its ID. The existing plan schema checks dependencies and cycles before
the orchestrator stores the topological order. The local worker validates
the persisted graph before dispatch. Every individual tool also checks
the existing local lease and policy.

Each step has a type-specific postcondition and a bounded evidence receipt.
Steps run serially. A failed or unverified step, revoked lease, cancellation,
or deadline prevents later reads. The task API and PWA show dependencies,
per-step progress and evidence, distinguishing a step never started from a
started step without a verified result. The existing terminal and restart
handling remains authoritative. The fixed approved Downloads workflow keeps
its dedicated browser, ticket and replay rules (ADR-041).

### Approved CLI edit proposals

Paired chat offers a separate edit proposal mode for each configured coding
CLI. Its approval binds the provider, request, registered project and exact
list of existing files with their digests. Read-only review is the default.
The CLI retains its read-only tool restrictions, receives the approved text
over stdin and returns a structured list of proposed replacements.

AURA validates the proposal, then opens and verifies each affected copy
before writing. The temporary workspace is disjoint from the registered
project. The result contains a bounded diff and before/after digests. AURA
removes the temporary workspace after the run. Applying a proposal and
rolling it back are separate operations (ADR-042).

### Paired checkpoint review

Validated CLI proposals keep exact before and after bytes in the existing
checkpoint table. The paired task detail reads the diff and requests a
specific operation using the displayed diff digest. The approvals screen
shows the same diff. After apply, it shows the reverse diff for rollback.
The dispatcher runs verification, apply and rollback as three distinct
local tasks, each with a fresh, expiring approval.

Verification exports the changed files to a digest-checked disposable tree,
stages the proposal there and runs the fixed Python and JSON syntax checks
with the bounded Windows process runner. Every changed file needs a
supported check. The verifier does not import or execute project code.
A recorded successful verification is required for apply. Apply and
rollback use the existing locked checkpoint writer and recheck every
target's exact contents before mutation. Drift leaves all targets untouched.
The existing checkpoint intent and recovery rules cover interrupted writes.
See ADR-043.

### Scoped coding workflows

Paired clients can submit `POST /api/v1/coding-workflows` with an idempotency
key, a project ID, and explicit `reviewer` and `implementer` inputs. Each
input names a distinct configured provider and contains its own instruction
and relative file list. `GET /api/v1/coding-workflows/{id}` reports the role
states and task IDs. The existing Tasks and Approvals interfaces show and
authorize the individual requests.

The backend freezes both file scopes on submission. A successful reviewer
task makes the implementer's exact scope eligible for a new approval. A
successful edit proposal makes the fixed local checkpoint verification
eligible for another approval. The next request and its predecessor's
success are committed together. The provider packets contain their own
approved inputs. A predecessor's success is a gate and its response text
stays in its own task. Denial, failure, timeout, cancellation, or file drift
prevents further steps. Proposals with no changes end at implementation.

Migration `0006` retains the workflow links and the frozen implementation
scope. The existing provider and checkpoint workers check each task's own
lease and single-use approval. Verification concludes the workflow. Applying
and rolling back are separately approved checkpoint operations. See ADR-044.
