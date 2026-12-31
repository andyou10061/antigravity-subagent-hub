# Antigravity SubAgent Hub Installer for Windows (PowerShell 5.1+ / 7+)
# Usage:
#   .\install.ps1              # Install plugin + isolated Python venv
#   .\install.ps1 -RebuildUi   # Rebuild ui/src -> server/hub.html via npm before installing

param(
    [switch]$RebuildUi,
    [switch]$Help
)

$ErrorActionPreference = "Stop"

if ($Help) {
    Write-Host "Usage: .\install.ps1 [-RebuildUi] [-Help]"
    exit 0
}

$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
if ($env:ANTIGRAVITY_PLUGINS_DIR) {
    $PluginsRoot = $env:ANTIGRAVITY_PLUGINS_DIR
} else {
    $PluginsRoot = Join-Path $env:USERPROFILE ".gemini\config\plugins"
}
$TargetDir = Join-Path $PluginsRoot "subagent-hub"

function Find-Python311 {
    $candidates = @(
        @("py", "-3.13"),
        @("py", "-3.12"),
        @("py", "-3.11"),
        @("py", "-3"),
        @("python"),
        @("python3")
    )
    foreach ($cand in $candidates) {
        $exe = $cand[0]
        $prefixArgs = @()
        if ($cand.Count -gt 1) {
            $prefixArgs = $cand[1..($cand.Count - 1)]
        }
        $cmdInfo = Get-Command $exe -ErrorAction SilentlyContinue
        if (-not $cmdInfo) {
            continue
        }
        try {
            $verArgs = @()
            $verArgs += $prefixArgs
            $verArgs += @("-c", "import sys; print(sys.executable) if sys.version_info >= (3, 11) else sys.exit(1)")
            $out = & $exe @verArgs 2>$null
            if ($LASTEXITCODE -eq 0 -and $out) {
                $resolved = ($out | Select-Object -First 1).ToString().Trim()
                if ($resolved -and (Test-Path $resolved)) {
                    return $resolved
                }
            }
        } catch {
            continue
        }
    }
    return $null
}

$PythonBin = Find-Python311
if (-not $PythonBin) {
    Write-Error "Python >= 3.11 is required. Please install Python 3.11+ from https://www.python.org/downloads/ (check 'Add python.exe to PATH') and retry."
    exit 1
}

$PyVer = (& $PythonBin --version 2>&1).ToString().Trim()
Write-Host "==> Installing Antigravity SubAgent Hub (Windows)"
Write-Host "    Python : $PythonBin ($PyVer)"
Write-Host "    Target : $TargetDir"

if ($RebuildUi) {
    Write-Host "==> Rebuilding MCP App UI bundle..."
    Push-Location (Join-Path $ScriptDir "ui")
    try {
        & npm install --no-audit --no-fund
        if ($LASTEXITCODE -ne 0) { throw "npm install failed with exit code $LASTEXITCODE" }
        & npm run build
        if ($LASTEXITCODE -ne 0) { throw "npm run build failed with exit code $LASTEXITCODE" }
    } finally {
        Pop-Location
    }
}

New-Item -ItemType Directory -Force -Path $TargetDir | Out-Null

# Preserve existing rules\AGENTS.md if upgrading an existing install
$ExistingRulesPath = Join-Path $TargetDir "rules\AGENTS.md"
$SavedRules = $null
if (Test-Path $ExistingRulesPath) {
    $SavedRules = [System.IO.File]::ReadAllText($ExistingRulesPath, [System.Text.UTF8Encoding]::new($false))
}

# Mirror repository files into TargetDir while keeping .venv intact
$RobocopyArgs = @(
    $ScriptDir,
    $TargetDir,
    "/MIR",
    "/NFL", "/NDL", "/NJH", "/NJS", "/NP",
    "/XD", ".git", ".github", ".venv", "__pycache__", "tests", "promo-video", "node_modules",
    "/XF", "*.pyc", "*.pyo"
)
& robocopy @RobocopyArgs | Out-Null
$rc = $LASTEXITCODE
if ($rc -ge 8) {
    throw "robocopy failed with exit code $rc"
}
$global:LASTEXITCODE = 0

