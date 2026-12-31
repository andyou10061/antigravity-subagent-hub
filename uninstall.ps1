# Antigravity SubAgent Hub Uninstaller for Windows (PowerShell 5.1+ / 7+)
# Usage:
#   .\uninstall.ps1          # Remove plugin only (keeps user config & API secrets)
#   .\uninstall.ps1 -Purge   # Also remove %APPDATA%\subagent-hub and %LOCALAPPDATA%\subagent-hub

param(
    [switch]$Purge,
    [switch]$Help
)

$ErrorActionPreference = "Stop"

if ($Help) {
    Write-Host "Usage: .\uninstall.ps1 [-Purge] [-Help]"
    exit 0
}

if ($env:ANTIGRAVITY_PLUGINS_DIR) {
    $PluginsRoot = $env:ANTIGRAVITY_PLUGINS_DIR
} else {
    $PluginsRoot = Join-Path $env:USERPROFILE ".gemini\config\plugins"
}
$TargetDir = Join-Path $PluginsRoot "subagent-hub"

if (Test-Path $TargetDir) {
    Remove-Item -LiteralPath $TargetDir -Recurse -Force
    Write-Host "Removed plugin directory: $TargetDir"
} else {
    Write-Host "Plugin directory not found (already removed): $TargetDir"
}

if ($env:SUBAGENT_HUB_CONFIG_DIR) {
    $CfgDir = $env:SUBAGENT_HUB_CONFIG_DIR
} elseif ($env:APPDATA) {
    $CfgDir = Join-Path $env:APPDATA "subagent-hub"
} else {
    $CfgDir = Join-Path $env:USERPROFILE "AppData\Roaming\subagent-hub"
}

if ($env:SUBAGENT_HUB_CACHE_DIR) {
    $CacheDir = $env:SUBAGENT_HUB_CACHE_DIR
} elseif ($env:LOCALAPPDATA) {
    $CacheDir = Join-Path $env:LOCALAPPDATA "subagent-hub"
} else {
    $CacheDir = Join-Path $env:USERPROFILE "AppData\Local\subagent-hub"
}

if ($Purge) {
    if (Test-Path $CfgDir) { Remove-Item -LiteralPath $CfgDir -Recurse -Force }
    if (Test-Path $CacheDir) { Remove-Item -LiteralPath $CacheDir -Recurse -Force }
    Write-Host "Purged user config, secrets, chat history, and cache."
} else {
    Write-Host "Note: Your config & secrets in $CfgDir were preserved (pass -Purge to delete)."
}
