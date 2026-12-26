<#
.SYNOPSIS
    构建 rsh 单文件安装包（rsh-setup-<版本>.exe）。

.DESCRIPTION
    1) 在 packaging\build\venv 中准备构建环境（pyinstaller + paramiko）
    2) 用 PyInstaller 打出独立的 bin\rsh.exe（含 GUI / CLI / MCP）
    3) 组装 payload（bin\ + docs\ + version.txt）并压成 payload.zip
    4) 把 payload 内嵌进 tkinter 安装器，产出单个 exe

.PARAMETER Python
    构建用的 Python，必须带完整 tkinter（含 tcl/tk 数据目录，否则 GUI 会被丢弃）。
    默认用本机 Python 3.14 安装版。

.PARAMETER Version
    覆盖版本号，默认读取 scripts\agent_ssh\__init__.py。

.EXAMPLE
    pwsh -NoProfile -ExecutionPolicy Bypass -File packaging\build.ps1
#>
param(
    [string]$Python = "C:\Users\Administrator\AppData\Local\Programs\Python\Python314\python.exe",
    [string]$Version = "",
    [switch]$InstallerOnly,
    [switch]$ExeOnly
)

$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"

$here = $PSScriptRoot
$repo = Split-Path -Parent $here
$build = Join-Path $here "build"
$venv = Join-Path $build "venv"
$vpy = Join-Path $venv "Scripts\python.exe"
$dist = Join-Path $here "dist"

function Step([string]$text) { Write-Host "`n==> $text" -ForegroundColor Cyan }

if (-not (Test-Path -LiteralPath $Python)) {
    throw "找不到构建用 Python：$Python"
}

# ---------------------------------------------------------------- 0. 版本号
if (-not $Version) {
    $init = Get-Content -LiteralPath (Join-Path $repo "scripts\agent_ssh\__init__.py") -Raw
    if ($init -match '__version__\s*=\s*"([0-9.]+)"') { $Version = $Matches[1] }
    else { throw "无法从 __init__.py 读取版本号" }
}
Write-Host "构建版本 v$Version"

New-Item -ItemType Directory -Force -Path $build, $dist | Out-Null

$payload = Join-Path $build "payload"
if ($InstallerOnly) {
    Step "复用已有 payload（跳过 rsh.exe 重新打包）"
    if (-not (Test-Path -LiteralPath (Join-Path $payload "payload.zip"))) {
        throw "没有可复用的 payload.zip，去掉 -InstallerOnly 重新构建"
    }
}

