# Architecture Decision Records

Format is defined in `AGENTS.md` §6. Newest decisions at the bottom.
Deviations from `AURA_PROJECT_PLAN.md` must be recorded here before coding.

## ADR-001: Shared agent documentation system
- Status: accepted
- Date: 2026-12-20
- Context: Development alternates between Claude Code and OpenAI Codex, which do not share memory.
- Decision: `AGENTS.md` holds all rules (read natively by Codex); `CLAUDE.md` imports it. State is handed off only through `TASKS.md`, `PROGRESS.md`, and `DECISIONS.md` with strict, parseable formats.
- Consequences: Agents must update these files every session. A dev dashboard can parse them.

## ADR-002: Single backend process with in-process dispatcher
- Status: accepted
- Date: 2026-12-20
- Context: 16 GB RAM laptop; plan forbids always-on Redis/Postgres/Docker.
- Decision: One uvicorn process runs FastAPI plus an asyncio dispatcher loop backed by SQLite. No Celery, broker, or separate worker service.
- Consequences: Simple to run and debug. Concurrency is limited (fine for single user). Crash recovery relies on lease + INTERRUPTED state.

## ADR-003: SQLite WAL + SQLAlchemy + Alembic, single baseline migration
- Status: superseded by ADR-015
- Date: 2026-12-20
- Context: Plan specifies SQLite/SQLAlchemy/Alembic; schema will churn early.
- Decision: Keep the stack; maintain one baseline migration (regenerated) until the end of Phase 1, then only additive migrations.
- Consequences: Less migration noise early; after Phase 1 data must be migrated properly.

## ADR-004: SSE for server→client events, POST for commands
- Status: accepted
- Date: 2026-12-20
- Context: Plan chooses SSE; WebSocket adds complexity without need.
- Decision: SSE with monotonic `task_events.id` as event id and `Last-Event-ID` resume.
- Consequences: Works through `tailscale serve`; one-directional is sufficient.

## ADR-005: GPU slot — one GPU model loaded at a time
- Status: accepted
- Date: 2026-12-20
- Context: 4 GB VRAM cannot hold Qwen3 4B plus a vision model plus KV cache.
- Decision: Ollama with `OLLAMA_MAX_LOADED_MODELS=1`, `OLLAMA_NUM_PARALLEL=1`, short `keep_alive`; backend `GpuSlot` lock serialises chat, planner, and optional vision. Qwen3 planner calls use `think=false`.
- Consequences: Requests may wait for model swaps (seconds). Predictable memory use.

## ADR-006: Windows Job Objects for process-tree cancellation
- Status: superseded by ADR-016
- Date: 2026-12-20
- Context: CLI workers spawn child processes (node, git, shells); killing the parent leaves orphans.
- Decision: Assign every worker process to a Job Object with KILL_ON_JOB_CLOSE using `pywin32`; `psutil` descendant kill as fallback.
- Consequences: Adds `pywin32` (native, Windows-only) dependency. Tests must spawn grandchildren to verify.

## ADR-007: Isolated workspace copy is the security boundary for cloud workers
- Status: accepted
- Date: 2026-12-20
- Context: `cwd` is not a boundary; provider sandboxes on Windows are limited and version-dependent.
- Decision: Cloud workers always run in a fresh copy under `%LOCALAPPDATA%\AURA\workspaces\<task_id>` containing only approved files. Provider sandbox/permission flags are defence-in-depth. If isolation cannot be guaranteed, write/command modes stay disabled.
- Consequences: Extra disk/IO per task; write tasks require a diff-and-apply step (Phase 6).

## ADR-008: Remote access via `tailscale serve`, backend bound to localhost
- Status: superseded by ADR-014
- Date: 2026-12-20
- Context: Plan requires private network access without public ports.
- Decision: Backend binds `127.0.0.1` only; `tailscale serve` provides HTTPS on the tailnet. No binding to the Tailscale interface, no public Funnel.
- Consequences: No firewall rule changes needed. Requires Tailscale on host and phone.

