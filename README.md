# AURA — Personal AI Command Center

> Adaptive Unified Resource Agent. Windows-first, local-first, single-user.

AURA runs on your own Windows PC. You chat with it from your phone over a
private Tailscale network; a local LLM (Ollama) understands requests and
proposes plans, the backend enforces security policy, and approved work is
delegated to local tools or to the official Codex / Claude Code CLIs.

**Status: Phase 1 local backend demo.** The demo uses MockWorker.
See [PROGRESS.md](PROGRESS.md) for the current state.

## Documents

| File | Purpose |
|---|---|
| [AURA_PROJECT_PLAN.md](AURA_PROJECT_PLAN.md) | Original product spec and roadmap (Thai) |
| [ARCHITECTURE.md](ARCHITECTURE.md) | System architecture and technical design |
| [TASKS.md](TASKS.md) | Development tasks, dependencies, acceptance criteria |
| [PROGRESS.md](PROGRESS.md) | Current phase, session log, test results |
| [DECISIONS.md](DECISIONS.md) | Architecture decision records |
| [AGENTS.md](AGENTS.md) | Rules for all AI coding agents (Codex reads this) |
| [CLAUDE.md](CLAUDE.md) | Claude Code entry point (imports AGENTS.md) |

## Dev dashboard

A small local page that shows phase progress, tasks, the session log, decisions
and recent commits, parsed live from the files above. Python 3 only, no extra
packages.

```powershell
python tools/devboard/devboard.py          # open http://127.0.0.1:8765
python tools/devboard/devboard.py --check  # validate doc formats, no server
# or, from the repository root
.\scripts\devboard.ps1
```

## Target environment

- Windows 11, Ryzen 7 5800HS, RTX 3050 Ti Laptop (4 GB VRAM), 16 GB RAM
- Python 3.12, Node.js LTS, Git
- Ollama (Qwen3 4B), optional: Codex CLI, Claude Code CLI, Tailscale

Install every tool from its official source yourself. Agents never run
installers or log in on your behalf.

## Windows setup

```powershell
.\scripts\doctor.ps1
Push-Location backend
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e '.[dev]'
Pop-Location
```

Run `.\scripts\doctor.ps1 -McpProbe` to check the bundled MCP fixture.
The probe initializes a local stdio session, validates its tool contract and
closes the subprocess without opening an HTTP listener.

The running app's fixture is a separate opt-in in the host's `config.toml`:

```toml
[mcp]
fixture_enabled = true
timeout_seconds = 5
```

This enables the internal registry fixture for a fixed `ping` or `pong` echo
under an exact AURA task approval. The fixture is absent from the chat catalog.

The Playwright MCP fixture uses the frontend's pinned dev dependency and
installed Microsoft Edge. With frontend dependencies installed, run
`.\.venv\Scripts\python.exe -m pytest tests/test_playwright_mcp.py -q` from
`backend`. The test creates disposable offline browser contexts and checks
the synthetic form, origin-specific approval and denied navigation.

## Phase 1 demo

From the repository root, run this in the first PowerShell window. Use a shell
that permits local scripts, such as PowerShell 7 with its normal local policy.

```powershell
.\scripts\start.ps1
```

It migrates the separate `%LOCALAPPDATA%\AURA\phase1-demo` SQLite database and
starts the backend on `127.0.0.1:8000`. Keep this window open for the single-use
pairing code. Use `-Port` if the default port is occupied and use that same port
in the following commands. No frontend, Ollama, or cloud CLI is required.

If Windows PowerShell blocks local scripts, the following commands start the
same demo without changing the execution policy. Run them from the repository
root in the first window:

```powershell
$env:AURA_DATA_DIR = Join-Path $env:LOCALAPPDATA 'AURA\phase1-demo'
$env:AURA_HOST = '127.0.0.1'
$env:AURA_PORT = '8000'
Set-Location backend
.\.venv\Scripts\python.exe -m alembic upgrade head
# Continue only after the migration succeeds.
.\.venv\Scripts\python.exe -m app.main
```

