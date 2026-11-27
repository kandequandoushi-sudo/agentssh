#Requires -Version 5.1
# Copyright (C) 2026 agentssh contributors
# SPDX-License-Identifier: GPL-3.0-or-later
<#
.SYNOPSIS
    Uninstall agentssh (rsh).

.DESCRIPTION
    Stops the daemon, removes %USERPROFILE%\.rsh from the user PATH, and deletes
    %USERPROFILE%\.rsh (vault, sessions, venv, app).

.PARAMETER KeepData
    Keep %USERPROFILE%\.rsh (vault + sessions) but remove PATH and the venv/app.
#>
[CmdletBinding()]
param(
    [switch]$KeepData
)

$ErrorActionPreference = "Stop"
$HomeDir = Join-Path $env:USERPROFILE ".rsh"
$BinDir  = Join-Path $HomeDir "bin"

# Stop daemon (best effort).
$stateFile = Join-Path $HomeDir "daemon.json"
if (Test-Path $stateFile) {
    try {
        $state = Get-Content $stateFile -Raw | ConvertFrom-Json
        if ($state.pid) { Stop-Process -Id ([int]$state.pid) -Force -ErrorAction SilentlyContinue }
    } catch { }
}

# Remove from user PATH.
$userPath = [Environment]::GetEnvironmentVariable("Path", "User")
if ($userPath) {
    $entries = $userPath.Split(";") | Where-Object { $_ -ne "" -and $_ -ne $BinDir }
    [Environment]::SetEnvironmentVariable("Path", ($entries -join ";"), "User")
    Write-Host "[rsh] 已从用户 PATH 移除 $BinDir"
}

if ($KeepData) {
    foreach ($item in @("app", "venv", "bin")) {
        $target = Join-Path $HomeDir $item
        if (Test-Path $target) { Remove-Item -Recurse -Force $target }
    }
    Write-Host "[rsh] 已删除程序与虚拟环境，保留 $HomeDir 中的 vault/sessions"
} else {
    if (Test-Path $HomeDir) { Remove-Item -Recurse -Force $HomeDir }
    Write-Host "[rsh] 已删除 $HomeDir（含保存的密码）"
}