## ADR-009: Pairing-code authentication with HttpOnly session cookies
- Status: accepted
- Date: 2026-12-20
- Context: Plan requires app-level auth beyond network access, revocable sessions, CSRF protection.
- Decision: Host prints a short-lived one-time pairing code; phone exchanges it for a random session id stored hashed in DB, sent as HttpOnly/Secure/SameSite=Strict cookie. Mutations require a CSRF header. Sessions revocable from the host.
- Consequences: No passwords stored. Pairing requires physical access to the host console.

## ADR-010: Desktop control via separate helper; UIA and Windows OCR before vision
- Status: accepted
- Date: 2026-12-20
- Context: The architecture brief adds Windows UI Automation, OCR, and optional local vision models. The original plan (Phase 7) only mentions desktop preview and human/AI control handoff. This is a scope addition approved by the owner on 2026-12-20, placed in Phase 7.
- Decision: Phase 7a is read-only: UIA tree + Windows built-in OCR (`Windows.Media.Ocr`), vision model opt-in and disabled by default (uses GPU slot). Phase 7b adds control via UIA patterns first, `SendInput` as fallback, with ownership lease, approvals, and emergency stop. Runs in a separate `desktop_helper` process in the interactive session.
- Consequences: Structured, light-weight screen understanding fits the 4 GB VRAM budget. Thai OCR support must be verified; Tesseract is an opt-in fallback.

## ADR-011: Defer Playwright to Phase 4
- Status: accepted
- Date: 2026-12-20
- Context: Playwright browsers are large; there is no real UI until Phase 4.
- Decision: Phases 0–3 use pytest and Vitest only. Playwright is introduced in Phase 4.
- Consequences: Smaller setup; E2E coverage starts with the PWA.

## ADR-012: Root-level technical docs
- Status: accepted
- Date: 2026-12-20
- Context: Plan §6 lists `docs/architecture.md`; the agent brief requires `ARCHITECTURE.md`.
- Decision: Use root `ARCHITECTURE.md`; `docs/` holds only `security.md` and `api.md` when they are written.
- Consequences: One canonical architecture document.

## ADR-013: Zero-dependency dev dashboard
- Status: accepted
- Date: 2026-12-20
- Context: Owner wants a simple UI to watch vibe-coding progress.
- Decision: `tools/devboard/` — Python stdlib HTTP server on 127.0.0.1:8765 plus one static HTML page; parses the shared docs and `git log`. Not part of the AURA product.
- Consequences: Docs must keep the formats in `AGENTS.md` §6; parse failures appear as warnings.

## ADR-014: Explicit non-loopback startup override
- Status: accepted
- Date: 2026-12-20
- Context: P1-01 requires loopback by default plus an explicit opt-in and warning for a non-loopback host.
- Decision: Normal AURA startup binds `127.0.0.1`. The operator can permit a configured non-loopback IP address for a local development run by passing `--allow-non-loopback` to `python -m app.main`. The flag is accepted only as a startup argument. Remote access continues through `tailscale serve` over a loopback bind.
- Consequences: A non-loopback address from environment or TOML causes startup to fail unless the operator passes the flag. An opted-in startup emits a warning before calling Uvicorn.

## ADR-015: Preserve the published SQLite baseline
- Status: accepted
- Date: 2026-12-20
- Context: Revision `0001` has been published and can already be present on an owner's database. The persistent queue needs additional task columns and indexes.
- Decision: Keep SQLite WAL, SQLAlchemy, and Alembic. Preserve revision `0001` and add revision `0002` for queue fields and uniqueness indexes. Apply later schema changes as new revisions.
- Consequences: A database stamped with `0001` can advance with `alembic upgrade head` while preserving tasks, sessions, and event history.

