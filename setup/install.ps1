#Requires -Version 5.1
<#
.SYNOPSIS
    Install agentssh (rsh) for the current user.

.DESCRIPTION
    * copies the scripts to %USERPROFILE%\.rsh\app (an ASCII-only path)
    * creates an isolated virtualenv in %USERPROFILE%\.rsh\venv
    * installs paramiko from packaging\wheels (offline) or PyPI (fallback)
    * writes rsh.cmd / rsh_mcp.cmd into %USERPROFILE%\.rsh\bin
    * appends that bin directory to the *user* PATH (undo: setup\uninstall.ps1)

.PARAMETER Python
    Python 3.9+ interpreter to build the venv from (default: python / py -3).

.PARAMETER NoPath
    Do not modify the user PATH; just print how to call rsh.

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File .\setup\install.ps1
#>
[CmdletBinding()]
param(
    [string]$Python = "",
    [switch]$NoPath
)

$ErrorActionPreference = "Stop"

function Write-Step([string]$Text) { Write-Host "[rsh] $Text" -ForegroundColor Cyan }
function Fail([string]$Text) { Write-Host "[rsh] 错误：$Text" -ForegroundColor Red; exit 1 }

$Root    = Split-Path -Parent $PSScriptRoot
$HomeDir = Join-Path $env:USERPROFILE ".rsh"
$AppDir  = Join-Path $HomeDir "app"
$VenvDir = Join-Path $HomeDir "venv"
$BinDir  = Join-Path $HomeDir "bin"
$Wheels  = Join-Path $Root "packaging\wheels"
$VenvPy  = Join-Path $VenvDir "Scripts\python.exe"

# --- locate a suitable Python ------------------------------------------------
function Resolve-Python([string]$Explicit) {
    $candidates = @()
    if ($Explicit) { $candidates += $Explicit }
    $candidates += @("python", "py")
    foreach ($candidate in $candidates) {
        try {
            $cmd = Get-Command $candidate -ErrorAction Stop
            $exe = $cmd.Source
            if ($candidate -eq "py") {
                $version = & $exe -3 -c "import sys; print('%d.%d' % sys.version_info[:2])" 2>$null
                if ($LASTEXITCODE -eq 0) { return @($exe, "-3", $version) }
            } else {
                $version = & $exe -c "import sys; print('%d.%d' % sys.version_info[:2])" 2>$null
                if ($LASTEXITCODE -eq 0) { return @($exe, "", $version) }
            }
        } catch { }
    }
    Fail "找不到 Python 3。请先安装 Python 3.9+ 并用 -Python 指定路径。"
}

if (-not $Python) {
    $resolved = Resolve-Python ""
} else {
    $resolved = Resolve-Python $Python
}
$PythonExe = $resolved[0]
$PythonArg = $resolved[1]
$PythonVer = $resolved[2]
Write-Step "使用 Python $PythonVer：$PythonExe $PythonArg"

$parts = $PythonVer.Split(".")
if ([int]$parts[0] -lt 3 -or ([int]$parts[0] -eq 3 -and [int]$parts[1] -lt 9)) {
    Fail "需要 Python 3.9+，当前是 $PythonVer"
}
if ($PythonVer -ne "3.14") {
    Write-Step "提示：packaging\wheels 的离线包只适配 CPython 3.14；当前 $PythonVer 若离线安装失败会自动改用 PyPI"
}

# --- copy application --------------------------------------------------------
# --- stop a running daemon before replacing the app (Windows locks its cwd) ---
$stateFile = Join-Path $HomeDir "daemon.json"
if (Test-Path $stateFile) {
    try {
        $state = Get-Content $stateFile -Raw | ConvertFrom-Json
        if ($state.pid) {
            Write-Step "停止正在运行的守护进程 (pid $($state.pid))"
            Stop-Process -Id ([int]$state.pid) -Force -ErrorAction SilentlyContinue
            Start-Sleep -Milliseconds 500
        }
    } catch { }
}

Write-Step "安装到 $AppDir"
New-Item -ItemType Directory -Force $HomeDir | Out-Null
if (Test-Path $AppDir) { Remove-Item -Recurse -Force $AppDir }
New-Item -ItemType Directory -Force $AppDir | Out-Null
Copy-Item -Path (Join-Path $Root "scripts\*") -Destination $AppDir -Recurse -Force
New-Item -ItemType Directory -Force $BinDir | Out-Null

$ErrorActionPreference = "Continue"  # native tools write to stderr; check exit codes explicitly

# --- virtualenv --------------------------------------------------------------
if (-not (Test-Path $VenvPy)) {
    Write-Step "创建虚拟环境 $VenvDir"
    if ($PythonArg) {
        & $PythonExe $PythonArg -m venv $VenvDir
    } else {
        & $PythonExe -m venv $VenvDir
    }
    if ($LASTEXITCODE -ne 0 -or -not (Test-Path $VenvPy)) { Fail "创建 venv 失败" }
}

# --- paramiko ----------------------------------------------------------------
$paramikoOk = $false
& $VenvPy -c "import paramiko" 2>&1 | Out-Null
if ($LASTEXITCODE -eq 0) { $paramikoOk = $true }

