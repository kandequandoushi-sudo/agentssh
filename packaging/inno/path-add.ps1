param(
    [Parameter(Mandatory = $true)]
    [string]$Dir
)

$ErrorActionPreference = "Stop"
$Dir = [IO.Path]::GetFullPath($Dir).TrimEnd('\')

$current = [Environment]::GetEnvironmentVariable("Path", "User")
$entries = @()
if ($current) {
    $entries = @($current -split ';' | Where-Object { $_ -ne '' })
}

# 去掉重复项，再把新目录放到最前面，避免被旧版 %USERPROFILE%\.rsh\bin 抢先。
$entries = @($entries | Where-Object { $_.TrimEnd('\') -ne $Dir })
$newPath = (@($Dir) + $entries) -join ';'
[Environment]::SetEnvironmentVariable("Path", $newPath, "User")