## ADR-016: Require Job Object assignment before starting worker commands
- Status: accepted
- Date: 2026-12-21
- Context: Assigning a running worker after launch can leave its earlier descendants outside the job. A best-effort process snapshot cannot guarantee tree termination.
- Decision: Start a minimal trusted Python launcher blocked on a private pipe. Assign the launcher to a pywin32 Job Object with kill-on-close and no breakaway before sending the worker argv. Fail closed when assignment fails. Use Proactor subprocess pipes for output.
- Consequences: Worker processes start inside the job and cancellation terminates the full tree. Job Object support and a compatible host job are required. The runner remains internal to trusted adapters and the job is a lifecycle boundary.

## ADR-017: Supply approved Codex text through standard input
- Status: accepted
- Date: 2026-12-23
- Context: Codex did not return content through a direct file read in the Windows read-only smoke test. The official CLI can consume provided text as context alongside the positional prompt.
- Decision: Build bounded UTF-8 context from the exporter’s in-memory approval list. Recheck every exported file on a validated Windows handle and verify its digest before launching. Send the serialized context via the existing Job Object launcher as worker stdin. Keep the existing read-only sandbox and approval flags.
- Consequences: File names and contents arrive as task data. An unsafe, altered, non-text, or oversized export fails before launch. Requests without approved files still use closed stdin. Dispatcher registration is separate.

## ADR-018: Expose authenticated read-only dashboard snapshots
- Status: accepted
- Date: 2026-12-23
- Context: Resources and Settings need host telemetry, configured model, and workspace names. The task tool registry serves leased jobs and is not a general UI API.
- Decision: Use dedicated authenticated GET endpoints for a fixed metrics snapshot, worker availability, and a narrow settings projection. Reuse existing collectors and limit the Ollama availability probe to a bounded model-list request. Show unknown quota and CLI health when no observation exists. Keep unregistered cloud workers disabled.
- Consequences: Paired sessions can inspect these snapshots. The API does not expose absolute workspace paths, secret configuration, changes to settings, or arbitrary tool execution.

## ADR-019: Precache only the built public app shell
- Status: accepted
- Date: 2026-12-24
- Context: FastAPI serves the production web client at the same origin as the authenticated API. The client needs an offline shell without persisting session or task data.
- Decision: Serve explicit public shell routes from the frontend build. Generate a versioned, exact precache list from built HTML, scripts, styles, and install metadata. The service worker fetches those files without credentials and only intercepts same-origin GET requests for exact allowlisted URLs.
- Consequences: API and SSE requests always use their normal network path. Offline navigation can open the shell while authenticated views still require the host. The frontend build is required to serve the PWA.

## ADR-020: Run backup and retention as local maintenance
- Status: accepted
- Date: 2026-12-24
- Context: The Windows host needs online SQLite backups and retention without an HTTP maintenance endpoint or a second resident service.
- Decision: Provide a one-shot operator command for nightly scheduling. Open the source database read-only, use SQLite's backup API, verify the standalone snapshot, and publish it in the runtime backup directory before pruning. Apply configurable age limits to managed backups and rotated AURA logs only.
- Consequences: The owner can schedule the command under the Windows account that runs AURA. The application does not create a schedule, apply network settings, or expose backup and retention operations remotely.

## ADR-021: Sample host and worker signals in the backend lifespan
- Status: accepted
- Date: 2026-12-24
- Context: The dashboard previously sampled hardware and Ollama separately on each request. The router will need the same observations even when the dashboard is closed.
- Decision: Run one configurable sampler inside the backend lifespan. Keep the latest timestamped observation in memory and let the existing authenticated dashboard endpoints read it. Reuse the fixed local Ollama model-list probe and hardware collector. Keep unregistered adapters disabled and quota unknown.
- Consequences: Multiple dashboard clients share one bounded sample per interval, and the monitor leaves no telemetry history on disk. Missing readings remain unknown. The sampler stops before the shared Ollama client closes.

