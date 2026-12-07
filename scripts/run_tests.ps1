# Run the offline unit test suite (no real device required).
# Usage: pwsh -File scripts\run_tests.ps1
$ErrorActionPreference = "Stop"

$repo = Split-Path -Parent $PSScriptRoot
$env:PYTHONPATH = Join-Path $repo "scripts"
Push-Location $repo
try {
    if (Get-Command py -ErrorAction SilentlyContinue) {
        & py -3 -m unittest discover -s tests -v
    } elseif (Get-Command python -ErrorAction SilentlyContinue) {
        & python -m unittest discover -s tests -v
    } else {
        throw "找不到 Python（py 或 python）。请先安装 Python 3.9+。"
    }
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
} finally {
    Pop-Location
}
