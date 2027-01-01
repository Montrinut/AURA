"""Validate a CLI's proposed file replacements and stage them in approved copies."""

import json
from collections.abc import Callable
from difflib import unified_diff
from hashlib import sha256
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.execution.checkpoints import CheckpointError
from app.execution.workspace import (
    WorkspaceExport,
    WorkspaceExportError,
    read_approved_text,
    write_approved_copies,
)
from app.security.policy import MAX_REVIEW_FILES
from app.workers.base import ResultStatus, WorkerRequest, WorkerResult
from app.workers.process_runner import MAX_STDIN_BYTES

_FILE_BYTES = 16 * 1024
_MAX_DIFF_BYTES = 64 * 1024
RecordProposal = Callable[[UUID, UUID, dict[str, str], dict[str, str]], UUID]


class _Replacement(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)

    path: str = Field(min_length=1, max_length=512)
    text: str = Field(max_length=_FILE_BYTES)


class _Proposal(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)

    changes: list[_Replacement] = Field(max_length=MAX_REVIEW_FILES)


def stage_cli_edit(
    result: WorkerResult, export: WorkspaceExport, *, cancelled: bool,
    request: WorkerRequest, record: RecordProposal | None,
) -> WorkerResult:
    if not export.propose_edit or result.status != ResultStatus.SUCCEEDED:
        return result
    if cancelled:
        return WorkerResult(ResultStatus.CANCELLED, "The edit proposal was cancelled.", False)
    answer = (result.details or {}).get("answer")
    if not isinstance(answer, str) or len(answer) > _FILE_BYTES:
        return _invalid()
    checkpoint_id = None
    try:
        proposal = _Proposal.model_validate_json(answer)
        baseline = {
            file["path"]: file["text"]
            for file in json.loads(read_approved_text(export, MAX_STDIN_BYTES))["files"]
        }
        changes = {edit.path: edit.text for edit in proposal.changes}
        if len(changes) != len(proposal.changes) or not changes.keys() <= baseline.keys():
            return _invalid()
        if any("\x00" in text for text in changes.values()):
            return _invalid()
        changes = {name: text for name, text in changes.items() if text != baseline[name]}
        replacements = {name: text.encode() for name, text in changes.items()}
        if sum(map(len, replacements.values())) > MAX_STDIN_BYTES:
            return _invalid()
        diff = "".join(
            line if line.endswith("\n") else line + "\n\\ No newline at end of file\n"
            for name, text in changes.items()
            for line in unified_diff(
                baseline[name].splitlines(keepends=True), text.splitlines(keepends=True),
                fromfile=f"a/{name}", tofile=f"b/{name}",
            )
        )
        if len(diff.encode()) > _MAX_DIFF_BYTES:
            return _invalid()
        if replacements:
            write_approved_copies(export, replacements, max_file_bytes=_FILE_BYTES)
            if record is not None and request.lease_id is not None:
                checkpoint_id = record(request.task_id, request.lease_id, baseline, changes)
    except (ValidationError, UnicodeError, WorkspaceExportError, CheckpointError):
        return _invalid()
    digests = {entry.relative_path: entry.sha256 for entry in export.approved_files}
    return WorkerResult(
        ResultStatus.SUCCEEDED,
        "Edit proposal staged in an isolated copy." if changes else "No edit was proposed.",
        False,
        details={
            "mode": "propose_edit",
            **({"checkpoint_id": str(checkpoint_id)} if checkpoint_id else {}),
            "diff": diff,
            "changes": [
                {"path": name, "base_sha256": digests[name], "sha256": sha256(data).hexdigest()}
                for name, data in replacements.items()
            ],
        },
    )


def _invalid() -> WorkerResult:
    return WorkerResult(
        ResultStatus.FAILED, "The edit proposal could not be staged safely.",
        False, "invalid_edit_proposal",
    )
