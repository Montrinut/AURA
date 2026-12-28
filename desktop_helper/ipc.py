"""Authenticated local status transport for the Windows desktop helper."""

import json
import sys
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from math import isfinite
from time import monotonic, sleep
from typing import cast
from uuid import UUID

from desktop_helper import control, explorer, uia

if sys.platform == "win32":
    import ntsecuritycon  # type: ignore[import-untyped]
    import pywintypes  # type: ignore[import-untyped]
    import win32api  # type: ignore[import-untyped]
    import win32con  # type: ignore[import-untyped]
    import win32file  # type: ignore[import-untyped]
    import win32pipe  # type: ignore[import-untyped]
    import win32security  # type: ignore[import-untyped]
    import win32ts  # type: ignore[import-untyped]
    import winerror  # type: ignore[import-untyped]

_REQUEST = b'{"version":1,"op":"status"}'
_RESPONSE = b'{"version":1,"status":"active"}'
_UIA_REQUESTS = {
    view: f'{{"version":1,"op":"uia_{view}"}}'.encode("ascii") for view in uia.VIEWS
}
_REQUEST_VIEWS = {frame: view for view, frame in _UIA_REQUESTS.items()}
_CONTROL_REQUESTS: dict[control.Command, bytes] = {
    op: f'{{"version":1,"op":"control_{op}"}}'.encode("ascii")
    for op in control.COMMANDS
}
_REQUEST_CONTROLS = {frame: command for command, frame in _CONTROL_REQUESTS.items()}
_EXPLORER_PREFIX = b'{"version":1,"op":"explorer",'
type ExplorerRequest = Callable[[explorer.Verb, UUID, explorer.Operation], dict[str, object]]
_FIRST_PIPE_INSTANCE = 0x00080000
_MAX_FRAME = 256
_CLIENT_SECONDS = 0.75
_UIA_QUERY_SECONDS = uia.CHILD_TIMEOUT + 2 * _CLIENT_SECONDS + 1
_UIA_PAUSE = 0.25
_IDLE_POLL = 0.05
_CONNECTED_POLL = 0.01


class DesktopIpcError(RuntimeError):
    """The status transport could not complete safely."""


class _PeerClosed(DesktopIpcError):
    pass


class _InvalidFrame(DesktopIpcError):
    pass


def _require_windows() -> None:
    if sys.platform != "win32":
        raise DesktopIpcError("Desktop helper status is available on Windows.")


def in_interactive_session() -> bool:
    _require_windows()
    try:
        return bool(win32ts.ProcessIdToSessionId(win32api.GetCurrentProcessId()))
    except pywintypes.error:
        raise DesktopIpcError("The Windows session could not be verified.") from None


def _logon_sid(process: object) -> str:
    token = win32security.OpenProcessToken(process, win32con.TOKEN_QUERY)
    try:
        groups = win32security.GetTokenInformation(token, win32security.TokenGroups)
        mask = win32con.SE_GROUP_LOGON_ID
        identities = [
            win32security.ConvertSidToStringSid(sid)
            for sid, attributes in groups
            if attributes & mask == mask
        ]
    finally:
        token.Close()
    if len(identities) != 1:
        raise DesktopIpcError("The Windows logon identity could not be verified.")
    return str(identities[0])


def _endpoint() -> tuple[str, str]:
    _require_windows()
    try:
        sid = _logon_sid(win32api.GetCurrentProcess())
    except pywintypes.error:
        raise DesktopIpcError(
            "The Windows logon identity could not be verified."
        ) from None
    return rf"\\.\pipe\AURA.DesktopHelper.v1.{sid}", sid


def _user_sid() -> object:
    token = win32security.OpenProcessToken(
        win32api.GetCurrentProcess(), win32con.TOKEN_QUERY
    )
    try:
        return win32security.GetTokenInformation(token, win32security.TokenUser)[0]
    finally:
        token.Close()


def _client_access() -> int:
    return int(
        ntsecuritycon.FILE_READ_DATA
        | ntsecuritycon.FILE_WRITE_DATA
        | ntsecuritycon.FILE_READ_ATTRIBUTES
        | ntsecuritycon.FILE_WRITE_ATTRIBUTES
        | win32con.READ_CONTROL
        | win32con.SYNCHRONIZE
    )


