"""Default-deny rules for proposals, without filesystem or database access."""

import re
from dataclasses import dataclass
from enum import StrEnum
from uuid import UUID


class PolicyDecision(StrEnum):
    ALLOW = "allow"
    REQUIRE_APPROVAL = "require_approval"
    DENY = "deny"


@dataclass(frozen=True)
class TerminalScope:
    argv: tuple[str, ...]
    cwd: str
    root: str
    stdin_sha256: str
    timeout_seconds: int


@dataclass(frozen=True)
class ChatReviewScope:
    root: str
    prompt: str


@dataclass(frozen=True)
class ExplorerScope:
    window: int | None


@dataclass(frozen=True)
class WorkflowScope:
    root: str


@dataclass(frozen=True)
class BrowserFixtureScope:
    url: str


@dataclass(frozen=True)
class CheckpointScope:
    id: UUID
    origin_task_id: UUID


@dataclass(frozen=True)
class ActionScope:
    task_id: UUID
    tool: str
    action: str
    worker: str
    project_id: UUID | None = None
    files: tuple[str, ...] = ()
    data: tuple[str, ...] = ()  # SHA-256 digests of exact inputs, never their contents.
    sensitive: bool = False
    terminal: TerminalScope | None = None
    chat_review: ChatReviewScope | None = None
    explorer: ExplorerScope | None = None
    workflow: WorkflowScope | None = None
    browser_fixture: BrowserFixtureScope | None = None
    checkpoint: CheckpointScope | None = None

    def payload(self) -> dict[str, object]:
        payload: dict[str, object] = {
            "task_id": str(self.task_id),
            "tool": self.tool,
            "action": self.action,
            "worker": self.worker,
            "project_id": str(self.project_id) if self.project_id is not None else None,
            "files": list(self.files),
            "data": list(self.data),
            "sensitive": self.sensitive,
        }
        if self.terminal is not None:
            payload["terminal"] = {
                "argv": list(self.terminal.argv),
                "cwd": self.terminal.cwd,
                "root": self.terminal.root,
                "stdin_sha256": self.terminal.stdin_sha256,
                "timeout_seconds": self.terminal.timeout_seconds,
            }
        if self.chat_review is not None:
            payload["chat_review"] = {
                "root": self.chat_review.root,
                "prompt": self.chat_review.prompt,
            }
        if self.explorer is not None:
            payload["explorer"] = {"location": "Downloads", "window": self.explorer.window}
        if self.workflow is not None:
            payload["workflow"] = {
                "id": WORKFLOW_PROFILE,
                "root": self.workflow.root,
                "steps": [
                    {"operation": WORKFLOW_STEPS[0], "target": "."},
                    {"operation": WORKFLOW_STEPS[1], "target": "Offline AURA pairing page"},
                    {"operation": WORKFLOW_STEPS[2], "target": "Downloads"},
                ],
            }
        if self.browser_fixture is not None:
            payload["browser_fixture"] = {"url": self.browser_fixture.url}
        if self.checkpoint is not None:
            payload["checkpoint"] = {
                "id": str(self.checkpoint.id),
                "origin_task_id": str(self.checkpoint.origin_task_id),
            }
        return payload


_DISABLED_ACTIONS = frozenset(
    {"delete", "install", "email", "transaction", "shell", "admin", "credentials"}
)
_READS = frozenset({("list_project_files", "list"), ("read_project_file", "read")})
WRITE_ACTIONS = frozenset(
    {
        ("source_editor", "edit"),
        ("git", "apply_diff"),
        ("git", "rollback_diff"),
        ("git", "merge"),
    }
)
CLOUD_ACTION = ("cloud_worker", "share")
CLOUD_EDIT_ACTION = ("cloud_worker", "propose_edit")
CLOUD_WORKERS = frozenset({"codex", "claude"})
MAX_REVIEW_FILES = 8
MOCK_ACTION = ("mock_worker", "run")
MCP_FIXTURE_ACTION = ("mcp_fixture_v1", "echo")
MCP_FIXTURE_WORKER = "mcp_fixture"
BROWSER_FIXTURE_WORKER = "playwright_mcp_fixture"
BROWSER_FIXTURE_ACTION = (BROWSER_FIXTURE_WORKER, "verify_form")
BROWSER_FIXTURE_URL = "https://browser.aura.invalid/form"
BROWSER_PARTNER_URL = "https://partner.aura.invalid/form"
BROWSER_FIXTURE_URLS = frozenset({BROWSER_FIXTURE_URL, BROWSER_PARTNER_URL})
TERMINAL_ACTION = ("project_terminal", "python_syntax")
TERMINAL_WORKER = "project_terminal"
CHECKPOINT_WORKER = "checkpoint"
CHECKPOINT_ACTIONS = frozenset({("source_editor", "verify_diff"), ("git", "apply_diff"), ("git", "rollback_diff")})
EXPLORER_WORKER = "explorer"
EXPLORER_ACTIONS = frozenset({"open_downloads", "minimize_downloads"})
WORKFLOW_WORKER = "verified_workflow"
WORKFLOW_PROFILE = "downloads-workflow-v1"
WORKFLOW_STEPS = ("list_project_files", "verify_browser_shell", "open_downloads")
_SHA256 = re.compile(r"[0-9a-f]{64}")