## ADR-022: Rank only candidates with verified routing inputs
- Status: accepted
- Date: 2026-12-24
- Context: The Phase 5 router needs deterministic decisions with explainable exclusions. Worker readiness, policy, and quota observations have different sources and confidence.
- Decision: Pass task requirements, host headroom, and trusted candidate observations into a pure function. Check policy, provider eligibility, connectivity, privacy, capabilities, resources, and slots before ranking. Use plan §10 weights, a neutral 0.5 for unknown quota, and worker ID for exact ties. Block aliases sharing a rate-limited provider account. A requested worker constrains the candidate set.
- Consequences: Callers must supply scoped approval evidence and canonical non-secret account groups for cloud candidates. The router reports eligibility and ranking. Dispatch still owns queueing, reservation, approval verification and consumption, and execution.

## ADR-023: Persist fixture review handoffs under a task lease
- Status: accepted
- Date: 2026-12-25
- Context: Dependent Claude and Codex review steps need task-scoped memory across worker calls, with cancellation and recovery governed by the existing queue.
- Decision: A trusted backend entry point queues an immutable review graph and snapshots explicitly selected project facts. The dispatcher executes one leased graph with fixture workers. Each step receives only its instruction, direct dependencies' bounded SQLite summaries, and the frozen fact snapshot as structured data. Start and completion writes verify the current lease.
- Consequences: Worker output cannot update project facts. Failed, cancelled, timed-out, and interrupted tasks follow the existing terminal-state propagation. The review workflow has no public submission route or live provider registration.

## ADR-024: Apply approved file changes from an isolated export
- Status: accepted
- Date: 2026-12-25
- Context: Applying a generated diff to a live checkout must preserve changes made by the owner and keep the rollback scope exact.
- Decision: Reuse digest-bound workspace exports as the isolated editing tree. Persist exact UTF-8 snapshots and proposals in SQLite. Use separate single-use approvals for edit, apply, and rollback. Apply and rollback compare the expected bytes for every changed file before writing through Windows handles that deny concurrent writes and deletion.
- Consequences: The internal workflow supports existing regular text files and leaves Git metadata outside the workspace. It preserves a durable operation intent before filesystem mutation. If restoration cannot be verified after interruption, the checkpoint remains available for recovery.

## ADR-025: Use a logon-scoped named pipe for desktop helper status
- Status: accepted
- Date: 2026-12-25
- Context: The manually launched Windows desktop helper needs authenticated local IPC and a visible host indicator.
- Decision: Use one named pipe with a minimal-access DACL for the current Windows logon SID and reject remote pipe clients. Both sides verify the peer process's logon SID, and the client also verifies the pipe object's owner. The owner launches the helper in a foreground interactive console. P7-01 accepts one bounded status message per connection.
- Consequences: There is no TCP listener or stored application credential. Programs sharing the owner's Windows logon share this status trust boundary. The backend does not launch the helper or expose the pipe remotely.

## ADR-026: Serve bounded UI Automation reads behind an owner opt-in
- Status: accepted
- Date: 2026-12-25
- Context: A desktop provider can return sensitive labels, deeply nested trees, and slow or unavailable COM responses.
- Decision: The foreground helper accepts three fixed UIA requests only when explicitly started with UIA enabled. A short-lived COM client checks the element and its raw ancestors for password state before fetching labels or traversing a branch. Only confirmed safe roles expose labels, and the reader never queries values or text patterns. Limit depth, visits, calls, reply bytes, and child process lifetime.
- Consequences: Unknown password state and inaccessible ancestry hide elements. The status-only default is retained. The Windows-only comtypes dependency provides typed native UIA COM bindings.

