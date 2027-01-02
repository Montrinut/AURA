# Optional integration assessment (P13-01)

Decision date: 2027-01-02. Evidence cutoff: repository `main` at `ce781ee`.
The candidate list comes from section 9 of the Version 2 MCP Reuse
Implementation Plan. This is a workflow and permission assessment. Upstream
version, license, Windows compatibility and deployment claims are checks for
a future approved pilot.

## Evidence and decision

- **Owner-reported usage.** The owner used the paired PWA on an iPhone over
  Tailscale, tried the Downloads workflow, and asked for desktop and terminal
  control from chat. The recorded failure using the phrasing “Run workflow
  download for aura” was a chat-routing gap. It does not establish a need for
  a remote desktop stack. Mobile access is recorded under P4-05 in
  [PROGRESS.md](../PROGRESS.md).
- **Observed in controlled tests.** Paired Chromium displayed controls from
  an actual Downloads window in P7-05. P8-01 used a real Windows named pipe
  and a disposable native window to verify ownership and emergency stop. The
  owner substituted Windows for the physical iPhone stop test. P8-04 used
  offline Edge and approved synthetic origins. P11-03 combined two CLI roles
  using synthetic provider replies, separate approvals and a local verifier.
  See the corresponding entries in [PROGRESS.md](../PROGRESS.md).
- **Observed resource baseline.** The host budget is Ryzen 7 5800HS, 16 GB
  RAM and RTX 3050 Ti with 4 GB VRAM. AURA shares a single local GPU slot. The
  P12-02 router workload used about 34.7 MiB sampled process RSS. It measured
  routing and fixture verification. Model and optional-service costs remain
  unknown for these candidates. See [routing results](README.md#p12-02-measurements-on-january-2-2027)
  and [resource architecture](../ARCHITECTURE.md#1-goals-and-constraints) for context.

**Adopted: zero.** The closest owner request is remote visibility while
operating the desktop. The first conditional pilot would be **view-only for
one explicitly selected window in a disposable Windows session**. Begin only
after the owner records a concrete task for which the paired UIA view is
insufficient and approves the pilot. Remote input would require its own
decision and proof that human takeover and emergency stop work end to end.

## Candidate use cases and permission models

| Candidate from the plan | Existing path and evidence gap | Minimum permission model and acceptance before adoption |
| --- | --- | --- |
| Hermes Agent | Existing CLI workers cover scoped review and edit proposals. A distinct recurring task that requires another general worker is unverified. | Limit a pilot to one typed, read-only action in a synthetic registered project. Bind file list, worker, lease, approval and timeout. Verify rejected actions, no unapproved data egress and process teardown. Measure idle and active cost before considering a resident process. |
| SQLite recall, then Mem0 if justified | Local conversation history and bounded summaries already serve immediate follow-ups. P2-07 and P2-08 measured short-context behavior, with long-horizon recall quality and frequency unmeasured. | Require per-project opt-in, local embeddings and storage, retention, deletion and export. Replay dated synthetic records across sessions. Require zero cross-project retrieval and outbound embedding or generation calls, with cold/warm latency and RSS/VRAM measured. Compare with SQLite using the same corpus. |
| Recurring tasks via APScheduler | The existing maintenance procedure documents a Windows schedule. Recurring requests inside AURA have no measured usage in the evidence reviewed. | Owner approves an exact task template, schedule and expiry. A trigger can enqueue a persisted task under the existing policy. Test revocation, duplicate triggers, missed runs and restart recovery. A stale approval must never authorize a new run. Measure idle cost and remove the scheduler when disabled. |
| Desktop viewing via MeshCentral, noVNC or RustDesk | Paired chat and Windows UIA report a bounded view of Downloads. Richer desktop interaction is an owner request. A repeated task requiring whole-screen viewing and physical-phone takeover are unverified. | Start with one selected synthetic window, a paired private connection, explicit start/stop, visible capture state and no recording or input. Exclude sensitive and unrelated surfaces, and verify stop or disconnect ends capture. Measure bandwidth, input-to-display latency if interactive testing is later approved, frame cadence, CPU/RAM and optional GPU cost. Treat each suggested stack as a research candidate with separate host requirements. |
| LiteLLM | AURA uses loopback Ollama and individually approved CLI adapters. A multi-provider API workload and API credentials have not been established. | Add a route only for an explicitly enabled provider and scoped data. Keep credentials outside prompts and logs. Verify no unapproved fallback, correct offline and rate-limit handling, and measured request cost before adoption. Keep CLI and API entitlements separate. |
| LangGraph | The current SQLite queue has tested dependencies, cancellation, checkpointing and restart behavior. P10-01 and P11-03 demonstrate the supported flows. A persistent workflow that outgrows this executor is unverified. | Keep one authoritative approval, lease and task store. Pilot on a recorded failing graph using synthetic state. Verify restart, cancellation and zero duplicate side effects against the current implementation. Measure dependency, storage and idle overhead. |
| Narrow Filesystem/GitHub MCP or an AURA FastMCP server | Registered project reads, checkpoint actions and public repository maintenance in the development workflow already exist. P8-02 tested a bundled MCP fixture. The product has no measured need for a new file or repository operation. | Allowlist exact typed methods, registered roots or a single repository, bounded outputs and separate read/write authorization. Test schema drift, path escape, unapproved network destinations and replay. Server exposure requires explicit owner approval, paired private access and an independent port review. |
| External browsing through Playwright MCP | Offline isolated-page verification is available. P8-04 tested approved synthetic origins and blocked cross-origin requests. No real origin or user-approved browser transaction was identified for this assessment. | Start on an owner-provided test origin, with isolated credentials and explicit domain and action scope. Recheck redirects and new origins. Add separate consent for exports, uploads or submission, and verify browser teardown and resource cost. |
| Other assistants and interfaces | OpenClaw, Open Interpreter, Agent Zero, OpenHands, LibreChat, Open WebUI, Chainlit and n8n are reference designs in the plan. The recorded tasks do not establish a replacement need. | Reconsider a specific capability after documenting a gap. Demonstrate one bounded use case with the existing approval authority, isolated data and deployment budget. Verify version, license and resource costs before any dependency selection. |

## Reconsideration record

For a future pilot, record the owner-approved workflow, baseline outcome,
failure or bottleneck, expected improvement and the smallest permission
scope. Define a paired benchmark against the existing path using the same
data and host. Record cold/warm wall time, idle and peak RSS, VRAM if used,
network usage if applicable, and any additional resident services. The
proposed pilot must fit the host budget and keep the one-model constraint.
Treat unknown costs and unresolved authorization as reasons to defer.

For P13-01, the relevant regression suites exercise current pairing and
CSRF, project paths, policy, desktop stop, MCP permissions, workflow leases,
checkpoint writes and routing pressure. Their results are recorded in
[PROGRESS.md](../PROGRESS.md). Candidate-specific acceptance tests become
applicable once the owner authorizes a specific pilot.
