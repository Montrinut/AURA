# Private access and storage maintenance

## Serve AURA over the tailnet

Use the current Tailscale clients on the Windows host and phone. Both devices
must be authorized in the same tailnet. Restrict the tailnet policy so that
only the intended users or devices can reach the AURA host on TCP 443.
Enable MagicDNS and tailnet HTTPS certificates if prompted. HTTPS certificates
make the machine's certificate name visible in public certificate transparency
logs, so choose a non-sensitive machine name. Keep Funnel and router port
forwarding disabled for AURA. [Tailscale Serve](https://tailscale.com/docs/features/tailscale-serve) · [Tailscale HTTPS](https://tailscale.com/kb/1153/enabling-https) · [Access controls](https://tailscale.com/docs/features/access-control)

1. Build the frontend from `frontend/` with `npm run build`. From
   `backend/`, run `.venv\Scripts\python.exe -m alembic upgrade head` and
   then start `.venv\Scripts\python.exe -m app.main` in an interactive host
   console. Use the default `127.0.0.1:8000` or substitute your configured
   loopback port below.
2. In a second PowerShell window, verify the local backend and review
   existing Tailscale listeners before adding the proxy.

   ```powershell
   Invoke-RestMethod 'http://127.0.0.1:8000/health'
   Get-NetTCPConnection -State Listen -LocalPort 8000 | Select-Object LocalAddress, LocalPort
   tailscale serve status
   tailscale funnel status
   ```

   Confirm the AURA listener is on `127.0.0.1` before continuing.

3. If port 443 is available on the host's tailnet HTTPS listener, start Serve
   and keep its terminal open. Use the HTTPS URL it prints. App pairing,
   session cookies, CSRF, and approvals still apply over Serve.

   ```powershell
   tailscale serve --https=443 http://127.0.0.1:8000
   ```

   Confirm the command reports access within your tailnet. Stop this
   foreground session with Ctrl+C. Check `tailscale serve status` after
   stopping. [Tailscale Serve CLI](https://tailscale.com/docs/reference/tailscale-cli/serve)

### Owner verification on a phone

1. Turn off Wi-Fi, keep mobile data and Tailscale connected, and open the
   HTTPS URL printed by Serve in a private browser window. Confirm AURA
   asks to pair and accepts a fresh single-use code from the host console.
2. Open a paired view such as Resources and refresh it to verify the API
   works across the tunnel. Check that a new private window on the phone
   with Tailscale disconnected cannot reach the same URL's `/health` path.
3. Record the date and the outcomes of the paired and disconnected checks.
   Keep the pairing code, full tailnet URL, and any account details out of
   the report. This off-LAN verification requires the owner's phone.

## Back up the runtime database and expire managed files

The command runs once and exits. Run it from `backend/` as the same Windows
user that starts AURA, using the same runtime configuration.

```powershell
.venv\Scripts\python.exe -m app.maintenance
```

The command uses the online SQLite backup API and includes committed WAL
data from the live database. It validates a standalone copy before placing
it in `backups\` under the configured runtime directory. By default this is
`%LOCALAPPDATA%\AURA\backups\`. Keep backups within the same private
storage boundary as the database. [Python SQLite backup API](https://docs.python.org/3.12/library/sqlite3.html#sqlite3.Connection.backup)

Set the retention periods in `%LOCALAPPDATA%\AURA\config.toml`. Each setting
accepts 1–3650 whole days and defaults to 30.

```toml
[maintenance]
backup_retention_days = 30
log_retention_days = 30
```

After successfully publishing a backup, the command removes expired managed
backups and retired logs directly within the runtime `logs\` folder.
Retention uses the file's last modification time. Rotated log names follow
the `aura.log.1`, `aura.log.2026-12-24`, or `aura-worker.log.1` format.
Keep live logs under their unsuffixed names. A nonzero exit code indicates
failure or an inaccessible file, so review the latest task result after a
scheduled run.

For nightly runs, create a Windows Task Scheduler task for this account.
Set a daily trigger. Point the program to the absolute path of
`backend\.venv\Scripts\python.exe`, set arguments to `-m app.maintenance`,
and set **Start in** to the absolute `backend` directory. If the backend
uses a custom data directory, ensure the scheduled process sees the same
`AURA_DATA_DIR`. Choose the setting that avoids starting a second instance
while the task is running. Run the task once and verify a new backup in the
expected runtime folder.

To restore a snapshot, stop AURA before touching the live database. Move
the original `aura.db` and any accompanying `aura.db-wal` and
`aura.db-shm` into a private recovery directory together before copying the
selected snapshot into place as `aura.db`. Run the migrations and
`.venv\Scripts\python.exe -m app.main --revoke-sessions` before restarting
AURA and pairing again.