if (-not $paramikoOk) {
    if (Test-Path $Wheels) {
        Write-Step "从离线 wheels 安装 paramiko（$Wheels）"
        & $VenvPy -m pip install --disable-pip-version-check --no-index --find-links $Wheels "paramiko>=5.0,<6"
    }
    if ($LASTEXITCODE -ne 0 -or -not (Test-Path $Wheels)) {
        Write-Step "改为从 PyPI 安装 paramiko"
        & $VenvPy -m pip install --disable-pip-version-check "paramiko>=5.0,<6"
    }
    if ($LASTEXITCODE -ne 0) { Fail "paramiko 安装失败，请检查网络或 packaging\wheels" }
}

# --- launchers ---------------------------------------------------------------
$rshCmd = @"
@echo off
setlocal
set "RSH_PY=%USERPROFILE%\.rsh\venv\Scripts\python.exe"
if not exist "%RSH_PY%" set "RSH_PY=python"
"%RSH_PY%" "%USERPROFILE%\.rsh\app\rsh.py" %*
"@
Set-Content -Path (Join-Path $BinDir "rsh.cmd") -Value $rshCmd -Encoding ASCII

$mcpCmd = @"
@echo off
setlocal
set "RSH_PY=%USERPROFILE%\.rsh\venv\Scripts\python.exe"
if not exist "%RSH_PY%" set "RSH_PY=python"
"%RSH_PY%" "%USERPROFILE%\.rsh\app\rsh_mcp.py" %*
"@
Set-Content -Path (Join-Path $BinDir "rsh_mcp.cmd") -Value $mcpCmd -Encoding ASCII

# Double-click launcher: opens the GUI window (pythonw = no console flash).
# rsh-start.cmd keeps the old console wizard for machines without Tk.
$guiCmd = @"
@echo off
setlocal
set "RSH_PYW=%USERPROFILE%\.rsh\venv\Scripts\pythonw.exe"
set "RSH_PY=%USERPROFILE%\.rsh\venv\Scripts\python.exe"
if not exist "%RSH_PYW%" set "RSH_PYW=%RSH_PY%"
if not exist "%RSH_PY%" set "RSH_PY=python"
start "" "%RSH_PYW%" "%USERPROFILE%\.rsh\app\gui.py"
"@
Set-Content -Path (Join-Path $BinDir "启动rsh.cmd") -Value $guiCmd -Encoding ASCII
Set-Content -Path (Join-Path $BinDir "rsh-gui.cmd") -Value $guiCmd -Encoding ASCII

$startCmd = @"
@echo off
chcp 65001 >nul
setlocal
title rsh launcher
set "RSH_PY=%USERPROFILE%\.rsh\venv\Scripts\python.exe"
if not exist "%RSH_PY%" set "RSH_PY=python"
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"
"%RSH_PY%" "%USERPROFILE%\.rsh\app\launcher.py"
echo.
echo [rsh] launcher exited. Press any key to close this window.
pause >nul
"@
Set-Content -Path (Join-Path $BinDir "rsh-start.cmd") -Value $startCmd -Encoding ASCII

# --- PATH --------------------------------------------------------------------
$pathNote = "未修改 PATH。请把 $BinDir 加入 PATH，或直接运行 $BinDir\rsh.cmd"
if (-not $NoPath) {
    $userPath = [Environment]::GetEnvironmentVariable("Path", "User")
    if ($null -eq $userPath) { $userPath = "" }
    $entries = $userPath.Split(";") | Where-Object { $_ -ne "" }
    if ($entries -notcontains $BinDir) {
        $newPath = (@($entries) + $BinDir) -join ";"
        [Environment]::SetEnvironmentVariable("Path", $newPath, "User")
        $pathNote = "已把 $BinDir 加入用户 PATH（新开的终端生效）"
    } else {
        $pathNote = "$BinDir 已在用户 PATH 中"
    }
    $env:Path = "$env:Path;$BinDir"
}
Write-Step $pathNote

# --- verify ------------------------------------------------------------------
Write-Step "自检"
& $VenvPy (Join-Path $AppDir "rsh.py") doctor --human
if ($LASTEXITCODE -ne 0) {
    Write-Host "[rsh] doctor 报告了问题，请按上面的提示处理。" -ForegroundColor Yellow
}

Write-Host ""
Write-Host "安装完成。使用方式：" -ForegroundColor Green
Write-Host "  1) 双击「setup\启动rsh.cmd」或「$BinDir\启动rsh.cmd」，选择已保存设备或输入设备 IP/密码并选择权限模式"
Write-Host "     也可以在自己的终端运行：rsh start"
Write-Host "  2) 保持启动器窗口打开，智能体即可执行：rsh exec `"uname -a`""
Write-Host "  3) 关闭启动器窗口 = 断开 SSH 并停止服务（窗口会实时显示智能体执行的每条命令）"
Write-Host "     密码默认不写盘；连上后可选择“保存设备”，只存 Windows DPAPI 加密的密文"
Write-Host ""
Write-Host "卸载：powershell -ExecutionPolicy Bypass -File .\setup\uninstall.ps1"