In a second PowerShell window, pair and create an approval-gated mock task:

```powershell
$base = 'http://127.0.0.1:8000/api/v1'
$aura = New-Object Microsoft.PowerShell.Commands.WebRequestSession
$pair = Invoke-RestMethod -Method Post -Uri "$base/auth/pair" -WebSession $aura `
    -ContentType 'application/json' -Body (@{ code = (Read-Host 'Pairing code') } | ConvertTo-Json)
$csrf = @{ 'X-CSRF-Token' = $pair.csrf_token }

$goal = @{
    message = 'Phase 1 simulated task'
    worker = 'mock'
    require_approval = $true
    idempotency_key = [guid]::NewGuid().ToString()
}
$task = Invoke-RestMethod -Method Post -Uri "$base/tasks" -WebSession $aura -Headers $csrf `
    -ContentType 'application/json' -Body ($goal | ConvertTo-Json)
$taskUrl = "$base/tasks/$($task.task_id)"
(Invoke-RestMethod -Uri $taskUrl -WebSession $aura).state      # WAITING_APPROVAL
$pending = Invoke-RestMethod -Uri "$base/approvals" -WebSession $aura
$approval = $pending | Where-Object task_id -eq $task.task_id
$approval.scope_json                                        # Review the mock scope
```

Approve the displayed scope, then read the SSE history and stored result:

```powershell
Invoke-RestMethod -Method Post -Uri "$base/approvals/$($approval.id)/decision" `
    -WebSession $aura -Headers $csrf -ContentType 'application/json' `
    -Body (@{ decision = 'approve'; scope_hash = $approval.scope_hash } | ConvertTo-Json)
(Invoke-WebRequest -UseBasicParsing -Uri "$taskUrl/events" -WebSession $aura -TimeoutSec 10).Content
Invoke-RestMethod -Uri $taskUrl -WebSession $aura | ConvertTo-Json -Depth 5
```

The stream closes after the final event. Expect `SUCCEEDED` and `mock: true` in
the stored result. To resume, send `-Headers @{ 'Last-Event-ID' = '<event id>' }`
with the SSE request. Use a numeric ID from the stream. To test denial, submit a
new task with a fresh key and choose `deny`. It ends in `DENIED` without progress.

For restart recovery, submit a fresh approval-gated task and leave it waiting:

```powershell
$goal.idempotency_key = [guid]::NewGuid().ToString()
$waiting = Invoke-RestMethod -Method Post -Uri "$base/tasks" -WebSession $aura -Headers $csrf `
    -ContentType 'application/json' -Body ($goal | ConvertTo-Json)
```

Stop the first window's backend with Ctrl+C and repeat your startup command
with the same data directory and port. The existing session stays valid within its
lifetime. If it expired, repeat the pairing commands with the new code.

```powershell
$waitingUrl = "$base/tasks/$($waiting.task_id)"
(Invoke-RestMethod -Uri $waitingUrl -WebSession $aura).state   # INTERRUPTED
(Invoke-WebRequest -UseBasicParsing -Uri "$waitingUrl/events" -WebSession $aura -TimeoutSec 10).Content
```

The final event has reason `startup_recovery`. Resubmitting the same `$goal`
returns the existing `task_id`. A completed task retains its original result.

## Working with AI agents

1. Open the repo in Claude Code or Codex.
2. Ask: "Read AGENTS.md and continue with the next task."
3. The agent picks the next task from TASKS.md, implements it, runs tests,
   updates PROGRESS.md, and asks you before committing.
4. Watch progress in the dev dashboard.

## Security summary

Backend binds to `127.0.0.1` only; remote access via `tailscale serve`.
Default-deny policy, scoped approvals, no arbitrary shell, no credential
handling, no permission-bypass flags. Details in
[ARCHITECTURE.md §10](ARCHITECTURE.md).
