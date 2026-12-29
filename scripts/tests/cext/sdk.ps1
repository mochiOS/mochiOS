# Exercise an installed or extracted SDK without writing to its install directory.
[CmdletBinding()]
param(
    [Parameter(Mandatory)]
    [string]$Sdk
)

$ErrorActionPreference = 'Stop'
$Sdk = (Resolve-Path -LiteralPath $Sdk).ProviderPath
$command = Join-Path $Sdk 'cext.exe'
$work = Join-Path ([IO.Path]::GetTempPath()) ("CEXT " + [guid]::NewGuid().ToString('N'))

function Invoke-Cext {
    & $command @args
    if ($LASTEXITCODE -ne 0) {
        throw "cext $args failed with exit code $LASTEXITCODE"
    }
}

New-Item -ItemType Directory -Path $work | Out-Null
Push-Location -LiteralPath $work
try {
    $copy = Join-Path $work 'SDK copy'
    Invoke-Cext export $copy
    $names = Get-ChildItem -LiteralPath $copy -Name
    foreach ($name in 'cext.exe', 'toolchain', 'readme.md', 'license') {
        if ($names -cnotcontains $name) { throw "Missing $name" }
    }

    Invoke-Cext new sensor
    Invoke-Cext test sensor
    Invoke-Cext test "$copy\examples\echo" --filter lost_reply
    Invoke-Cext build sensor bundles
    Invoke-Cext check bundles
    Invoke-Cext index bundles --output boot.index
    if ((Get-Item boot.index).Length -eq 0) { throw 'Empty boot index' }

    Invoke-Cext package bundles\sensor.cext\manifest.toml bundles\target\x86_64-unknown-none\release\sensor entry.mcx
    if ((Get-FileHash entry.mcx).Hash -ne (Get-FileHash bundles\sensor.cext\entry.mcx).Hash) {
        throw 'Repacked entry differs from build output'
    }
    Write-Output 'PASS Windows CEXT SDK'
} finally {
    Pop-Location
    $base = [IO.Path]::GetFullPath([IO.Path]::GetTempPath())
    $path = [IO.Path]::GetFullPath($work)
    if ([IO.Path]::GetDirectoryName($path) -eq $base.TrimEnd('\') -and
        [IO.Path]::GetFileName($path) -match '^CEXT [0-9a-f]{32}$') {
        Remove-Item -LiteralPath $path -Recurse -Force
    }
}