## ADR-027: Bound desktop input to a foreground, owner-approved action
- Status: accepted
- Date: 2026-12-25
- Context: A helper running in the owner's session can affect the live desktop. The phone must be able to revoke control independently of a native automation call.
- Decision: Authorize one toggle of an explicitly named native checkbox and its exact top-level window from the foreground host console. Reuse the logon-scoped pipe for fixed lease, action, takeover, and stop messages. Check focus, window identity, geometry, and session input before dispatch. Prefer UIA Toggle; an independent host opt-in allows a single Space key pair on the approved focused checkbox when Toggle is absent. Require a flushed audit record before dispatch. The paired API exposes a CSRF-protected stop operation only. Emergency stop latches until the host starts a new helper.
- Consequences: The first control surface supports one bounded action per approval. Windows input remains available and revokes the lease; an operating-system call already committed to a provider cannot be recalled. No remote action or approval endpoint is introduced.

## ADR-028: Self-hosted fonts and two-step decisions in the PWA
- Status: accepted
- Date: 2026-12-25
- Context: The approved visual design uses Anuphan and IBM Plex Mono. The PWA must work without an external font host, and the service worker caches only exact public shell URLs. The design also called for hold-to-confirm buttons for approvals and emergency stop.
- Decision: Bundle the fonts with the build through the devDependencies `@fontsource/anuphan` and `@fontsource/ibm-plex-mono` (Thai and Latin subsets only). The asset route accepts versioned `woff2` files as `font/woff2`, and the service worker precaches them. Approve, deny, and emergency stop use a visible two-step confirmation dialog instead of press-and-hold, so keyboard and screen-reader users follow the same path. Cancelling the dialog sends nothing.
- Consequences: No third-party requests at runtime. The bundle gains about 0.15 MB of precached font files. A slower decision path for approvals is accepted as a safety trade-off. API, authentication, SSE, polling, and approval checks are unchanged.

## ADR-029: Target native checkbox fallback and qualify stop acknowledgements
- Status: accepted
- Date: 2026-12-25
- Context: Global keyboard injection can race a foreground change. Revoking a lease cannot recall a native action that has already crossed the dispatch guard.
- Decision: Keep UIA Toggle first and replace the opt-in Space fallback with a bounded `BM_CLICK` addressed to the approved HWND. Check the native checkbox state before and after dispatch. Revoke ownership immediately on stop and report separately when the dispatched action is still running or its outcome could not be confirmed.
- Consequences: Input is scoped to the approved native checkbox. Stop prevents future dispatch, and the host and phone can distinguish revocation from a known action outcome.

## ADR-030: Separate local conversation replies from read-only action routing
- Status: accepted
- Date: 2026-12-25
- Context: The small local model confuses tool proposals with ordinary follow-ups and sometimes copies an earlier turn's intent. The chat API exposes only a small read-only tool catalog.
- Decision: Route explicit status and project-list requests from the current turn using trusted project selection and the existing catalog. Continue to send every action through the existing policy gate. All other conversation turns use a text-only reply schema and bounded history without tool definitions.
- Consequences: Conversational model output cannot enqueue work. Unclear or unsupported action requests require clarification. The general structured planner and its replay tests remain available independently.

## ADR-031: Expose a fixed Downloads command-bar read to paired chat
- Status: accepted
- Date: 2026-12-26
- Context: A paired chat should observe a known Explorer window without gaining generic access to desktop content.
- Decision: Reuse the task lease and local tool policy for a fixed Downloads read. A separate host opt-in enables one authenticated named-pipe operation. The helper verifies the Windows Downloads folder and returns a bounded list of known command labels from structural controls. The backend sends no target supplied by a user or model to the helper.
- Consequences: The chat card shows tool status, recognized command labels, and truncation. This view does not expose file names or introduce an input action.

## ADR-032: Run a fixed syntax check from a project Terminal approval
- Status: accepted
- Date: 2026-12-28
- Context: Paired chat needs project-scoped Terminal tasks. A Windows Job Object contains process lifetime, but grants no filesystem sandbox for repository programs.
- Decision: Accept a fixed Python syntax check from explicit chat text. Bind its argv, isolated working directory, registered root and exact source digests to one approval. Run a trusted parser with the existing Job Object runner and return bounded diagnostics.
- Consequences: The first Terminal operation checks copied Python sources in supported project directories. Adding Git commands or executing project-authored tests requires a separate review of their execution boundary.

