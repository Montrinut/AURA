"""AURA dev dashboard — zero-dependency progress viewer.

Parses TASKS.md, PROGRESS.md, DECISIONS.md (formats defined in AGENTS.md §6)
and `git log`, then serves a single page on 127.0.0.1.

Usage:
    python tools/devboard/devboard.py [--port 8765] [--root PATH]
    python tools/devboard/devboard.py --check     # validate docs, no server

This is development tooling, not part of the AURA product.
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
DEFAULT_ROOT = HERE.parent.parent
INDEX_HTML = HERE / "index.html"

STATUSES = ("todo", "doing", "blocked", "done")
OWNERS = ("-", "claude", "codex", "human")
BASELINE_LAST_PHASE = 7

PHASE_RE = re.compile(r"^## Phase (\d+) — (.+?)\s*$")
TASK_RE = re.compile(r"^### (P(\d+)-\d{2}) (.+?)\s*$")
TASK_LIKE_RE = re.compile(r"^###\s+P")
FIELD_RE = re.compile(r"^- ([a-z_]+):\s*(.*?)\s*$")
SUBITEM_RE = re.compile(r"^\s{2,}- (.+?)\s*$")
TASK_ID_RE = re.compile(r"^P\d+-\d{2}$")

SESSION_RE = re.compile(r"^### (\d{4}-\d{2}-\d{2}) — ([\w-]+) — (.+?)\s*$")
ADR_RE = re.compile(r"^## (ADR-\d{3}): (.+?)\s*$")


def _strip_comment(value: str) -> str:
    """Remove a trailing `  # comment` (as used in the AGENTS.md examples)."""
    return re.sub(r"\s+#\s.*$", "", value).strip()


def _read(path: Path, warnings: list[str]) -> list[str] | None:
    if not path.is_file():
        warnings.append(f"{path.name}: file not found")
        return None
    # utf-8-sig: Windows PowerShell 5.1 writes a BOM by default.
    return path.read_text(encoding="utf-8-sig").splitlines()


def parse_tasks(path: Path, warnings: list[str]) -> list[dict[str, Any]]:
    lines = _read(path, warnings)
    if lines is None:
        return []
    phases: list[dict[str, Any]] = []
    phase: dict[str, Any] | None = None
    task: dict[str, Any] | None = None
    list_field: str | None = None
    in_fence = False

    for no, line in enumerate(lines, 1):
        if line.startswith("```"):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        if line.startswith("## "):
            task, list_field = None, None
            m = PHASE_RE.match(line)
            if not m:
                warnings.append(f"TASKS.md:{no}: heading is not '## Phase <n> — <title>'")
                phase = None
                continue
            phase = {"id": m.group(1), "title": m.group(2), "tasks": []}
            phases.append(phase)
            continue
        if line.startswith("### "):
            list_field = None
            m = TASK_RE.match(line)
            if not m:
                if TASK_LIKE_RE.match(line):
                    warnings.append(f"TASKS.md:{no}: task heading is not '### P<n>-<nn> <title>'")
                task = None
                continue
            if phase is None:
                warnings.append(f"TASKS.md:{no}: task {m.group(1)} is outside a phase")
                task = None
                continue
            if m.group(2) != phase["id"]:
                warnings.append(f"TASKS.md:{no}: {m.group(1)} is listed under Phase {phase['id']}")
            task = {
                "id": m.group(1), "title": m.group(3), "phase": phase["id"],
                "line": no, "status": None, "owner": "-", "depends_on": [],
                "goal": "", "files": "", "acceptance": [], "verify": "", "notes": "",
            }
            phase["tasks"].append(task)
            continue
        if task is None:
            continue
        sub = SUBITEM_RE.match(line)
        if sub and list_field:
            task[list_field].append(sub.group(1))
            continue
        fm = FIELD_RE.match(line)
        if not fm:
            list_field = None
            continue
        key, raw = fm.group(1), fm.group(2)
        value = _strip_comment(raw)
        list_field = None
        if key == "status":
            if value not in STATUSES:
                warnings.append(f"TASKS.md:{no}: {task['id']} has invalid status '{value}'")
            else:
                task["status"] = value
        elif key == "owner":
            if value not in OWNERS:
                warnings.append(f"TASKS.md:{no}: {task['id']} has invalid owner '{value}'")
            task["owner"] = value
        elif key == "depends_on":
            deps = [] if value in ("", "-") else [d.strip() for d in value.split(",")]
            for d in deps:
                if not TASK_ID_RE.match(d):
                    warnings.append(f"TASKS.md:{no}: {task['id']} has malformed dependency '{d}'")
            task["depends_on"] = [d for d in deps if TASK_ID_RE.match(d)]
        elif key == "acceptance":
            list_field = "acceptance"
        elif key in ("goal", "files", "verify", "notes"):
            task[key] = raw.strip()
        else:
            warnings.append(f"TASKS.md:{no}: {task['id']} has unknown field '{key}'")

    _validate_tasks(phases, warnings)
    return phases


def _validate_tasks(phases: list[dict[str, Any]], warnings: list[str]) -> None:
    by_id: dict[str, dict[str, Any]] = {}
    for ph in phases:
        for t in ph["tasks"]:
            if t["id"] in by_id:
                warnings.append(f"TASKS.md:{t['line']}: duplicate task id {t['id']}")
            by_id[t["id"]] = t
            if t["status"] is None:
                warnings.append(f"TASKS.md:{t['line']}: {t['id']} has no valid status")
                t["status"] = "unknown"
    for t in by_id.values():
        if t["status"] == "doing" and t["owner"] in ("-", ""):
            warnings.append(f"TASKS.md:{t['line']}: {t['id']} is 'doing' but has no owner")
        for d in t["depends_on"]:
            dep = by_id.get(d)
            if dep is None:
                warnings.append(f"TASKS.md:{t['line']}: {t['id']} depends on unknown task {d}")
            elif t["status"] in ("doing", "done") and dep["status"] != "done":
                warnings.append(f"TASKS.md:{t['line']}: {t['id']} is {t['status']} but dependency {d} is {dep['status']}")
        t["ready"] = t["status"] == "todo" and all(
            by_id.get(d, {}).get("status") == "done" for d in t["depends_on"]
        )


def parse_progress(path: Path, warnings: list[str]) -> dict[str, Any]:
    result: dict[str, Any] = {"current_phase": None, "next_task": None, "sessions": [], "summary": []}
    lines = _read(path, warnings)
    if lines is None:
        return result
    section = ""
    session: dict[str, Any] | None = None
    for no, line in enumerate(lines, 1):
        if m := re.match(r"^Current phase:\s*(.+?)\s*$", line):
            result["current_phase"] = m.group(1)
        elif m := re.match(r"^Next task:\s*(.+?)\s*$", line):
            result["next_task"] = m.group(1)
        elif line.startswith("## "):
            section = line[3:].strip().lower()
            session = None
        elif section == "session log" and line.startswith("### "):
            m = SESSION_RE.match(line)
            if not m:
                warnings.append(f"PROGRESS.md:{no}: session heading is not '### YYYY-MM-DD — agent — TASK'")
                session = None
                continue
            session = {"date": m.group(1), "agent": m.group(2), "tasks": m.group(3), "items": []}
            result["sessions"].append(session)
        elif section == "session log" and session is not None and line.startswith("- "):
            session["items"].append(line[2:].strip())
        elif section == "status summary" and line.startswith("- "):
            result["summary"].append(line[2:].strip())
    if result["current_phase"] is None:
        warnings.append("PROGRESS.md: missing 'Current phase:' line")
    if result["next_task"] is None:
        warnings.append("PROGRESS.md: missing 'Next task:' line")
    return result


def parse_decisions(path: Path, warnings: list[str]) -> list[dict[str, Any]]:
    lines = _read(path, warnings)
    if lines is None:
        return []
    adrs: list[dict[str, Any]] = []
    adr: dict[str, Any] | None = None
    for no, line in enumerate(lines, 1):
        if line.startswith("## "):
            m = ADR_RE.match(line)
            if not m:
                warnings.append(f"DECISIONS.md:{no}: heading is not '## ADR-nnn: Title'")
                adr = None
                continue
            adr = {"id": m.group(1), "title": m.group(2), "status": "", "date": "", "decision": ""}
            adrs.append(adr)
        elif adr is not None and (m := re.match(r"^- (Status|Date|Decision):\s*(.*)$", line)):
            adr[m.group(1).lower()] = m.group(2).strip()
    for a in adrs:
        if not a["status"]:
            warnings.append(f"DECISIONS.md: {a['id']} has no Status")
    return adrs


def git_log(root: Path, limit: int = 10) -> dict[str, Any]:
    if not (root / ".git").exists():
        return {"available": False, "reason": "not a git repository yet", "commits": []}
    git = shutil.which("git")
    if git is None:
        # Git for Windows is often installed without being on PowerShell's PATH.
        fallback = Path(r"C:\Program Files\Git\cmd\git.exe")
        git = str(fallback) if fallback.is_file() else None
    if git is None:
        return {"available": False, "reason": "git not found on PATH", "commits": []}
    try:
        out = subprocess.run(
            [git, "-C", str(root), "log", f"-n{limit}", "--date=iso-strict",
             "--pretty=format:%h%x1f%an%x1f%ad%x1f%s"],
            capture_output=True, text=True, encoding="utf-8", timeout=5, check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {"available": False, "reason": f"git failed: {exc}", "commits": []}
    if out.returncode != 0:
        return {"available": True, "reason": "no commits yet", "commits": []}
    commits = []
    for row in out.stdout.splitlines():
        parts = row.split("\x1f")
        if len(parts) == 4:
            commits.append(dict(zip(("hash", "author", "date", "subject"), parts)))
    return {"available": True, "reason": "", "commits": commits}


def build_status(root: Path) -> dict[str, Any]:
    warnings: list[str] = []
    phases = parse_tasks(root / "TASKS.md", warnings)
    progress = parse_progress(root / "PROGRESS.md", warnings)
    decisions = parse_decisions(root / "DECISIONS.md", warnings)

    totals = dict.fromkeys((*STATUSES, "unknown"), 0)
    scopes = {name: totals.copy() for name in ("baseline", "upgrade")}
    for ph in phases:
        counts = dict.fromkeys(totals, 0)
        scope = "baseline" if int(ph["id"]) <= BASELINE_LAST_PHASE else "upgrade"
        for t in ph["tasks"]:
            counts[t["status"]] += 1
            totals[t["status"]] += 1
            scopes[scope][t["status"]] += 1
        ph["counts"] = counts
        ph["total"] = len(ph["tasks"])

    files = {}
    for name in ("TASKS.md", "PROGRESS.md", "DECISIONS.md", "ARCHITECTURE.md", "AGENTS.md"):
        p = root / name
        if p.is_file():
            files[name] = datetime.fromtimestamp(p.stat().st_mtime, UTC).isoformat()

    return {
        "generated_at": datetime.now(UTC).isoformat(),
        "root": root.name,
        "phases": phases,
        "totals": totals,
        "scopes": {
            name: {"counts": counts, "total": sum(counts.values())}
            for name, counts in scopes.items()
        },
        "task_count": sum(totals.values()),
        "progress": progress,
        "decisions": decisions,
        "git": git_log(root),
        "files": files,
        "warnings": warnings,
    }


class Handler(BaseHTTPRequestHandler):
    root: Path = DEFAULT_ROOT
    allowed_hosts: set[str] = set()

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002 - quiet server
        pass

    def _send(self, code: int, body: bytes, ctype: str) -> None:
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy",
                         "default-src 'self'; style-src 'self' 'unsafe-inline'; script-src 'self' 'unsafe-inline'")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:  # noqa: N802 - stdlib naming
        # Reject foreign Host headers (DNS-rebinding protection).
        if self.headers.get("Host", "") not in self.allowed_hosts:
            self._send(403, b"forbidden host", "text/plain; charset=utf-8")
            return
        path = self.path.split("?", 1)[0]
        if path in ("/", "/index.html"):
            self._send(200, INDEX_HTML.read_bytes(), "text/html; charset=utf-8")
        elif path == "/api/status":
            try:
                body = json.dumps(build_status(self.root), ensure_ascii=False).encode("utf-8")
                self._send(200, body, "application/json; charset=utf-8")
            except Exception as exc:  # show parse crashes instead of hanging the UI
                body = json.dumps({"error": f"{type(exc).__name__}: {exc}"}).encode("utf-8")
                self._send(500, body, "application/json; charset=utf-8")
        else:
            self._send(404, b"not found", "text/plain; charset=utf-8")


def main() -> int:
    ap = argparse.ArgumentParser(description="AURA dev dashboard")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--root", type=Path, default=DEFAULT_ROOT, help="repository root")
    ap.add_argument("--check", action="store_true", help="validate docs and exit")
    args = ap.parse_args()
    root = args.root.resolve()

    if args.check:
        status = build_status(root)
        t = status["totals"]
        print(f"phases={len(status['phases'])} tasks={status['task_count']} "
              f"done={t['done']} doing={t['doing']} blocked={t['blocked']} todo={t['todo']} "
              f"sessions={len(status['progress']['sessions'])} adrs={len(status['decisions'])}")
        for name, scope in status["scopes"].items():
            print(f"{name}={scope['counts']['done']}/{scope['total']} done")
        for w in status["warnings"]:
            print(f"WARNING: {w}")
        print("OK" if not status["warnings"] else f"{len(status['warnings'])} warning(s)")
        return 1 if status["warnings"] else 0

    Handler.root = root
    Handler.allowed_hosts = {f"127.0.0.1:{args.port}", f"localhost:{args.port}"}
    server = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
    print(f"AURA devboard: http://127.0.0.1:{args.port}  (root: {root})  Ctrl+C to stop")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
