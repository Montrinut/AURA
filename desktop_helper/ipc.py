"""Authenticated local status transport for the Windows desktop helper."""

import sys
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from math import isfinite
from time import monotonic, sleep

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
_FIRST_PIPE_INSTANCE = 0x00080000
_MAX_FRAME = 256
_CLIENT_SECONDS = 0.75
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
        _MAX_FRAME,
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


def _read(handle: object, deadline: float) -> bytes | None:
    while monotonic() < deadline:
        try:
            status, data = win32file.ReadFile(handle, _MAX_FRAME)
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


def _serve_client(handle: object, sid: str) -> None:
    deadline = monotonic() + _CLIENT_SECONDS
    try:
        if _client_matches_logon(handle, sid) and _read(handle, deadline) == _REQUEST:
            _write(handle, _RESPONSE)
            # A disconnect can discard unread output. Give the caller time
            # to read its response and close, without blocking indefinitely.
            _read(handle, deadline)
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
    name: str, sid: str, on_active: Callable[[], None], stop: Callable[[], bool]
) -> None:
    try:
        with _listener(name, sid) as handle:
            on_active()
            failures = 0
            while not stop():
                if _connect(handle):
                    try:
                        _serve_client(handle, sid)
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


def serve_status(on_active: Callable[[], None]) -> None:
    """Serve status until the foreground controller is interrupted."""
    name, sid = _endpoint()
    _serve(name, sid, on_active, lambda: False)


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


def _query(name: str, sid: str, timeout: float) -> bool:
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
                return False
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
            _write(handle, _REQUEST)
            response = _read(handle, deadline)
            if response is None:
                raise DesktopIpcError("The helper status response timed out.")
            if response != _RESPONSE:
                raise DesktopIpcError(
                    "The helper did not return a valid status response."
                )
            return True
        except pywintypes.error:
            raise DesktopIpcError("The helper status request failed.") from None
        finally:
            handle.Close()
    raise DesktopIpcError("The helper did not become available in time.")


def query_status(*, timeout: float = 2.0) -> bool:
    """Check whether an existing helper is active, without starting it."""
    if not isfinite(timeout) or not 0 < timeout <= 10:
        raise ValueError("Status timeout must be in (0, 10] seconds.")
    name, sid = _endpoint()
    return _query(name, sid, timeout)