def _security(sid: str) -> object:
    acl = win32security.ACL()
    acl.AddAccessAllowedAce(
        win32security.ACL_REVISION,
        _client_access(),
        win32security.ConvertStringSidToSid(sid),
    )
    attributes = pywintypes.SECURITY_ATTRIBUTES()
    attributes.bInheritHandle = False
    attributes.SECURITY_DESCRIPTOR.SetSecurityDescriptorDacl(True, acl, False)
    attributes.SECURITY_DESCRIPTOR.SetSecurityDescriptorOwner(_user_sid(), False)
    return attributes


@contextmanager
def _listener(name: str, sid: str) -> Iterator[object]:
    handle = win32pipe.CreateNamedPipe(
        name,
        win32pipe.PIPE_ACCESS_DUPLEX | _FIRST_PIPE_INSTANCE,
        win32pipe.PIPE_TYPE_MESSAGE
        | win32pipe.PIPE_READMODE_MESSAGE
        | win32pipe.PIPE_NOWAIT
        | win32pipe.PIPE_REJECT_REMOTE_CLIENTS,
        1,
        uia.MAX_REPLY_BYTES,
        _MAX_FRAME,
        100,
        _security(sid),
    )
    try:
        yield handle
    finally:
        handle.Close()


def _connect(handle: object) -> bool:
    try:
        result = win32pipe.ConnectNamedPipe(handle, None)
    except pywintypes.error as error:
        result = error.winerror
    if result in (0, winerror.ERROR_PIPE_CONNECTED):
        return True
    if result == winerror.ERROR_PIPE_LISTENING:
        return False
    if result in (winerror.ERROR_NO_DATA, winerror.ERROR_PIPE_NOT_CONNECTED):
        _disconnect(handle)
        return False
    raise DesktopIpcError("The helper pipe could not accept a connection.")


def _disconnect(handle: object) -> None:
    try:
        win32pipe.DisconnectNamedPipe(handle)
    except pywintypes.error as error:
        if error.winerror != winerror.ERROR_PIPE_NOT_CONNECTED:
            raise


def _read(handle: object, deadline: float, *, limit: int = _MAX_FRAME) -> bytes | None:
    while monotonic() < deadline:
        try:
            status, data = win32file.ReadFile(handle, limit)
        except pywintypes.error as error:
            if error.winerror == winerror.ERROR_NO_DATA:
                sleep(_CONNECTED_POLL)
                continue
            if error.winerror in (
                winerror.ERROR_BROKEN_PIPE,
                winerror.ERROR_PIPE_NOT_CONNECTED,
            ):
                raise _PeerClosed("The pipe peer disconnected.") from None
            if error.winerror == winerror.ERROR_MORE_DATA:
                raise _InvalidFrame("The IPC frame exceeded the limit.") from None
            raise
        if status != 0:
            raise _InvalidFrame("The IPC frame could not be read within its limit.")
        return bytes(data)
    return None


def _write(handle: object, frame: bytes) -> None:
    status, written = win32file.WriteFile(handle, frame)
    if status != 0 or written != len(frame):
        raise _PeerClosed("The IPC frame could not be delivered.")


def _client_matches_logon(handle: object, sid: str) -> bool:
    try:
        return _process_sid(win32pipe.GetNamedPipeClientProcessId(handle)) == sid
    except (pywintypes.error, DesktopIpcError):
        return False


def _serve_client(
    handle: object,
    sid: str,
    inspect: Callable[[uia.View], bytes] | None,
    operate: Callable[[control.Command], dict[str, str | bool]] | None = None,
    explore: ExplorerRequest | None = None,
) -> None:
    deadline = monotonic() + _CLIENT_SECONDS
    try:
        if not _client_matches_logon(handle, sid):
            return
        request = _read(handle, deadline)
        response = None
        if request == _REQUEST:
            response = _RESPONSE
        elif request is not None and (view := _REQUEST_VIEWS.get(request)) is not None:
            response = (
                uia.error_reply("uia_disabled") if inspect is None else inspect(view)
            )
        elif (
            request is not None
            and (command := _REQUEST_CONTROLS.get(request)) is not None
        ):
            result = (
                {
                    "owner": "NONE",
                    "stopped": False,
                    "accepted": False,
                    "action_unconfirmed": False,
                }
                if operate is None
                else operate(command)
            )
            response = json.dumps(
                {"version": 1, "enabled": operate is not None, **result}
            ).encode("ascii")
        elif request is not None and request.startswith(_EXPLORER_PREFIX):
            try:
                body = json.loads(request)
                if (
                    set(body) != {"version", "op", "verb", "task", "operation"}
                    or type(body["version"]) is not int
                    or body["version"] != 1
                    or body["op"] != "explorer"
                ):
                    return
                verb, operation = body["verb"], body["operation"]
                if verb not in explorer.VERBS or operation not in explorer.OPERATIONS:
                    return
                task = UUID(body["task"])
            except (ValueError, TypeError, AttributeError, RecursionError):
                return
            reply = {"status": "not_enabled"} if explore is None else explore(verb, task, operation)
            response = json.dumps({"version": 1, **reply}).encode("ascii")
        if response is not None and len(response) <= uia.MAX_REPLY_BYTES:
            _write(handle, response)
            # A disconnect can discard unread output. Give the caller time
            # to read its response and close, without blocking indefinitely.
            _read(handle, monotonic() + _CLIENT_SECONDS)
    except (_PeerClosed, _InvalidFrame):
        pass
    except pywintypes.error as error:
        if error.winerror not in (
            winerror.ERROR_NO_DATA,
            winerror.ERROR_BROKEN_PIPE,
            winerror.ERROR_PIPE_NOT_CONNECTED,
        ):
            raise
    finally:
        _disconnect(handle)