def evaluate(scope: ActionScope) -> PolicyDecision:
    """Classify an exact tool/action pair and the shape of its declared scope."""
    if scope.sensitive or scope.action in _DISABLED_ACTIONS:
        return PolicyDecision.DENY
    if (
        len(scope.files) > 100
        or len(scope.data) > 100
        or any(not path or len(path) > 1024 for path in scope.files)
        or any(not _SHA256.fullmatch(digest) for digest in scope.data)
    ):
        return PolicyDecision.DENY
    if scope.files and scope.project_id is None:
        return PolicyDecision.DENY

    pair = (scope.tool, scope.action)
    if scope.checkpoint is not None or scope.worker == CHECKPOINT_WORKER:
        if (
            scope.checkpoint is not None and scope.worker == CHECKPOINT_WORKER
            and pair in CHECKPOINT_ACTIONS and scope.files and len(scope.data) == 1
            and not any((scope.terminal, scope.chat_review, scope.explorer, scope.workflow, scope.browser_fixture))
        ):
            return PolicyDecision.REQUIRE_APPROVAL
        return PolicyDecision.DENY
    if scope.browser_fixture is not None or pair == BROWSER_FIXTURE_ACTION:
        if (
            pair == BROWSER_FIXTURE_ACTION and scope.worker == BROWSER_FIXTURE_WORKER
            and scope.browser_fixture is not None
            and scope.browser_fixture.url in BROWSER_FIXTURE_URLS
            and scope.project_id is None and not scope.files and not scope.data
            and scope.terminal is None and scope.chat_review is None
            and scope.explorer is None and scope.workflow is None
        ):
            return PolicyDecision.REQUIRE_APPROVAL
        return PolicyDecision.DENY
    if pair == MCP_FIXTURE_ACTION:
        if (
            scope.worker == MCP_FIXTURE_WORKER
            and scope.project_id is None and not scope.files and len(scope.data) == 1
            and scope.terminal is None and scope.chat_review is None
            and scope.explorer is None and scope.workflow is None
        ):
            return PolicyDecision.REQUIRE_APPROVAL
        return PolicyDecision.DENY
    if scope.workflow is not None:
        if (
            scope.worker == WORKFLOW_WORKER
            and pair == (EXPLORER_WORKER, "open_downloads")
            and scope.project_id is not None
            and scope.explorer == ExplorerScope(None)
            and scope.terminal is None and scope.chat_review is None
            and not scope.files and not scope.data
            and 0 < len(scope.workflow.root) <= 1024
        ):
            return PolicyDecision.REQUIRE_APPROVAL
        return PolicyDecision.DENY
    if scope.explorer is not None:
        window = scope.explorer.window
        if (
            scope.tool == scope.worker == EXPLORER_WORKER
            and scope.action in EXPLORER_ACTIONS
            and scope.project_id is None and not scope.files and not scope.data
            and scope.terminal is None and scope.chat_review is None
            and (
                (scope.action == "open_downloads" and window is None)
                or (scope.action == "minimize_downloads" and type(window) is int and 0 < window <= 0xFFFFFFFF)
            )
        ):
            return PolicyDecision.REQUIRE_APPROVAL
        return PolicyDecision.DENY
    if scope.chat_review is not None:
        if (
            pair in {CLOUD_ACTION, CLOUD_EDIT_ACTION}
            and scope.terminal is None
            and scope.worker in CLOUD_WORKERS
            and scope.project_id is not None
            and 1 <= len(scope.files) <= MAX_REVIEW_FILES
            and len(scope.data) == len(scope.files) + 1
            and 0 < len(scope.chat_review.root) <= 1024
            and 0 < len(scope.chat_review.prompt.encode("utf-8")) <= 8000
            and "\x00" not in scope.chat_review.prompt
        ):
            return PolicyDecision.REQUIRE_APPROVAL
        return PolicyDecision.DENY
    if scope.terminal is not None:
        if (
            pair == TERMINAL_ACTION
            and scope.worker == TERMINAL_WORKER
            and scope.project_id is not None
            and 0 < len(scope.files) == len(scope.data)
            and all(part and len(part) <= 1024 for part in (
                *scope.terminal.argv, scope.terminal.cwd, scope.terminal.root
            ))
            and len(scope.terminal.argv) == 6
            and scope.terminal.argv[1:] == ("-I", "-S", "-X", "utf8", "-")
            and _SHA256.fullmatch(scope.terminal.stdin_sha256)
            and 0 < scope.terminal.timeout_seconds <= 10
        ):
            return PolicyDecision.REQUIRE_APPROVAL
        return PolicyDecision.DENY
    if (
        pair == MOCK_ACTION
        and scope.worker == "mock"
        and not scope.files
        and len(scope.data) == 1
    ):
        return PolicyDecision.REQUIRE_APPROVAL
    if (
        pair in {("get_system_status", "read"), ("read_downloads_controls", "read")}
        and scope.worker == "local"
    ):
        if scope.project_id is None and not scope.files and not scope.data:
            return PolicyDecision.ALLOW
    if pair in _READS and scope.worker == "local" and scope.files and not scope.data:
        return PolicyDecision.ALLOW
    if pair == CLOUD_ACTION and scope.worker in CLOUD_WORKERS and scope.data:
        return PolicyDecision.REQUIRE_APPROVAL
    if pair in WRITE_ACTIONS and scope.worker == "local" and scope.files and scope.data:
        return PolicyDecision.REQUIRE_APPROVAL
    return PolicyDecision.DENY