## ADR-033: Approve one provider and exact text inputs for a chat review
- Status: accepted
- Date: 2026-12-28
- Context: Paired chat can request a review from an official CLI using a registered project. A working directory and a read-only permission mode alone do not define which file contents the model receives.
- Decision: Require host opt-in per provider and explicit project and file selection per turn. Bind the provider, project root, instruction, file paths and digests to one approval. Use the cloud lease and existing adapters with model-facing execution and file tools disabled. Pass verified text over stdin and use an empty working directory beside the copy.
- Consequences: Chat reviews can return bounded analysis and provider errors. They do not reuse conversation history or receive an implicit project export. Automated tests substitute local process fixtures for provider calls.

## ADR-034: Approve fixed Downloads actions through the desktop helper
- Status: accepted
- Date: 2026-12-28
- Context: Paired chat needs a small Explorer action surface that retains the foreground host's ability to take over or stop.
- Decision: An explicitly enabled helper prepares one-shot targets for opening the Windows Downloads known folder or minimizing one uniquely identified foreground Downloads window. Bind the operation and helper target to a task approval before dispatch. Revalidate location, native window identity and input ownership at dispatch. Verify that Downloads is open or that the selected window is minimized. Keep the existing authenticated stop channel available during native calls.
- Consequences: Chat has no arbitrary location, process, keyboard, or pointer action. An expired, changed or already used target requires a fresh proposal. A stop after the native dispatch boundary can leave an unconfirmed side effect.

## ADR-035: Verify fixed workflow steps before using a desktop approval
- Status: accepted
- Date: 2026-12-28
- Context: Paired chat needs to link project, browser, and desktop tools with explicit scopes, verification, and repeatable execution.
- Decision: Use a versioned, fixed workflow on the local task lease. Check the registered project through the scoped file-list tool and render the built AURA shell in an offline, disposable browser. Only then consume the task's approved Explorer ticket to open Downloads. Persist step states and bounded evidence. A successful task receipt records an eligible reusable workflow for that project.
- Consequences: A failed or cancelled check prevents downstream effects. Reusing the workflow builds a fresh plan and requires a fresh approval. The browser uses the installed Playwright package and trusted Microsoft Edge with an isolated profile.

## ADR-036: Extend the completed AURA baseline through scoped integrations
- Status: accepted
- Date: 2026-12-30
- Context: AURA MCP Reuse Implementation Plan Version 2 extends the 58 completed Phase 0–7 tasks with phases 8–13.
- Decision: Track both scopes from TASKS.md. Reuse the typed plan, policy, exact approvals, task queue, leases, workers and event stream for integration. Evaluate the official MCP Python SDK first. Give each adopted server a typed, explicitly enabled adapter with validated input and output. Keep AURA responsible for authorization, process containment, cancellation and verification. Desktop input requires a verified ownership and stop path.
- Consequences: The integration backlog carries its own acceptance evidence. Upstream versions and capabilities require compatibility testing in their adoption tasks. Version 2 can build on the released API and workers incrementally.

## ADR-037: Test MCP stdio through a fixed, approval-gated fixture
- Status: accepted
- Date: 2026-12-30
- Context: The first MCP integration needs an end-to-end SDK and approval boundary test before production adapters are registered.
- Decision: Use a local stdio session per operation and opt in explicitly to a bundled fixture. Recognize only the fixed, versioned fixture capability with exact input and output schema matching. Bind the typed arguments to a one-use AURA approval digest and recheck the active lease immediately before sending the call. Allow only a fixed fixture value and return only the validated structured result.
- Consequences: Discovery and health reveal a readiness status. The fixture uses a fixed interpreter and module with no project or provider context. Production adapters require their own typed contracts, trusted launch configuration, policy rules and tests.

