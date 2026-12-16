$ErrorActionPreference = "SilentlyContinue"
# Stop a running rsh launcher/daemon before upgrade or uninstall.
# Safety: never kill a pid from daemon.json unless it can be identified as rsh.
$stateFile = Join-Path $env:USERPROFILE ".rsh\daemon.json"
if (-not (Test-Path -LiteralPath $stateFile)) { exit 0 }
try {
    $state = Get-Content -LiteralPath $stateFile -Raw -Encoding UTF8 | ConvertFrom-Json
} catch { exit 0 }
$procId = 0
if (-not [int]::TryParse([string]$state.pid, [ref]$procId)) { exit 0 }
if ($procId -le 0) { exit 0 }

$proc = Get-CimInstance Win32_Process -Filter "ProcessId = $procId" 2>$null
if (-not $proc) { exit 0 }
$exe = [string]$proc.ExecutablePath
$cmd = [string]$proc.CommandLine
$exeName = ""
if ($exe) { $exeName = [IO.Path]::GetFileName($exe) }
$isRsh = ($exeName -ieq "rsh.exe")
$isSourceRun = ($exeName -match "^(python|pythonw)([0-9.]*)\.exe$") -and ($cmd -match "agent_ssh|rsh_app")
if (-not ($isRsh -or $isSourceRun)) { exit 0 }

Stop-Process -Id $procId -Force -ErrorAction SilentlyContinue
exit 0