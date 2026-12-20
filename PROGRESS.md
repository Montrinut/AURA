# PROGRESS

Current phase: 0
Next task: P0-06

## Status summary

- Planning and shared documentation are in place (P0-00).
- Git repository initialised on `main` (P0-01). The public GitHub remote `Montrinut/AURA` tracks `main` through P0-04 commit `8bbd130`.
- The backend skeleton serves a liveness endpoint with a loopback-only startup command (P0-02). Mock execution is planned for P1-07.
- The frontend skeleton builds a single placeholder page and configures the local development proxy (P0-03).
- The read-only Windows doctor reports availability and local version information for eight tools (P0-04).
- The local Ollama hardware spike measured both Qwen3 variants on the owner's machine (P0-05).
- Real Codex CLI, Claude Code CLI, and Tailscale integrations are untested on the owner's machine.

## Known limitations / open questions

- Subscription terms for Codex / Claude Code automation not yet verified by the owner (plan §15).
- Qwen3 Thai response quality, structured output, and performance on battery remain untested.
- Windows built-in OCR Thai support not yet verified (P7-03).
- Git for Windows is not on PowerShell's PATH (works from Git Bash). Agents should call git via Git Bash or the full path; devboard falls back to `C:\Program Files\Git\cmd\git.exe`.

## Session log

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
