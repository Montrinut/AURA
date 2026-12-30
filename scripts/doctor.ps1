# Report local tool availability and versions for AURA development.
param([switch]$McpProbe)

Set-StrictMode -Version Latest

$repoRoot = Split-Path -Parent $PSScriptRoot
$tools = @(
    @{
        Name = 'python'
        Commands = @('python.exe')
        Fallback = Join-Path $repoRoot 'backend\.venv\Scripts\python.exe'
        Arguments = @('--version')
        VersionPattern = '^Python (\d+\.\d+\.\d+)\b'
    }
    @{
        Name = 'node'
        Commands = @('node.exe')
        Fallback = Join-Path $env:ProgramFiles 'nodejs\node.exe'
        Arguments = @('--version')
        VersionPattern = '^v(\d+\.\d+\.\d+)\b'
    }
    @{
        Name = 'git'
        Commands = @('git.exe')
        Fallback = Join-Path $env:ProgramFiles 'Git\cmd\git.exe'
        Arguments = @('--version')
        VersionPattern = '^git version (\d+(?:\.\d+){2,3})\b'
    }
    @{
        Name = 'ollama'
        Commands = @('ollama.exe')
        Fallback = Join-Path $env:LOCALAPPDATA 'Programs\Ollama\ollama.exe'
    }
    @{
        Name = 'nvidia-smi'
        Commands = @('nvidia-smi.exe')
        Fallback = Join-Path $env:ProgramFiles 'NVIDIA Corporation\NVSMI\nvidia-smi.exe'
        Arguments = @('--version')
        VersionPattern = '^NVIDIA-SMI\s+version\s*:\s*(\d+(?:\.\d+){1,3})\b'
    }
    @{ Name = 'codex'; Commands = @('codex.exe', 'codex.cmd', 'codex.ps1') }
    @{ Name = 'claude'; Commands = @('claude.exe', 'claude.cmd', 'claude.ps1') }
    @{
        Name = 'tailscale'
        Commands = @('tailscale.exe')
        Fallback = Join-Path $env:ProgramFiles 'Tailscale\tailscale.exe'
        Arguments = @('version')
        VersionPattern = '^(\d+\.\d+\.\d+)\b'
    }
)

foreach ($tool in $tools) {
    $name = $tool.Name
    # Skip Windows app aliases, which can open the Store instead of a CLI.
    $command = Get-Command -Name $tool.Commands -CommandType Application,ExternalScript -All -ErrorAction SilentlyContinue |
        Where-Object { $_.Source -notlike '*\Microsoft\WindowsApps\*' } |
        Select-Object -First 1 -ExpandProperty Source
    if (-not $command -and $tool.ContainsKey('Fallback') -and
        (Test-Path -LiteralPath $tool.Fallback -PathType Leaf)) {
        $command = $tool.Fallback
    }

    if (-not $command) {
        Write-Output "MISSING $name"
        continue
    }

    # Detect Ollama and the cloud CLIs without contacting a service or invoking shims.
    if (-not $tool.ContainsKey('Arguments')) {
        Write-Output "OK $name (found)"
        continue
    }

    $versionArguments = $tool.Arguments
    $version = $null
    try {
        $versionOutput = & $command @versionArguments 2>$null
        if ($LASTEXITCODE -eq 0) {
            $version = $versionOutput | ForEach-Object {
                if ($_ -match $tool.VersionPattern) { $Matches[1] }
            } | Select-Object -First 1
        }
    } catch {
        # A discovered executable may still fail to start. Never echo its error.
    }

    if ($version) {
        Write-Output "VERSION $name $version"
    } else {
        Write-Output "OK $name (found; version unavailable)"
    }
}

$backend = Join-Path $repoRoot 'backend'
$backendPython = Join-Path $backend '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $backendPython -PathType Leaf)) {
    Write-Output 'MISSING mcp (backend virtual environment unavailable)'
    exit [int]$McpProbe.IsPresent
}

$mcpVersion = & $backendPython -I -c "from importlib.metadata import version; print(version('mcp'))" 2>$null
if ($LASTEXITCODE -ne 0 -or $mcpVersion -notmatch '^\d+\.\d+\.\d+$') {
    Write-Output 'MISSING mcp (backend SDK unavailable)'
    exit [int]$McpProbe.IsPresent
}
Write-Output "VERSION mcp $mcpVersion"
if ($McpProbe) {
    Push-Location -LiteralPath $backend
    try {
        $readiness = & $backendPython -E -s -m app.tools.mcp_client 2>$null
        $probeExit = $LASTEXITCODE
        if ($readiness -notin @('ready', 'unsupported', 'unavailable', 'timeout')) {
            $readiness = 'unavailable'
            $probeExit = 1
        }
        Write-Output "STATUS mcp_fixture $readiness"
        exit $probeExit
    } finally {
        Pop-Location
    }
}

exit 0