# ---------------------------------------------------------------- 1. 构建环境
if (-not $InstallerOnly) {
if (-not (Test-Path -LiteralPath $vpy)) {
    Step "创建构建虚拟环境"
    & $Python -m venv $venv
    if ($LASTEXITCODE -ne 0) { throw "venv 创建失败" }
}

Step "安装构建依赖（pyinstaller / paramiko / pillow）"
& $vpy -m pip install --disable-pip-version-check --quiet --upgrade pip
& $vpy -m pip install --disable-pip-version-check --quiet pyinstaller paramiko pillow
if ($LASTEXITCODE -ne 0) { throw "依赖安装失败" }

$assets = Join-Path $repo "scripts\agent_ssh\assets"

# ---------------------------------------------------------------- 2. rsh.exe
Step "打包 rsh.exe（onedir 单文件，含 GUI/CLI/MCP）"
$pyiArgs = @(
    "-m", "PyInstaller",
    "--noconfirm", "--clean", "--onefile", "--console",
    "--name", "rsh",
    "--icon", (Join-Path $here "inno\rsh.ico"),
    "--paths", (Join-Path $repo "scripts"),
    "--collect-submodules", "agent_ssh",
    "--collect-submodules", "paramiko",
    "--hidden-import", "cryptography",
    "--hidden-import", "tkinter",
    "--hidden-import", "PIL.ImageTk",
    "--hidden-import", "PIL._tkinter_finder",
    "--add-data", "$assets;agent_ssh/assets",
    "--distpath", (Join-Path $build "pyi"),
    "--workpath", (Join-Path $build "work\rsh"),
    "--specpath", (Join-Path $build "spec"),
    (Join-Path $repo "scripts\rsh_app.py")
)
& $vpy @pyiArgs
if ($LASTEXITCODE -ne 0) { throw "rsh.exe 打包失败" }

$exe = Join-Path $build "pyi\rsh.exe"
if (-not (Test-Path -LiteralPath $exe)) { throw "没有生成 rsh.exe" }
Write-Host ("rsh.exe 大小：{0:N1} MB" -f ((Get-Item -LiteralPath $exe).Length / 1MB))

Step "打包 rsh-gui.exe（windowed GUI 启动器，不创建控制台）"
$pyiGuiArgs = @(
    "-m", "PyInstaller",
    "--noconfirm", "--clean", "--onefile", "--windowed",
    "--name", "rsh-gui",
    "--icon", (Join-Path $here "inno\rsh.ico"),
    "--paths", (Join-Path $repo "scripts"),
    "--collect-submodules", "agent_ssh",
    "--collect-submodules", "paramiko",
    "--hidden-import", "cryptography",
    "--hidden-import", "tkinter",
    "--hidden-import", "PIL.ImageTk",
    "--hidden-import", "PIL._tkinter_finder",
    "--add-data", "$assets;agent_ssh/assets",
    "--distpath", (Join-Path $build "pyi"),
    "--workpath", (Join-Path $build "work\rsh-gui"),
    "--specpath", (Join-Path $build "spec"),
    (Join-Path $repo "scripts\rsh_app.py")
)
& $vpy @pyiGuiArgs
if ($LASTEXITCODE -ne 0) { throw "rsh-gui.exe 打包失败" }
$guiExe = Join-Path $build "pyi\rsh-gui.exe"
if (-not (Test-Path -LiteralPath $guiExe)) { throw "没有生成 rsh-gui.exe" }
Write-Host ("rsh-gui.exe 大小：{0:N1} MB" -f ((Get-Item -LiteralPath $guiExe).Length / 1MB))

if ($ExeOnly) {
    Write-Host ""
    Write-Host ("完成（仅 rsh.exe / rsh-gui.exe）：{0}" -f $exe) -ForegroundColor Green
    return
}

# ---------------------------------------------------------------- 3. payload
Step "组装 payload"
if (Test-Path -LiteralPath $payload) { Remove-Item -LiteralPath $payload -Recurse -Force }
New-Item -ItemType Directory -Force -Path (Join-Path $payload "bin"), (Join-Path $payload "docs") | Out-Null

Copy-Item -LiteralPath $exe -Destination (Join-Path $payload "bin\rsh.exe")
Copy-Item -LiteralPath $guiExe -Destination (Join-Path $payload "bin\rsh-gui.exe")
[System.IO.File]::WriteAllText((Join-Path $payload "version.txt"), $Version, (New-Object System.Text.UTF8Encoding($false)))

$docSources = @(
    "README.md",
    "LICENSE",
    "docs\README.txt",
    "docs\SECURITY.md",
    "docs\CHANGELOG.md",
    "docs\THIRD_PARTY_NOTICES.md",
    "docs\SOURCE.txt",
    "docs\AGENT_USAGE.md",
    "docs\AGENT_GUIDE.md",
    "docs\说明.md"
)
foreach ($doc in $docSources) {
    $source = Join-Path $repo $doc
    $docName = Split-Path -Leaf $doc
    if (Test-Path -LiteralPath $source) {
        Copy-Item -LiteralPath $source -Destination (Join-Path $payload "docs\$docName")
    }
}

Step "压缩 payload.zip"
$zip = Join-Path $build "payload.zip"
if (Test-Path -LiteralPath $zip) { Remove-Item -LiteralPath $zip -Force }
Compress-Archive -Path (Join-Path $payload "*") -DestinationPath $zip -CompressionLevel Optimal
Copy-Item -LiteralPath $zip -Destination (Join-Path $payload "payload.zip")
Write-Host ("payload.zip 大小：{0:N1} MB" -f ((Get-Item -LiteralPath $zip).Length / 1MB))
}

# ---------------------------------------------------------------- 4. 安装器
Step "打包安装器 rsh-setup-$Version.exe"
$setupArgs = @(
    "-m", "PyInstaller",
    "--noconfirm", "--clean", "--onefile", "--windowed",
    "--name", "rsh-setup-$Version",
    "--add-data", "$payload;payload",
    "--hidden-import", "tkinter",
    "--distpath", $dist,
    "--workpath", (Join-Path $build "work\setup"),
    "--specpath", (Join-Path $build "spec"),
    (Join-Path $here "installer.py")
)
& $vpy @setupArgs
if ($LASTEXITCODE -ne 0) { throw "安装器打包失败" }

$setup = Join-Path $dist "rsh-setup-$Version.exe"
if (-not (Test-Path -LiteralPath $setup)) { throw "没有生成安装器 exe" }

# 按发布版本归档：Releases\<版本>\rsh-setup-<版本>.exe + SHA256SUMS.txt
$releaseDir = Join-Path $repo "Releases\$Version"
New-Item -ItemType Directory -Force -Path $releaseDir | Out-Null
$releaseExe = Join-Path $releaseDir (Split-Path -Leaf $setup)
Copy-Item -LiteralPath $setup -Destination $releaseExe -Force
$hash = (Get-FileHash -Algorithm SHA256 -LiteralPath $releaseExe).Hash.ToLower()
"$hash  $(Split-Path -Leaf $setup)" | Set-Content -LiteralPath (Join-Path $releaseDir "SHA256SUMS.txt") -Encoding ascii

Write-Host ""
Write-Host ("完成：{0}（{1:N1} MB）" -f $releaseExe, ((Get-Item -LiteralPath $releaseExe).Length / 1MB)) -ForegroundColor Green
Write-Host ("构建输出：{0}" -f $setup) -ForegroundColor Green
