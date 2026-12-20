# AURA — Personal AI Command Center

> Adaptive Unified Resource Agent. Windows-first, local-first, single-user.

AURA runs on your own Windows PC. You chat with it from your phone over a
private Tailscale network; a local LLM (Ollama) understands requests and
proposes plans, the backend enforces security policy, and approved work is
delegated to local tools or to the official Codex / Claude Code CLIs.

**Status: planning complete, application not implemented yet.**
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
# or
powershell -ExecutionPolicy Bypass -File scripts/devboard.ps1
```

## Target environment

- Windows 11, Ryzen 7 5800HS, RTX 3050 Ti Laptop (4 GB VRAM), 16 GB RAM
- Python 3.12, Node.js LTS, Git
- Ollama (Qwen3 4B), optional: Codex CLI, Claude Code CLI, Tailscale

Install every tool from its official source yourself. Agents never run
installers or log in on your behalf.

## Planned setup (not implemented yet)

These steps will work after Phase 0–1 tasks are done:

```powershell
powershell -ExecutionPolicy Bypass -File scripts/doctor.ps1   # check tools (P0-04)
cd backend; py -3.12 -m venv .venv; .venv\Scripts\pip install -e ".[dev]"   # (P0-02)
cd frontend; npm install                                       # (P0-03)
powershell -ExecutionPolicy Bypass -File scripts/start.ps1    # (P1-11)
```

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