def _serve(
    name: str,
    sid: str,
    on_active: Callable[[], None],
    stop: Callable[[], bool],
    inspect: Callable[[uia.View], bytes] | None = None,
    operate: Callable[[control.Command], dict[str, str | bool]] | None = None,
    tick: Callable[[], None] | None = None,
    explore: ExplorerRequest | None = None,
) -> None:
    try:
        with _listener(name, sid) as handle:
            on_active()
            failures = 0
            while not stop():
                if tick is not None:
                    tick()
                if _connect(handle):
                    try:
                        _serve_client(handle, sid, inspect, operate, explore)
                    except pywintypes.error:
                        failures += 1
                        if failures >= 3:
                            raise
                    else:
                        failures = 0
                else:
                    sleep(_IDLE_POLL)
    except pywintypes.error:
        raise DesktopIpcError(
            "The helper status pipe could not be opened or served."
        ) from None


def serve_status(
    on_active: Callable[[], None],
    *,
    enable_uia: bool = False,
    enable_chat_downloads: bool = False,
    operate: Callable[[control.Command], dict[str, str | bool]] | None = None,
    tick: Callable[[], None] | None = None,
    explore: ExplorerRequest | None = None,
) -> None:
    """Serve status and explicitly enabled reads until interrupted."""
    name, sid = _endpoint()
    next_read = 0.0

    def inspect(view: uia.View) -> bytes:
        nonlocal next_read
        if not (enable_chat_downloads if view == "downloads" else enable_uia):
            return uia.error_reply("uia_disabled")
        if monotonic() < next_read:
            return uia.error_reply("uia_busy")
        print(f"AURA UI Automation read ({view}).", flush=True)
        try:
            return uia.capture_in_child(view)
        finally:
            next_read = monotonic() + _UIA_PAUSE

    _serve(
        name,
        sid,
        on_active,
        lambda: False,
        inspect if enable_uia or enable_chat_downloads else None,
        operate,
        tick,
        explore,
    )


def _process_sid(pid: int) -> str:
    process = win32api.OpenProcess(
        win32con.PROCESS_QUERY_LIMITED_INFORMATION, False, pid
    )
    try:
        return _logon_sid(process)
    finally:
        process.Close()


def _server_matches_logon(handle: object, sid: str) -> bool:
    security = win32security.GetSecurityInfo(
        handle, win32security.SE_KERNEL_OBJECT, win32security.OWNER_SECURITY_INFORMATION
    )
    return (
        security.GetSecurityDescriptorOwner() == _user_sid()
        and _process_sid(win32pipe.GetNamedPipeServerProcessId(handle)) == sid
    )


