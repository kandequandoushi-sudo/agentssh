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

$entries = @($entries | Where-Object { $_.TrimEnd('\') -ne $Dir })
[Environment]::SetEnvironmentVariable("Path", ($entries -join ';'), "User")
