# Playwright MVP checks

From `frontend/` on Windows, with the backend virtual environment installed:

```powershell
npm ci
npx playwright install chromium --only-shell
npm run build
npx playwright test
```

Each scenario opens the compiled app through FastAPI on an ephemeral loopback
port with a freshly migrated temporary SQLite database. Both projects use
Chromium. The phone project emulates iPhone 13 dimensions and touch input.
Model replies are fixtures. The approval scenario uses the built-in MockWorker.

The browser assigns a local read-only task through Chat. A separate scenario
starts in the Tasks form, verifies an approval-required mock task waits for
the displayed scope to be approved, and observes the result in the PWA.
Another scenario drops the first submission response after the server accepts
it, then verifies that retrying from the form opens the original task.
The workflow scenarios show persisted read steps and evidence. An unavailable
Downloads fixture demonstrates that a later project read stays unstarted.
Both scenarios reopen the task after reloading the PWA.

## Project plan §13 acceptance

| Criterion | Verification |
| --- | --- |
| Basic chat | Playwright verifies Thai and English exchanges and persistence using local model fixtures. Live reply quality is outside this run. |
| Routing | Playwright covers manual local selection. `test_routing_fixtures.py` replays auto and manual cases. Adaptive eligibility and scoring rationale remain under P5-02. |
| Output validation | `test_planner.py` covers malformed JSON, invalid worker hints, and unknown tools. |
| Privacy | `test_chat.py` and `test_routing_fixtures.py` check that denied proposals and unavailable cloud selections do not enqueue work. |
| Approval | Playwright covers approval of the displayed scope. `test_policy.py` and `test_phase1_demo.py` cover scope mismatches, denial, and expiry. |
| File boundary | `test_paths.py`, `test_tools.py`, and `test_workspace.py` cover traversal, junctions, excluded files, and out-of-root targets. |
| CLI failure | Codex and Claude Code adapter suites replay auth failures and rate limits. The process runner suite covers timeouts. |
| Task cancel | `test_dispatcher.py` checks persisted cancellation and `test_process_runner.py` checks process-tree shutdown on Windows. |
| Restart | `test_queue.py` and the Phase 1 demo check interrupted state and no rerun after restart. |
| Mobile reconnect | Playwright truncates the first SSE response, then checks the browser resumes against the backend with the last event ID. It also checks result recovery after reload and an idempotent retry through the Tasks form. |
| Hardware pressure | GPU slot and queue tests cover serialization. Scheduling by configured resource thresholds is pending P5-01 and P5-02. |
| Rollback (V1) | Deferred to P6-02. |
