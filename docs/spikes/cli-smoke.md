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
