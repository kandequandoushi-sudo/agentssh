param(
    [string]$CurrentAppDir = ""
)

# Removes any previous rsh installation registered with Windows (same AppId),
# regardless of where it was installed (per-user or per-machine, any directory).
# The previous uninstaller is always run in silent mode, which also keeps the
# user's saved devices/passwords in %USERPROFILE%\.rsh.

$ErrorActionPreference = 'SilentlyContinue'
$appGuid = '{B1198E88-162F-47A9-ACC1-327062C0DE9C}'
$roots = @(
    'HKLM:\Software\Microsoft\Windows\CurrentVersion\Uninstall',
    'HKLM:\Software\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall',
    'HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall',
    'HKCU:\Software\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall'
)

function Get-UninstallerPath([string]$Command) {
    if ([string]::IsNullOrWhiteSpace($Command)) { return $null }
    $cmd = $Command.Trim()
    if ($cmd.StartsWith('"')) {
        $end = $cmd.IndexOf('"', 1)
        if ($end -gt 1) { return $cmd.Substring(1, $end - 1) }
    }
    $m = [regex]::Match($cmd, '^(.+?\.exe)(\s|$)', [System.Text.RegularExpressions.RegexOptions]::IgnoreCase)
    if ($m.Success) { return $m.Groups[1].Value.Trim('"') }
    return $cmd
}

function Get-OldUninstallEntries {
    $entries = @()
    foreach ($root in $roots) {
        if (-not (Test-Path -LiteralPath $root)) { continue }
        $keys = Get-ChildItem -LiteralPath $root -ErrorAction SilentlyContinue | Where-Object { $_.PSChildName -like "*$appGuid*" }
        foreach ($key in $keys) {
            $props = Get-ItemProperty -LiteralPath $key.PSPath -ErrorAction SilentlyContinue
            if (-not $props) { continue }
            $cmd = $props.QuietUninstallString
            if (-not $cmd) { $cmd = $props.UninstallString }
            $exe = Get-UninstallerPath $cmd
            $installDir = $props.InstallLocation
            if ($exe) {
                $entries += [pscustomobject]@{
                    KeyPath = $key.PSPath
                    Exe = $exe
                    InstallDir = $installDir
                }
            }
        }
    }
    return $entries
}

$entries = @(Get-OldUninstallEntries)
$seen = New-Object System.Collections.Generic.HashSet[string] ([System.StringComparer]::OrdinalIgnoreCase)
$targets = @()

function Add-Target([string]$ExePath) {
    if ([string]::IsNullOrWhiteSpace($ExePath)) { return }
    $full = [IO.Path]::GetFullPath($ExePath)
    if (-not (Test-Path -LiteralPath $full -PathType Leaf)) { return }
    if ($seen.Add($full)) {
        $script:targets += $full
    }
}

foreach ($e in $entries) {
    if ($e.Exe) { Add-Target $e.Exe }
}

# Fallback for old per-user installs whose uninstall registry key is missing.
if ($env:LOCALAPPDATA) {
    Add-Target (Join-Path $env:LOCALAPPDATA 'Programs\rsh\unins000.exe')
}

foreach ($exe in $targets) {
    $dir = Split-Path -Parent $exe
    try {
        $proc = Start-Process -FilePath $exe -ArgumentList '/VERYSILENT', '/SUPPRESSMSGBOXES', '/NORESTART' -WindowStyle Hidden -PassThru
    } catch {
        continue
    }
    # Inno's original unins000.exe hands off to a temporary copy and exits.
    # Wait until the installed uninstaller file is gone, then give the temp
    # uninstaller a moment to remove the old program directory and shortcuts.
    $deadline = (Get-Date).AddSeconds(60)
    while ((Test-Path -LiteralPath $exe) -and ((Get-Date) -lt $deadline)) {
        Start-Sleep -Milliseconds 250
    }
    $dirDeadline = (Get-Date).AddSeconds(20)
    if ($dir) {
        while ((Test-Path -LiteralPath $dir) -and ((Get-Date) -lt $dirDeadline)) {
            Start-Sleep -Milliseconds 250
        }
    }
    Start-Sleep -Milliseconds 500
}

# Remove stale uninstall registry keys left behind by a broken previous
# uninstaller (only when the registered uninstaller no longer exists).
foreach ($e in @(Get-OldUninstallEntries)) {
    if ($e.Exe -and (Test-Path -LiteralPath $e.Exe -PathType Leaf)) { continue }
    if ($e.KeyPath) {
        Remove-Item -LiteralPath $e.KeyPath -Recurse -Force -ErrorAction SilentlyContinue
    }
}

exit 0