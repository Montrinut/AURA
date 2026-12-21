[CmdletBinding()]
param(
    [string] $DataDir = (Join-Path $env:LOCALAPPDATA 'AURA\phase1-demo'),
    [ValidateRange(1, 65535)] [int] $Port = 8000
)

$ErrorActionPreference = 'Stop'
$backend = Join-Path $PSScriptRoot '..\backend'
$python = Join-Path $backend '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $python -PathType Leaf)) {
    throw 'Create backend/.venv and install the backend dependencies first. See README.md.'
}
if (-not [System.IO.Path]::IsPathRooted($DataDir)) {
    throw 'DataDir must be an absolute path outside the repository.'
}

$previousData = $env:AURA_DATA_DIR
$previousHost = $env:AURA_HOST
$previousPort = $env:AURA_PORT
Push-Location -LiteralPath $backend
try {
    $env:AURA_DATA_DIR = $DataDir
    $env:AURA_HOST = '127.0.0.1'
    $env:AURA_PORT = [string] $Port

    & $python -m alembic upgrade head
    if ($LASTEXITCODE -ne 0) {
        throw "Database migration failed (exit $LASTEXITCODE)."
    }

    Write-Host "AURA Phase 1 demo at http://127.0.0.1:$Port. Press Ctrl+C to stop."
    & $python -m app.main
    if ($LASTEXITCODE -ne 0) {
        throw "Backend exited with code $LASTEXITCODE."
    }
} finally {
    Pop-Location
    $env:AURA_DATA_DIR = $previousData
    $env:AURA_HOST = $previousHost
    $env:AURA_PORT = $previousPort
}
