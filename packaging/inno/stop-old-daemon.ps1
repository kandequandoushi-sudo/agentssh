$ErrorActionPreference = "SilentlyContinue"
$stateFile = Join-Path $env:USERPROFILE ".rsh\daemon.json"
if (Test-Path -LiteralPath $stateFile) {
    $state = Get-Content -LiteralPath $stateFile -Raw | ConvertFrom-Json
    if ($state.pid) {
        Stop-Process -Id ([int]$state.pid) -Force
    }
}
exit 0
