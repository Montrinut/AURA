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

## Read Downloads commands from chat

Stop the earlier helper if one is running. Start it from the owner's console:

```powershell
.\backend\.venv\Scripts\python.exe -m desktop_helper --start --enable-chat-downloads
```

Open one Downloads window in File Explorer and keep it unminimized. In a
paired AURA chat, send `ช่วยดูว่าหน้าต่าง Downloads มีปุ่มอะไรบ้าง`. The
result card lists recognized button and menu captions Windows exposes to
the helper. The helper checks the active Explorer location against the
Windows Downloads known folder, including when Explorer is in the
background. This read skips the folder's file list.

## On-demand OCR

From the repository root, install the optional Windows bindings into the
backend virtual environment and list the recognizers available on the host.

```powershell
.\backend\.venv\Scripts\python.exe -m pip install -e './backend[desktop-ocr]'
.\backend\.venv\Scripts\python.exe -m desktop_helper.ocr --list-languages
.\backend\.venv\Scripts\python.exe -m desktop_helper.ocr --language en-US desktop_helper/tests/fixtures/ocr-en.png
```

The console command processes one explicitly selected local PNG. The image
limit is 4 MiB, 4096 pixels per side, and 8,388,608 pixels total. Windows OCR
can impose a lower dimension limit. Output is JSON with up to 8192 UTF-8 bytes
of recognized text and a truncation indicator. Treat the output as untrusted
text. The command does not capture the screen or retain the image or result.

The Windows test host enumerated only `en-US` and rejected `th-TH`. Windows OCR
recognized the synthetic fixture `AURA 123`. Tesseract 2.13.0 Python bindings
with the official Thai data recognized the synthetic fixture `ทดสอบภาษาไทย`
after explicit opt-in. Set the data directory to a trusted local directory
containing `tha.traineddata`. Windows OCR takes precedence when it supports the
requested language. [Windows OCR language enumeration](https://learn.microsoft.com/en-us/uwp/api/windows.media.ocr.ocrengine.availablerecognizerlanguages),
[official Tesseract Thai data](https://github.com/tesseract-ocr/tessdata_fast/blob/4.1.0/tha.traineddata).

```powershell
.\backend\.venv\Scripts\python.exe -m pip install -e './backend[desktop-ocr,desktop-ocr-thai]'
.\backend\.venv\Scripts\python.exe -m desktop_helper.ocr --language th-TH --thai-tessdata C:\local\tessdata desktop_helper/tests/fixtures/ocr-th.png
$env:AURA_TEST_TESSDATA = 'C:\local\tessdata'
.\backend\.venv\Scripts\python.exe -m pytest desktop_helper/tests -q
```

## Optional vision

The backend's internal `OllamaClient.describe_image` accepts one approved PNG
in memory. The owner enables it with `vision_model` in `[ollama]` and selects an
already installed vision model. The service must support Ollama's `:local`
model selector. Start Ollama with `OLLAMA_NO_CLOUD=1`,
`OLLAMA_MAX_LOADED_MODELS=1`, and `OLLAMA_NUM_PARALLEL=1`. The request shares
the chat and planner GPU slot, uses a fixed prompt, and asks Ollama to unload
the model after the response. Vision is disabled when `vision_model` is absent.
There is no vision HTTP endpoint or automatic OCR-to-vision fallback.
[Ollama local-only mode](https://docs.ollama.com/faq#how-do-i-disable-ollama-cloud-features),
[Ollama vision API](https://docs.ollama.com/capabilities/vision).

## Input control (7b)

Control is limited to one toggle of one named native Win32 checkbox per helper
run (ADR-027). It is never combined with `--enable-uia`, and the helper still
starts only from the owner's foreground console.

```powershell
# 1. Focus a synthetic or intended checkbox within five seconds; print its handles.
.\backend\.venv\Scripts\python.exe -m desktop_helper --identify-checkbox
# 2. Approve exactly that window and checkbox.
#    Add --allow-checkbox-click-fallback to authorize the native click fallback.
.\backend\.venv\Scripts\python.exe -m desktop_helper --start --approve-toggle <WINDOW> <CHECKBOX>
```

After approval, focus the checkbox within five seconds. The helper then grants a
single `AI` lease (5 s, renewed by `heartbeat`, never beyond 30 s). Ownership
rules:

- `NONE` is the default and the state after a finished or expired lease.
- Any change in focus, window geometry, or the system's last-input time moves
  ownership to `HUMAN`. The helper never takes control back.
- `takeover` and `stop` also set `HUMAN`; `stop` latches until a new helper run.
- UIA Toggle is tried first. When Toggle is absent, the explicit
  `--allow-checkbox-click-fallback` opt-in sends a bounded `BM_CLICK` to the
  approved checkbox handle. Both paths verify the two-state checkbox result.
- An audit line is flushed to disk before dispatch and again at completion
  (`%LOCALAPPDATA%\AURA\desktop-control.jsonl`). If the write fails, nothing is
  sent.

The host or a script can use `python -m desktop_helper --control state|stop`.

### Windows-MCP fixture observation

Use an isolated Windows virtual environment with Python 3.14 and
`windows-mcp==0.9.1`. Keep the AURA backend on Python 3.12. To exercise the
disposable Win32 fixture from the repository root:

```powershell
$env:AURA_TEST_WINDOWS_MCP_PYTHON = 'C:\path\to\isolated\Scripts\python.exe'
.\backend\.venv\Scripts\python.exe -m pytest desktop_helper/tests/test_windows_control.py -q
```

To preflight the synthetic checkbox in an interactive host run, add
`--windows-mcp-runtime <absolute python.exe>` to
`--start --approve-toggle <WINDOW> <CHECKBOX>`. The observer requires the
`AURA synthetic control` fixture window and its `AURA fixture checkbox`
with matching window, control, process and creation identity. It returns
the two-state checkbox value through a one-tool stdio session. Once the
preflight passes, AURA still requires the normal foreground handoff before
granting one native toggle. The console stop and paired emergency stop use
the same Desktop Helper controller.

## Approved Explorer actions from chat

Start a dedicated helper from the repository root in the host's interactive
console:

```powershell
.\backend\.venv\Scripts\python.exe -m desktop_helper --start --enable-chat-explorer
```

- Send `เปิด Downloads` or `open Downloads` to preview opening the local
  Windows Downloads known folder. The result also covers a folder that is
  already open.
- Send `ย่อหน้าต่าง Downloads` or `minimize Downloads` with one visible
  Downloads window. The preview identifies the selected window. Leave that
  window in front on the host while approving from a paired device.
- Approve the displayed operation and target in Tasks. An expired ticket,
  changed window, lost foreground or human input before dispatch prevents
  the operation.
- Use the Settings emergency stop, `--control stop`, `--control takeover`
  or Ctrl+C to revoke control. If a native action was dispatched but its
  result is unconfirmed, check the host before retrying. Restart the
  dedicated helper to enable actions after takeover or stop.
A paired phone can call `POST /api/v1/desktop/stop` (Settings, "หยุดการควบคุมฉุกเฉิน");
this exposes stop only, with no action or approval endpoint.

An already dispatched Windows action may still complete after ownership is
revoked. The host reply sets `action_unconfirmed` while the action is in
progress or when its outcome could not be verified. The paired phone shows
this distinction after stop.
