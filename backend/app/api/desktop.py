"""Stop the opt-in desktop helper from a paired session."""

import json
import subprocess
import sys
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, HTTPException, Response

from app.api.auth import API_PREFIX

router = APIRouter(prefix=API_PREFIX)
_REPO_ROOT = Path(__file__).resolve().parents[3]


def stop_helper() -> Literal["stopped", "stopped_unconfirmed", "inactive"]:
    """Invoke the bundled fixed stop client without granting other control operations."""
    try:
        result = subprocess.run(
            [sys.executable, "-E", "-s", "-m", "desktop_helper", "--control", "stop"],
            cwd=_REPO_ROOT,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            check=True,
            timeout=4,
            shell=False,
        )
        reply = json.loads(result.stdout)
    except (OSError, subprocess.SubprocessError, ValueError, RecursionError):
        raise HTTPException(
            status_code=503, detail="Desktop stop could not be confirmed."
        ) from None
    if reply is None or (isinstance(reply, dict) and reply.get("enabled") is False):
        return "inactive"
    if (
        isinstance(reply, dict)
        and reply.get("enabled") is True
        and reply.get("accepted") is True
        and reply.get("stopped") is True
        and reply.get("owner") == "HUMAN"
    ):
        unconfirmed = reply.get("action_unconfirmed", True)
        if type(unconfirmed) is bool:
            return "stopped_unconfirmed" if unconfirmed else "stopped"
    raise HTTPException(status_code=503, detail="Desktop stop could not be confirmed.")


@router.post("/desktop/stop")
def emergency_stop(response: Response) -> dict[str, str]:
    response.headers["Cache-Control"] = "no-store"
    return {"status": stop_helper()}
