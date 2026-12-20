# CLAUDE.md

All shared project rules live in `AGENTS.md`. Follow them exactly.

@AGENTS.md

## Claude Code specifics

- Start each session by reading `PROGRESS.md` and `TASKS.md` (see AGENTS.md §1).
- Never run Claude Code itself (or any agent CLI) with permission-bypass modes.
- Use plan mode for any task that changes architecture or touches security code
  (`backend/app/security/`, process runner, policy engine).
- Keep replies to the owner in Thai; write code and docs in English.
