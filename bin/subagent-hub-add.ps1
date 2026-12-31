#!/usr/bin/env pwsh
$ErrorActionPreference = "Stop"

$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$PluginRoot = Split-Path -Parent $ScriptDir
$env:PYTHONUTF8 = "1"
$env:PYTHONIOENCODING = "utf-8"

$VenvPy = Join-Path $PluginRoot ".venv\Scripts\python.exe"
$AddScript = Join-Path $PluginRoot "bin\add_agent.py"

if (Test-Path $VenvPy) {
    & $VenvPy -B $AddScript @args
    exit $LASTEXITCODE
}

if (Get-Command py -ErrorAction SilentlyContinue) {
    & py -3 -B $AddScript @args
    exit $LASTEXITCODE
}

& python -B $AddScript @args
exit $LASTEXITCODE