## ADR-038: Bind Windows-MCP fixture observation to a native checkbox
- Status: accepted
- Date: 2026-12-30
- Context: Windows-MCP 0.9.1 requires Python 3.14. Its stock tree snapshot enumerates desktop windows, and its general input tools do not share AURA's one-shot control lease.
- Decision: Run a narrow MCP reader in an isolated Python 3.14 runtime using the pinned Windows-MCP UIA handle lookup. Bind the fixture window and checkbox to their native identities. Expose only a fixed structured observation. Keep input on the existing Desktop Helper controller and require its explicit host handoff, foreground ownership, audit and postcondition check.
- Consequences: The fixture reader carries no general desktop tool catalog, screenshot, or coordinate input. Production Desktop Helper and Downloads paths can run with the reader absent.

## ADR-039: Isolate Playwright MCP navigation to an approved offline fixture
- Status: accepted
- Date: 2026-12-30
- Context: Playwright MCP's origin options do not form a security boundary for redirects. AURA needs scoped browser interaction without exposing a raw browser tool catalog.
- Decision: Use pinned Playwright MCP over stdio with a fresh offline browser context and a host-owned request interceptor. Serve only hard-coded fixture pages. Require one AURA approval for the exact fixture URL and a current task lease before execution. Use a different approval for the simulated external origin.
- Consequences: The adapter can verify typed and clicked synthetic page state and exercise denied navigation without a listener or external traffic. The Downloads pairing-page checker remains independent. Live browsing requires a reviewed transport and a separate scope.

## ADR-040: Bound chat planning to a supported read intent
- Status: accepted
- Date: 2026-12-31
- Context: Exact commands handle common actions, while other chat wording previously reached a reply-only prompt.
- Decision: Keep deterministic commands and add a narrow bilingual gate for structured local read proposals. Resolve explicit references to the selected project directly from host state. Validate the one permitted tool, intent and explicit project again after the model returns. Resolve a short metrics follow-up only against the preceding user read, without supplying conversation history to the action planner. Map complete Downloads open paraphrases onto the existing approval path.
- Consequences: The planner can ask for clarification without dispatching. Its proposals remain subject to the existing tool policy. Conversation replies retain their current history and schema. Pydantic and the existing Ollama client cover this scope.

## ADR-041: Verify persisted local read graphs step by step
- Status: accepted
- Date: 2026-12-31
- Context: The workflow runner needs to expose planned steps and stop when a predecessor is denied, fails verification, or loses its lease.
- Decision: Reuse the typed plan and existing local tool worker for serial graphs of up to three distinct approved read capabilities. Check the entire persisted graph before execution and recheck the lease and predecessors before each step. Persist bounded verification evidence with each transition. Keep the approved fixed Downloads workflow on its existing worker and ticket.
- Consequences: The paired PWA can inspect the plan and evidence. A terminating task leaves later steps unexecuted. Prior step content cannot supply commands or scope for the next read. Recovery retains the existing interruption behavior.

## ADR-042: Stage typed CLI edit proposals in an approved export
- Status: accepted
- Date: 2026-12-31
- Context: A working directory and process Job Object do not confine arbitrary filesystem writes. Existing CLI review adapters already accept scoped file content on stdin.
- Decision: Introduce a separate proposal approval bound to provider, project, instruction, exact UTF-8 files, and their digests. Reuse the input-only CLI adapters and require structured replacements of existing approved files. The host verifies the returned proposal and writes only through guarded handles in a disposable export disjoint from the registered project. Return bounded diff evidence.
- Consequences: The provider receives no AURA file-write capability. Read-only reviews retain their existing scope and approval hash. Applying to the original project, running tests, and rollback require separate tasks and approvals.

