"""Pairing and session endpoints plus the default API authentication gate."""

import json
import secrets
from collections.abc import Awaitable, Callable
from typing import cast

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse
from sqlalchemy.exc import SQLAlchemyError

from app.security.auth import SESSION_TTL, AuthService, csrf_for_session

API_PREFIX = "/api/v1"
COOKIE_NAME = "aura_session"
CSRF_HEADER = "X-CSRF-Token"
router = APIRouter(prefix=API_PREFIX)


def _auth(request: Request) -> AuthService:
    return cast(AuthService, request.app.state.auth)


def _allowed_origin(request: Request) -> bool:
    origin = request.headers.get("origin")
    return origin is None or origin == f"{request.url.scheme}://{request.url.netloc}"


async def enforce_api_auth(
    request: Request, call_next: Callable[[Request], Awaitable[Response]]
) -> Response:
    path: str = request.scope["path"]
    root_path = request.scope.get("root_path", "").rstrip("/")
    if root_path and path.startswith(root_path + "/"):
        path = path[len(root_path) :]
    if path != API_PREFIX and not path.startswith(API_PREFIX + "/"):
        return await call_next(request)
    if request.method == "POST" and path == f"{API_PREFIX}/auth/pair":
        return await call_next(request)

    token = request.cookies.get(COOKIE_NAME)
    try:
        authenticated = token is not None and await run_in_threadpool(
            _auth(request).is_active, token
        )
    except SQLAlchemyError:
        return JSONResponse({"detail": "Session storage unavailable."}, status_code=503)
    if not authenticated or token is None:
        return JSONResponse({"detail": "Authentication required."}, status_code=401)

    if request.method not in {"GET", "HEAD", "OPTIONS"}:
        supplied = request.headers.get(CSRF_HEADER, "")
        if not _allowed_origin(request) or not secrets.compare_digest(
            supplied.encode("utf-8"), csrf_for_session(token).encode("ascii")
        ):
            return JSONResponse({"detail": "CSRF validation failed."}, status_code=403)

    request.state.session_token = token
    return await call_next(request)


async def _pairing_code(request: Request) -> str:
    if (
        request.headers.get("content-type", "").partition(";")[0].strip().lower()
        != "application/json"
    ):
        raise HTTPException(status_code=415, detail="Expected JSON.")
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > 1024:
            raise HTTPException(status_code=413, detail="Pairing request is too large.")
        body.extend(chunk)
    try:
        payload = json.loads(body)
    except (ValueError, RecursionError):
        raise HTTPException(
            status_code=400, detail="Invalid pairing request."
        ) from None
    if not isinstance(payload, dict) or not isinstance(payload.get("code"), str):
        raise HTTPException(status_code=400, detail="Invalid pairing request.")
    return cast(str, payload["code"])


@router.post("/auth/pair")
async def pair(request: Request, response: Response) -> dict[str, str]:
    if not _allowed_origin(request):
        raise HTTPException(status_code=403, detail="Invalid request origin.")
    code = await _pairing_code(request)
    try:
        token = await run_in_threadpool(_auth(request).pair, code)
    except SQLAlchemyError:
        raise HTTPException(
            status_code=503, detail="Session storage unavailable."
        ) from None
    if token is None:
        raise HTTPException(status_code=401, detail="Invalid or expired pairing code.")

    response.set_cookie(
        COOKIE_NAME,
        value=token,
        max_age=int(SESSION_TTL.total_seconds()),
        path=API_PREFIX,
        secure=request.url.scheme == "https",
        httponly=True,
        samesite="strict",
    )
    response.headers["Cache-Control"] = "no-store"
    return {"csrf_token": csrf_for_session(token)}


@router.get("/auth/session")
def read_session(request: Request, response: Response) -> dict[str, str]:
    response.headers["Cache-Control"] = "no-store"
    return {"csrf_token": csrf_for_session(request.state.session_token)}


@router.post("/auth/logout", status_code=204)
def logout(request: Request) -> Response:
    try:
        _auth(request).revoke(request.state.session_token)
    except SQLAlchemyError:
        raise HTTPException(
            status_code=503, detail="Session storage unavailable."
        ) from None
    response = Response(status_code=204, headers={"Cache-Control": "no-store"})
    response.delete_cookie(
        COOKIE_NAME,
        path=API_PREFIX,
        secure=request.url.scheme == "https",
        httponly=True,
        samesite="strict",
    )
    return response