if ($null -ne $SavedRules) {
    $RulesDir = Join-Path $TargetDir "rules"
    New-Item -ItemType Directory -Force -Path $RulesDir | Out-Null
    [System.IO.File]::WriteAllText($ExistingRulesPath, $SavedRules, [System.Text.UTF8Encoding]::new($false))
}

Write-Host "==> Setting up isolated Python virtualenv..."
$VenvDir = Join-Path $TargetDir ".venv"
$VenvPython = Join-Path $VenvDir "Scripts\python.exe"
if (-not (Test-Path $VenvPython)) {
    & $PythonBin -m venv $VenvDir
    if ($LASTEXITCODE -ne 0) { throw "Failed to create Python virtualenv" }
}

& $VenvPython -m pip install --quiet --upgrade pip
if ($LASTEXITCODE -ne 0) { throw "pip upgrade failed" }
& $VenvPython -m pip install --quiet -r (Join-Path $TargetDir "requirements.txt")
if ($LASTEXITCODE -ne 0) { throw "pip install -r requirements.txt failed" }

# Generate Windows-native mcp_config.json and hooks.json using the isolated venv Python
# (avoids bash dependency, Windows Store python3 stubs, and POSIX shell variable expansion)
$Utf8NoBom = [System.Text.UTF8Encoding]::new($false)
$HubServerPy = Join-Path $TargetDir "server\hub_server.py"
$PreHookPy = Join-Path $TargetDir "hooks\pre_invocation_hook.py"
$AssocHookPy = Join-Path $TargetDir "hooks\associate_chat.py"

$McpConfig = [ordered]@{
    mcpServers = [ordered]@{
        hub = [ordered]@{
            command = $VenvPython
            args = @(
                "-uB",
                $HubServerPy,
                "--data-dir=`${PLUGIN_DATA}"
            )
            env = [ordered]@{
                PYTHONUTF8 = "1"
                PYTHONIOENCODING = "utf-8"
            }
            timeoutSeconds = 300
        }
    }
}
$McpJson = $McpConfig | ConvertTo-Json -Depth 6
[System.IO.File]::WriteAllText((Join-Path $TargetDir "mcp_config.json"), $McpJson + "`n", $Utf8NoBom)

$HooksConfig = [ordered]@{
    "subagent-hub-router" = [ordered]@{
        enabled = $true
        PreInvocation = @(
            [ordered]@{
                type = "command"
                command = "`"$VenvPython`" -S `"$PreHookPy`""
                timeout = 5
            }
        )
        PreToolUse = @(
            [ordered]@{
                matcher = "^(call_mcp_tool|mcp_tool|mcp_subagent-hub_hub_.*)$"
                hooks = @(
                    [ordered]@{
                        type = "command"
                        command = "`"$VenvPython`" -S `"$AssocHookPy`""
                        timeout = 4
                    }
                )
            }
        )
    }
}
$HooksJson = $HooksConfig | ConvertTo-Json -Depth 8
[System.IO.File]::WriteAllText((Join-Path $TargetDir "hooks.json"), $HooksJson + "`n", $Utf8NoBom)

$AddCmd = Join-Path $TargetDir "bin\subagent-hub-add.cmd"
Write-Host ""
Write-Host "Installation complete!"
Write-Host "  1. Open Antigravity -> Plugins Manager -> enable 'SubAgent Hub' (or reload if upgrading)."
Write-Host "  2. Open 'SubAgent Hub' from the sidebar to connect CLI Agents, API profiles, or custom agents."
Write-Host "  3. Quick terminal custom-agent helper:"
Write-Host "     `"$AddCmd`" `"<agent-command>`""
