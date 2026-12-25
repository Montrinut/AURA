# Windows desktop helper

Run the helper manually from an interactive Windows console at the repository
root. The existing backend virtual environment supplies Python and pywin32.

```powershell
.\backend\.venv\Scripts\python.exe -m desktop_helper --start
```

Keep this console open while the helper is active. It displays
`AURA Desktop Helper ACTIVE` once its status listener is ready. Press Ctrl+C
in that console to stop the helper.

Query the same Windows logon from another console:

```powershell
.\backend\.venv\Scripts\python.exe -m desktop_helper --status
```

The command returns 0 for an active helper, 1 when the helper is absent, and
2 for an IPC or invocation error. The importable client is
`desktop_helper.ipc.query_status()`.

The pipe accepts one bounded status message per connection. Windows
authorizes connections using the logon SID, and each peer checks the
other process's logon identity. The client also checks the pipe object's
owner. Remote pipe clients are rejected. Processes in the same Windows
logon share access to this status endpoint. The helper has no HTTP routes
and P7-01 exposes no desktop information.

```powershell
.\backend\.venv\Scripts\python.exe -m pytest desktop_helper/tests -q
```

The integration tests use separate pipe names and a fixture child process.
Run them under the regular Windows logon token. A sandbox token with
restricted identities can be denied by the logon-scoped DACL.