def _exchange(
    name: str, sid: str, timeout: float, request: bytes, limit: int
) -> bytes | None:
    deadline = monotonic() + timeout
    while monotonic() < deadline:
        try:
            handle = win32file.CreateFile(
                name,
                _client_access(),
                0,
                None,
                win32con.OPEN_EXISTING,
                win32con.SECURITY_SQOS_PRESENT | win32file.SECURITY_IDENTIFICATION,
                None,
            )
        except pywintypes.error as error:
            if error.winerror == winerror.ERROR_FILE_NOT_FOUND:
                return None
            if error.winerror == winerror.ERROR_PIPE_BUSY:
                sleep(_CONNECTED_POLL)
                continue
            raise DesktopIpcError("The helper status pipe is inaccessible.") from None
        try:
            if not _server_matches_logon(handle, sid):
                raise DesktopIpcError(
                    "The helper server identity did not match this logon."
                )
            win32pipe.SetNamedPipeHandleState(
                handle,
                win32pipe.PIPE_READMODE_MESSAGE | win32pipe.PIPE_NOWAIT,
                None,
                None,
            )
            _write(handle, request)
            response = _read(handle, deadline, limit=limit)
            if response is None:
                raise DesktopIpcError("The desktop helper response timed out.")
            return response
        except pywintypes.error:
            raise DesktopIpcError("The helper status request failed.") from None
        finally:
            handle.Close()
    raise DesktopIpcError("The helper did not become available in time.")


def _query(name: str, sid: str, timeout: float) -> bool:
    response = _exchange(name, sid, timeout, _REQUEST, _MAX_FRAME)
    if response is None:
        return False
    if response != _RESPONSE:
        raise DesktopIpcError("The helper did not return a valid status response.")
    return True


def query_status(*, timeout: float = 2.0) -> bool:
    """Check whether an existing helper is active, without starting it."""
    if not isfinite(timeout) or not 0 < timeout <= 10:
        raise ValueError("Status timeout must be in (0, 10] seconds.")
    name, sid = _endpoint()
    return _query(name, sid, timeout)


def query_control(command: control.Command) -> dict[str, object] | None:
    """Send a fixed request to the authenticated same-logon endpoint."""
    name, sid = _endpoint()
    response = _exchange(name, sid, 2.0, _CONTROL_REQUESTS[command], _MAX_FRAME)
    if response is None:
        return None
    try:
        decoded = json.loads(response)
    except (ValueError, RecursionError):
        raise DesktopIpcError(
            "The helper returned an invalid control response."
        ) from None
    if (
        not isinstance(decoded, dict)
        or type(decoded.get("version")) is not int
        or decoded["version"] != 1
        or decoded.get("owner") not in ("NONE", "HUMAN", "AI")
        or any(
            type(decoded.get(key)) is not bool
            for key in ("enabled", "stopped", "accepted")
        )
        or (
            "action_unconfirmed" in decoded
            and type(decoded["action_unconfirmed"]) is not bool
        )
    ):
        raise DesktopIpcError("The helper returned an invalid control response.")
    # A helper from an earlier version may only acknowledge lease revocation.
    decoded.setdefault("action_unconfirmed", bool(decoded["enabled"]))
    return cast(dict[str, object], decoded)


def query_uia(view: uia.View) -> dict[str, object]:
    """Request one opt-in read through the existing helper connection."""
    name, sid = _endpoint()
    response = _exchange(
        name, sid, _UIA_QUERY_SECONDS, _UIA_REQUESTS[view], uia.MAX_REPLY_BYTES
    )
    if response is None:
        raise DesktopIpcError("The desktop helper is inactive.")
    try:
        decoded = json.loads(response)
    except (ValueError, RecursionError):
        raise DesktopIpcError("The helper returned an invalid UIA response.") from None
    if (
        not isinstance(decoded, dict)
        or type(decoded.get("version")) is not int
        or decoded["version"] != 1
    ):
        raise DesktopIpcError("The helper returned an invalid UIA response.")
    if "error" not in decoded and decoded.get("view") != view:
        raise DesktopIpcError("The helper returned the wrong UIA view.")
    return cast(dict[str, object], decoded)


def query_explorer(
    verb: explorer.Verb, task: UUID, operation: explorer.Operation
) -> dict[str, object]:
    request = json.dumps(
        {"version": 1, "op": "explorer", "verb": verb, "task": str(task), "operation": operation},
        separators=(",", ":"),
    ).encode("ascii")
    name, sid = _endpoint()
    response = _exchange(name, sid, 2.0, request, _MAX_FRAME)
    if response is None:
        return {"version": 1, "status": "unavailable"}
    try:
        reply = json.loads(response)
    except (ValueError, RecursionError):
        raise DesktopIpcError("Invalid Explorer helper response.") from None
    if (
        not isinstance(reply, dict)
        or type(reply.get("version")) is not int or reply["version"] != 1
        or not isinstance(reply.get("status"), str) or reply["status"] not in explorer.STATUSES
    ):
        raise DesktopIpcError("Invalid Explorer helper response.")
    return cast(dict[str, object], reply)
