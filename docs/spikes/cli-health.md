# P0-06 Owner-run CLI health checklist

Run the checks in PowerShell on the Windows host. These commands inspect the installed CLI and its existing sign-in status without submitting a model prompt.

## Codex

```powershell
codex.cmd --version
codex.cmd --help
codex.cmd exec --help
codex.cmd login status
$LASTEXITCODE
```

Record the version and relevant help lines for `exec`, `--json`, `--sandbox` (including `read-only` if listed), and approval settings. For login, record the status and exit code. If a command or option is unavailable, record the error or absence. [Codex CLI reference](https://developers.openai.com/codex/cli/reference)

## Claude Code

```powershell
claude --version
claude --help
claude auth status --text
$LASTEXITCODE
```

Record the version and relevant help lines for `-p` or `--print`, `--output-format` (including `stream-json` if listed), `--permission-mode`, and `--allowedTools` or `--tools`. For authentication, record the status, authentication method if shown, and exit code. If the installed release lacks the status command, record that and leave authentication unverified. [Claude Code CLI reference](https://code.claude.com/docs/en/cli-reference)

If the native installation is outside PATH in a new Windows shell, run the same help check by absolute path:

```powershell
& "$env:USERPROFILE\.local\bin\claude.exe" --help |
    Select-String -Pattern '^\s*(?:-\w,\s*)?--(print|output-format|permission-mode|allowedTools|tools)\b'
```

## Subscription check

For each available CLI, the owner checks whether the terms applicable to their account permit AURA to invoke the official CLI non-interactively using the signed-in subscription. Record `yes`, `no`, or `unclear`, along with the applicable source link and review date. [OpenAI Terms of Use](https://openai.com/policies/terms-of-use/) · [Codex plan guide](https://help.openai.com/en/articles/11369540-using-codex-with-your-chatgpt-plan) · [Anthropic Consumer Terms](https://www.anthropic.com/legal/consumer-terms) · [Claude Code plan guide](https://support.claude.com/en/articles/11145838-use-claude-code-with-your-pro-max-or-ultra-plan)

Share versions, relevant help excerpts, and status summaries. Omit credentials, emails, account or organization identifiers, local profile paths, and options that bypass permission controls from anything shared or recorded. Report `command not found` if a CLI is unavailable. Mock mode remains the default.

## Owner results

| CLI | Availability and version | Help evidence | Sign-in status and exit code | Subscription check |
| --- | --- | --- | --- | --- |
| Codex | Available via `codex.cmd`, version 0.179.0. | Top-level help lists `--sandbox <SANDBOX_MODE>` and `--ask-for-approval <APPROVAL_POLICY>`. `exec --help` lists `--sandbox <SANDBOX_MODE>` and `--json` for JSONL on stdout. The supplied excerpt does not show the sandbox mode values. | Owner confirmed sign-in via ChatGPT, exit code 0. | Yes, as reported by the owner on 2026-12-20. |
| Claude Code | Version 2.1.353. Available via `%USERPROFILE%\.local\bin\claude.exe` even in PowerShell sessions without that directory on PATH. | Owner's help excerpt shows `-p` / `--print`, `--output-format stream-json`, `--permission-mode`, `--allowedTools` / `--allowed-tools`, and `--tools`. | Owner confirmed Claude Pro sign-in. Exit code not captured. | Yes, as reported by the owner on 2026-12-20. |

The owner supplied the conclusions in chat. No specific provider clause was cited in the reply. Live worker smoke tests are tracked in P3-05.
