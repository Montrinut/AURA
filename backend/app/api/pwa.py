"""Serve the public production app shell through explicit routes."""

import re
from pathlib import Path

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse

FRONTEND_DIST = Path(__file__).resolve().parents[3] / "frontend" / "dist"
_BUNDLE = re.compile(r"[A-Za-z0-9_-]+-[A-Za-z0-9_-]{8,}\.(?:js|css|woff2)")
router = APIRouter()


def _shell_file(
    name: str, media_type: str, cache_control: str = "no-cache"
) -> FileResponse:
    dist = FRONTEND_DIST.resolve()
    candidate = dist / name
    try:
        path = candidate.resolve()
    except (OSError, RuntimeError):
        raise HTTPException(
            status_code=404, detail="The app shell file is unavailable."
        ) from None
    if path != candidate or not path.is_relative_to(dist) or not path.is_file():
        raise HTTPException(
            status_code=404, detail="The app shell file is unavailable."
        )
    return FileResponse(
        path,
        media_type=media_type,
        headers={"Cache-Control": cache_control, "X-Content-Type-Options": "nosniff"},
    )


@router.api_route("/", methods=["GET", "HEAD"], include_in_schema=False)
def shell() -> FileResponse:
    return _shell_file("index.html", "text/html")


@router.api_route(
    "/manifest.webmanifest", methods=["GET", "HEAD"], include_in_schema=False
)
def manifest() -> FileResponse:
    return _shell_file("manifest.webmanifest", "application/manifest+json")


@router.api_route("/sw.js", methods=["GET", "HEAD"], include_in_schema=False)
def service_worker() -> FileResponse:
    return _shell_file("sw.js", "text/javascript")


@router.api_route("/icons/{name}", methods=["GET", "HEAD"], include_in_schema=False)
def icon(name: str) -> FileResponse:
    if name not in {"aura-192.png", "aura-512.png"}:
        raise HTTPException(status_code=404)
    return _shell_file(f"icons/{name}", "image/png")


@router.api_route("/assets/{name}", methods=["GET", "HEAD"], include_in_schema=False)
def bundle(name: str) -> FileResponse:
    if not _BUNDLE.fullmatch(name):
        raise HTTPException(status_code=404)
    media_type = {
        ".css": "text/css",
        ".woff2": "font/woff2",
    }.get(Path(name).suffix, "text/javascript")
    return _shell_file(
        f"assets/{name}", media_type, "public, max-age=31536000, immutable"
    )
