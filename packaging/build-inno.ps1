# Build the Windows installer with Inno Setup.
# Requires: Python 3.14 (with tkinter) and Inno Setup 6 (ISCC.exe).
# Usage: pwsh -File packaging\build-inno.ps1
param(
    [string]$Python = "C:\Users\Administrator\AppData\Local\Programs\Python\Python314\python.exe",
    [string]$Iscc = "",
    [switch]$Sign,
    [string]$Thumbprint = $env:RSH_SIGN_THUMBPRINT
)

$ErrorActionPreference = "Stop"
$here = $PSScriptRoot
$repo = Split-Path -Parent $here
$buildScript = Join-Path $here "build.ps1"
$iss = Join-Path $here "inno\rsh.iss"
$exe = Join-Path $here "build\pyi\rsh.exe"
$outDir = Join-Path $here "dist-inno"

function Step([string]$text) { Write-Host "`n==> $text" -ForegroundColor Cyan }

# ---- version ---------------------------------------------------------------
$init = Get-Content -LiteralPath (Join-Path $repo "scripts\agent_ssh\__init__.py") -Raw
if ($init -match '__version__\s*=\s*"([0-9]+\.[0-9]+\.[0-9]+)"') {
    $version = $Matches[1]
} else {
    throw "无法从 scripts\agent_ssh\__init__.py 读取语义化版本号"
}
Write-Host "发布版本 v$version"

# ---- 1. rsh.exe ------------------------------------------------------------
Step "构建 rsh.exe（PyInstaller）"
& pwsh -NoProfile -ExecutionPolicy Bypass -File $buildScript -ExeOnly -Python $Python -Version $version
if ($LASTEXITCODE -ne 0 -or -not (Test-Path -LiteralPath $exe)) {
    throw "rsh.exe 构建失败"
}
$actual = (& $exe --version) -join ""
if ($LASTEXITCODE -ne 0 -or $actual -notmatch [regex]::Escape($version)) {
    throw "rsh.exe 版本校验失败：$actual（期望 $version）"
}
$guiExe = Join-Path $here "build\pyi\rsh-gui.exe"
if (-not (Test-Path -LiteralPath $guiExe)) {
    throw "缺少 rsh-gui.exe（GUI 启动器）"
}
Write-Host "rsh.exe 版本校验通过：$actual；rsh-gui.exe 已生成"

if ($Sign) {
    Step "签名 rsh.exe"
    & pwsh -NoProfile -ExecutionPolicy Bypass -File (Join-Path $here "sign.ps1") -Path $exe -Thumbprint $Thumbprint
    if ($LASTEXITCODE -ne 0) { throw "rsh.exe 签名失败" }
}

# ---- 2. locate ISCC --------------------------------------------------------
if (-not $Iscc) {
    $candidates = @(
        (Join-Path $env:LOCALAPPDATA "Programs\Inno Setup 6\ISCC.exe"),
        "C:\Program Files\Inno Setup 6\ISCC.exe",
        "C:\Program Files (x86)\Inno Setup 6\ISCC.exe"
    )
    foreach ($candidate in $candidates) {
        if (Test-Path -LiteralPath $candidate) { $Iscc = $candidate; break }
    }
}
if (-not $Iscc -or -not (Test-Path -LiteralPath $Iscc)) {
    $cmd = Get-Command ISCC.exe -ErrorAction SilentlyContinue
    if ($cmd) { $Iscc = $cmd.Source }
}
if (-not $Iscc -or -not (Test-Path -LiteralPath $Iscc)) {
    throw "找不到 Inno Setup 6 的 ISCC.exe。请先安装：winget install JRSoftware.InnoSetup"
}

# ---- 3. Inno Setup ---------------------------------------------------------
Step "调用 Inno Setup 生成安装向导"
New-Item -ItemType Directory -Force -Path $outDir | Out-Null
& $Iscc "/DVersion=$version" "/O$outDir" "/Qp" $iss
if ($LASTEXITCODE -ne 0) { throw "Inno Setup 编译失败" }

$setup = Join-Path $outDir "rsh-setup-$version.exe"
if (-not (Test-Path -LiteralPath $setup)) { throw "没有生成安装包：$setup" }

if ($Sign) {
    Step "签名安装包"
    & pwsh -NoProfile -ExecutionPolicy Bypass -File (Join-Path $here "sign.ps1") -Path $setup -Thumbprint $Thumbprint
    if ($LASTEXITCODE -ne 0) { throw "安装包签名失败" }
}

# ---- 4. 按版本归档 ---------------------------------------------------------
Step "归档到 Releases\$version"
$releaseDir = Join-Path $repo "Releases\$version"
New-Item -ItemType Directory -Force -Path $releaseDir | Out-Null
$releaseExe = Join-Path $releaseDir (Split-Path -Leaf $setup)
Copy-Item -LiteralPath $setup -Destination $releaseExe -Force
$hash = (Get-FileHash -Algorithm SHA256 -LiteralPath $releaseExe).Hash.ToLower()
"$hash  $(Split-Path -Leaf $setup)" | Set-Content -LiteralPath (Join-Path $releaseDir "SHA256SUMS.txt") -Encoding ascii

Write-Host ""
Write-Host ("完成：{0}（{1:N1} MB）" -f $releaseExe, ((Get-Item -LiteralPath $releaseExe).Length / 1MB)) -ForegroundColor Green
