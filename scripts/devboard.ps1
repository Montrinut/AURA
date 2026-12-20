# Starts the AURA dev dashboard on http://127.0.0.1:8765 (localhost only).
# Usage: powershell -ExecutionPolicy Bypass -File scripts/devboard.ps1 [-Port 8765] [-NoBrowser]
param(
    [int]$Port = 8765,
    [switch]$NoBrowser
)

$root = Split-Path -Parent $PSScriptRoot
$script = Join-Path $root "tools\devboard\devboard.py"

$python = Get-Command python -ErrorAction SilentlyContinue
if ($null -eq $python) { $python = Get-Command py -ErrorAction SilentlyContinue }
if ($null -eq $python) {
    Write-Error "Python 3 was not found on PATH."
    exit 1
}

if (-not $NoBrowser) {
    Start-Process "http://127.0.0.1:$Port"
}
& $python.Source $script --port $Port
