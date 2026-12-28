"""Call the authenticated Desktop Helper for a fixed Downloads read."""

import json
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

_REPO_ROOT = Path(__file__).resolve().parents[3]
type DownloadsStatus = Literal["ok", "not_enabled", "not_found", "unavailable"]


@dataclass(frozen=True)
class DownloadControl:
    role: str
    name: str


@dataclass(frozen=True)
class DownloadsControls:
    status: DownloadsStatus
    controls: tuple[DownloadControl, ...] = ()
    truncated: bool = False


def read_downloads_controls() -> DownloadsControls:
    if sys.platform != "win32":
        return DownloadsControls("unavailable")
    try:
        result = subprocess.run(
            [
                sys.executable,
                "-E",
                "-s",
                "-m",
                "desktop_helper",
                "--inspect",
                "downloads",
            ],
            cwd=_REPO_ROOT,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            check=False,
            timeout=7,
            shell=False,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        if not 1 <= len(result.stdout) <= 8192:
            return DownloadsControls("unavailable")
        reply = json.loads(result.stdout)
    except (OSError, subprocess.SubprocessError, ValueError, RecursionError):
        return DownloadsControls("unavailable")
    if (
        not isinstance(reply, dict)
        or type(reply.get("version")) is not int
        or reply["version"] != 1
    ):
        return DownloadsControls("unavailable")
    if reply.get("error") == "downloads_not_found":
        return DownloadsControls("not_found")
    if reply.get("error") == "uia_disabled":
        return DownloadsControls("not_enabled")
    elements = reply.get("elements")
    if (
        result.returncode != 0
        or reply.get("view") != "downloads"
        or not isinstance(elements, list)
        or len(elements) > 48
        or type(reply.get("truncated")) is not bool
    ):
        return DownloadsControls("unavailable")
    controls = []
    for item in elements:
        if (
            not isinstance(item, dict)
            or item.get("role") not in ("button", "menu", "menu_bar", "menu_item")
            or not isinstance(item.get("name"), str)
            or not 1 <= len(item["name"]) <= 120
            or not item["name"].isprintable()
        ):
            return DownloadsControls("unavailable")
        controls.append(DownloadControl(role=item["role"], name=item["name"]))
    return DownloadsControls("ok", tuple(controls), reply["truncated"])
