param(
    [Parameter(Mandatory = $true)]
    [string[]]$Path,
    [string]$Thumbprint = $env:RSH_SIGN_THUMBPRINT,
    [string]$TimestampUrl = "http://timestamp.digicert.com"
)

$ErrorActionPreference = "Stop"

function Find-SignTool {
    $cmd = Get-Command signtool.exe -ErrorAction SilentlyContinue
    if ($cmd) { return $cmd.Source }
    $roots = @(
        (Join-Path ${env:ProgramFiles(x86)} "Windows Kits\10\bin"),
        (Join-Path $env:ProgramFiles "Windows Kits\10\bin")
    )
    foreach ($root in $roots) {
        if (-not (Test-Path -LiteralPath $root)) { continue }
        $candidate = Get-ChildItem -LiteralPath $root -Recurse -Filter signtool.exe -ErrorAction SilentlyContinue |
            Where-Object { $_.FullName -match '\\x64\\signtool\.exe$' } |
            Sort-Object FullName -Descending |
            Select-Object -First 1
        if ($candidate) { return $candidate.FullName }
    }
    throw "找不到 signtool.exe。请安装 Windows SDK（含 Signing Tools）。"
}

$signtool = Find-SignTool
foreach ($file in $Path) {
    if (-not (Test-Path -LiteralPath $file)) { throw "待签名文件不存在：$file" }
    $signArgs = @("sign", "/fd", "SHA256", "/td", "SHA256", "/tr", $TimestampUrl)
    if ($Thumbprint) {
        $signArgs += @("/sha1", $Thumbprint)
    } else {
        $signArgs += @("/a")
    }
    $signArgs += (Resolve-Path -LiteralPath $file).Path
    Write-Host "签名：$file"
    & $signtool @signArgs
    if ($LASTEXITCODE -ne 0) { throw "签名失败：$file" }
    & $signtool verify /pa /v $file
    if ($LASTEXITCODE -ne 0) { throw "签名校验失败：$file" }
}
