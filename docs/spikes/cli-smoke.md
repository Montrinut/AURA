# P3-05 Read-only CLI smoke tests

Run on Windows on 2026-12-23 with explicit owner approval for the official
Codex and Claude Code CLIs. Application revision `dcdf6c1`.

## Method

- Created a temporary Git repository with a single synthetic `README.md` and
  registered it in a scratch SQLite database. Each leased request used the
  AURA exporter to copy only the digest-approved README into a fresh workspace.
- Ran the adapters with their existing fixed read-only arguments, Job Object
  runner, and a 50-second deadline per invocation. Asked each CLI to reply
  with only the verification value in the README. The Codex retry used a new
  repository and explicitly asked for plain text without quotes or backticks.
- Checked the returned answer against the synthetic value, verified the source
  README was unchanged, and verified that each exported workspace was removed.
  Only answers matching the synthetic value were captured. Provider diagnostics,
  account data, and unmatched model text were omitted.

## Results

| CLI | Installed version | Preflight health | Fixture check | AURA worker |
| --- | --- | --- | --- | --- |
| Claude Code | 2.1.353 | `available` | Pass. Returned the exact synthetic value. | Not registered |
| Codex | 0.179.0 | `available` | Fail. Both runs exited 0, yet neither returned the expected value. The second response did not contain the value at all. | Disabled pending P3-07 |

All three calls reached progress `[100]`, exited with code `0`, had
untruncated process output, left the source fixture unchanged, and cleaned up
the exported workspace. The process and adapter status established completion.
The separate fixture check established whether the answer matched.

### Initial run

Expected value: `AURA-SMOKE-9742df7c6b9b`

Claude Code result:

```json
{"status":"succeeded","summary":"Claude Code completed.","mock":false,"error_code":null,"details":{"answer":"AURA-SMOKE-9742df7c6b9b"}}
```

Codex result, with unmatched answer omitted:

```json
{"status":"succeeded","summary":"Codex completed.","mock":false,"error_code":null}
```

### Codex retry

Expected value: `AURA-SMOKE-7b07543371bc`

The retry returned the same adapter status and summary as the initial Codex
run. The 61-character response did not contain the expected value. The cause
was not established by this smoke test. No live workers were enabled.

## P3-07 Codex follow-up

Run on 2026-12-23 with explicit owner approval, using the same Codex CLI
0.179.0, read-only CLI arguments, workspace exporter, and bounded runner.
The file-read prompt asked for the synthetic README value and used
`READ_FAILED` as a diagnostic response if the read failed.

| Run | README command outcome | Adapter | Fixture check |
| --- | --- | --- | --- |
| Baseline 1 | Failed, no exit code, no output | `succeeded` | Returned `READ_FAILED` |
| Baseline 2 | Failed, no exit code, no output | `succeeded` | Returned `READ_FAILED` |
| Controlled Windows environment | Failed, no exit code, no output | `succeeded` | Returned `READ_FAILED` |
| No-tool prompt control | No command events | `succeeded` | Returned the exact prompt value `AURA-DIAG-215834dba712` |

The environment control added only a fixed PATH of existing Windows system
and PowerShell directories, `windir`, and `SystemDrive` for that invocation.
It kept the same read-only flags. Every run exited with CLI code `0`, kept the
source README unchanged, and removed the export. Process output was intact.

The failed read accounts for the missing value. Codex emitted a failed
`command_execution` item for README with `exit_code: null` and an empty
`aggregated_output`. The CLI then produced a final assistant response and
completed the turn. The adapter checks turn completion and exit status and
does not use command outcomes to determine success. The no-tool control
confirmed that the adapter can preserve a valid final answer. The events
did not identify the underlying reason for the command failure. Codex
remains disabled pending P3-08.

## P3-08 Read-only failure reporting

Run on 2026-12-23 with explicit owner approval. Used Codex CLI 0.179.0,
the existing read-only arguments, and the same single-file synthetic export.
An explicit plain read still produced a failed command item with no exit
code or output. The final model text mentioned approval and rejection,
while the structured command event carried no cause. Upstream documentation
describes the interaction between read-only mode and command approval.
It does not identify the precise policy decision in this run.
[Codex sandbox documentation](https://learn.chatgpt.com/docs/sandboxing)

| Patched comparison | Command count | CLI exit | Adapter result | Expected value |
| --- | ---: | ---: | --- | --- |
| Synthetic README read | 1 | 0 | `failed / command_unavailable` | Missing |
| No-tool prompt control | 0 | 0 | `succeeded` | Exact match, `AURA-FIXTURE-77fa5ecbff87` |

The read still completed the CLI turn and the CLI reported a failed command
with no exit code. The adapter now returns a failure instead of exposing
the final diagnostic text as a successful answer. Both runs had untruncated
output, preserved the source README, and removed the export. The file-read
acceptance check remains blocked under the original restrictions. Codex
remains disabled in AURA.

### Approved stdin comparison

Ran both paths with explicit owner approval on 2026-12-23 at revision
`38caf52` using Codex CLI 0.179.0. Each request received a new export
containing only the digest-approved synthetic README from a temporary Git
repository. The instruction argument in both runs omitted the expected value.

| Input | Model commands | CLI exit | Adapter result | Expected value |
| --- | ---: | ---: | --- | --- |
| Ask Codex to open README | 1 | 0 | `failed / command_unavailable` | Missing |
| Supply the approved README as stdin context | 0 | 0 | `succeeded` | Exact match, `AURA-STDIN-6e8f44fe1987` |

For the second run, a temporary trusted Python helper opened the verified copy
of `README.md` in binary read mode inside the exported directory and passed
that handle as stdin to the normal Codex argv using `subprocess.run` with
`shell=False`. The helper ran inside the existing Job Object so its Codex
child remained covered by the same timeout and tree cleanup. The Codex
invocation kept `--sandbox read-only`, `--ask-for-approval never`, the same
ephemeral and config settings, and a separate positional instruction directing
the model to treat the stdin block as data. Prompt-plus-stdin is a supported
CLI input mode. [Codex non-interactive mode](https://developers.openai.com/codex/noninteractive#advanced-stdin-piping)

Both exports were cleaned up and both source and exported README contents
were unchanged. The stdin result establishes that the model can process the
approved file content with the original restrictions. The direct-read cause
was still unavailable in JSONL. The helper was used only for this manual
comparison and was not added to the adapter. Codex remains disabled.

### Integrated adapter stdin smoke

Ran on 2026-12-23 with Codex CLI 0.179.0 using the adapter, exporter, and
Job Object runner. The temporary Git repository contained `README.md`,
`guide.txt`, and a third synthetic file outside the approval list. The
invocation's stdin JSON contained exactly the digest-approved README and
guide. The instruction argument did not include the marker, and the CLI
kept the read-only and no-approval settings.

The adapter returned the exact synthetic value `AURA-ADAPTER-7e83eabb13f8`.
The CLI exited with code 0 and untruncated output. It made zero model
command calls. The test verified unchanged source and export contents and
cleanup of the workspace. The standalone filesystem-read limitation
remains. Dispatcher registration was outside this smoke test.
