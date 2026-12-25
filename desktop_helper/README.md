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

The pipe accepts one bounded request per connection. Windows authorizes
connections using the logon SID, and each peer checks the other process's
logon identity. The client also checks the pipe object's owner. Processes
in the same Windows logon share access. There is no HTTP endpoint.

## Opt-in UI Automation reads

Start with UI Automation explicitly enabled, then request one view from
another console in the same Windows logon:

```powershell
.\backend\.venv\Scripts\python.exe -m desktop_helper --start --enable-uia
.\backend\.venv\Scripts\python.exe -m desktop_helper --inspect windows
.\backend\.venv\Scripts\python.exe -m desktop_helper --inspect focused
.\backend\.venv\Scripts\python.exe -m desktop_helper --inspect tree
```

`windows` lists eligible top-level windows, `focused` describes the focused
element, and `tree` reads the foreground window's control tree. The console
indicates each read without logging labels or contents. Each response has a
limit of 48 visited nodes, depth 4 for the tree, and 8192 UTF-8 bytes. The
per-request child process has a three-second deadline. Status can briefly
report busy during a read. The helper samples only when requested.

The reader checks password state on each element and its raw ancestors
without asking UIA to substitute a default value. Password fields,
protected subtrees, and elements whose protection cannot be verified are
omitted. Label reads are allowed only for structural control types. The
reader omits edit and document names and makes no value or text-pattern
queries. Treat returned labels as untrusted application text.
[UI Automation property retrieval](https://learn.microsoft.com/en-us/windows/win32/api/uiautomationclient/nf-uiautomationclient-iuiautomationelement-getcurrentpropertyvalueex)

```powershell
.\backend\.venv\Scripts\python.exe -m pytest desktop_helper/tests -q
```

The integration tests use separate pipe names and a fixture child process.
Native UIA verification targets a hidden synthetic Win32 window.
Run them under the regular Windows logon token. A sandbox token with
restricted identities can be denied by the logon-scoped DACL.