## ADR-043: Review checkpoint operations from paired task detail
- Status: accepted
- Date: 2027-01-01
- Context: A temporary CLI proposal must survive cleanup so the owner can review, verify, apply and reverse the same exact bytes.
- Decision: Store validated CLI replacements in the existing checkpoints table. Use a separate leased local task and approval for each verification, apply, and rollback. Run fixed Python and JSON validation on a guarded disposable copy. Require a successful verification task for the checkpoint before apply. Bind each approval to its action, checkpoint, registered root and exact file digests. Reuse the existing conflict-checked mutation service.
- Consequences: Verification parses selected files without executing project code or model-supplied commands. Unsupported proposals require a supported check before apply. Prior proposal results without a retained checkpoint must be regenerated. Rollback only restores checkpoint files whose contents still match the applied version.

## ADR-044: Sequence separately approved coding tasks
- Status: accepted
- Date: 2027-01-01
- Context: The fixture review graph uses one local lease and does not grant two live providers independent access to project files.
- Decision: Submit a fixed reviewer, implementer, and local verifier sequence through a paired API. Freeze each provider's instruction and file digests at submission. Each role uses the existing worker, separate task lease and approval, with the next pending approval created atomically when the previous task succeeds. Only the success gate crosses provider boundaries. The verifier uses the existing approved checkpoint operation.
- Consequences: Denial, cancellation, drift, timeout, or worker failure stops the sequence. An edit with no changes ends successfully without verification. The workflow ends at verification. Applying and rolling back remain separate checkpoint actions. Migration `0006` stores workflow links and the frozen implementer scope.

## ADR-045: Route chat from observed host capacity and scoped permissions
- Status: accepted
- Date: 2027-01-01
- Context: The pure router and host sampler exist, but chat does not yet use their decisions to admit work or explain a route.
- Decision: Use the existing selector for local chat inference and deterministic reads. Check Ollama readiness, fresh host CPU and RAM headroom, configured VRAM and battery limits, and the shared GPU slot before inference. Deterministic reads use the local dispatcher and existing policy without depending on model capacity. Explicit CLI requests use their existing provider and file approvals, and local-only requests cannot create cloud approvals. Store a bounded route receipt on each user turn and show it in chat.
- Consequences: Thresholds are configurable admission reserves. VRAM has no default minimum because the sampler cannot distinguish model residency or determine device placement. Optional VRAM limits require a valid reading from a single GPU. Cloud configuration does not by itself establish readiness, connectivity or quota. The dispatcher and worker retain authorization and execution checks. Route evidence is added to existing chat records without a migration.

## ADR-046: Separate routing replay from host workload measurements
- Status: accepted
- Date: 2027-01-02
- Context: The existing bilingual replay compares four routing strategies on authored responses and synthetic conditions. Its timing cannot represent model latency or resource use.
- Decision: Keep the same corpus, policy and scoring. Seed workload order and compare unique paired tasks for quality. In a separate mode, run equal batches of the actual selector and replay verification on the Windows host and record process measurements and sampled host telemetry.
- Consequences: Host measurements describe the routing workload and sampler scope. Model inference, provider usage and quota remain unmeasured. Repeated trials estimate timing without increasing the number of independent quality examples. Authored capability scores cannot justify new production weights.

## ADR-047: Defer optional integrations pending workflow evidence
- Status: accepted
- Date: 2027-01-02
- Context: Version 2 lists conditional extensions for memory, scheduling, live desktop, provider gateways, graph frameworks, MCP tools and general assistants. The owner has tested mobile access and requested richer desktop interaction. Recorded Windows stop evidence covers a scoped native fixture, with physical phone takeover still unmeasured.
- Decision: Select zero optional integrations in P13-01. Use the evaluation in `evals/optional_integrations.md` as the record of use cases, permission boundaries, resource costs to measure and reconsideration criteria. Prioritize a scoped desktop viewing evaluation if the owner demonstrates a repeated visibility gap and approves the pilot.
- Consequences: All candidates remain deferred or reference designs. A future pilot needs an owner-confirmed workflow, a comparison to the current path, separate approval, and verified security and resource checks before adoption.
