[CmdletBinding()]
param(
    [string]$SdkDir = $env:SDK_DIR,
    [string]$Out = $env:OUT,
    [string]$MakeNSIS = $env:MAKENSIS,
    [switch]$List,
    [switch]$TestBuild
)

$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.IO.Compression.FileSystem

function Get-LocalPath($Path, $Default) {
    if (!$Path) { $Path = $Default }
    if (![IO.Path]::IsPathRooted($Path)) { $Path = Join-Path $PSScriptRoot $Path }
    [IO.Path]::GetFullPath($Path)
}

function Get-X64Executable($Path) {
    if (!(Test-Path -LiteralPath $Path -PathType Leaf)) { return $false }
    $reader = [IO.BinaryReader]::new([IO.File]::OpenRead($Path))
    try {
        if ($reader.BaseStream.Length -lt 64 -or $reader.ReadUInt16() -ne 0x5a4d) { return $false }
        $reader.BaseStream.Position = 60
        $offset = $reader.ReadUInt32()
        if ($offset + 6 -gt $reader.BaseStream.Length) { return $false }
        $reader.BaseStream.Position = $offset
        return $reader.ReadUInt32() -eq 0x4550 -and $reader.ReadUInt16() -eq 0x8664
    } finally {
        $reader.Dispose()
    }
}

function Read-Sdk($Root) {
    $manifest = Join-Path $Root 'sdk.json'
    if (Test-Path -LiteralPath $manifest -PathType Leaf) {
        $sdk = Get-Content -Raw -Encoding UTF8 -LiteralPath $manifest | ConvertFrom-Json
        if ($sdk.host -notmatch '^(x86_64-(pc-)?windows(-msvc|-gnu)?|windows-x64|windows-x86_64)$') {
            Write-Host "Skipping $Root (host: $($sdk.host))"
            return
        }
        $id = $sdk.id
        $name = $sdk.name
        if (!$id -and $sdk.version -match 'shared') {
            $id = 'shared'
            $name = 'mochiOS Shared SDK'
        }
        if (!$name) { $name = $id }
        $bin = if ($sdk.bin) { $sdk.bin } else { 'bin' }
        $version = $sdk.version
    } elseif ((Test-Path -LiteralPath "$Root\cext.exe") -and (Test-Path -LiteralPath "$Root\toolchain")) {
        $id = 'cext'
        $name = 'CEXT SDK'
        $bin = '.'
        $version = ''
        foreach ($file in 'Cargo.toml', 'crates\cext-sdk\Cargo.toml', 'crates\cext-macros\Cargo.toml', 'v1.rs', 'domain.rs') {
            if (!(Test-Path -LiteralPath "$Root\$file" -PathType Leaf)) { throw "Incomplete CEXT SDK: $file" }
        }
        $line = Select-String -LiteralPath "$Root\crates\cext-sdk\Cargo.toml" -Pattern '^\s*version\s*=\s*"([^"]+)"' | Select-Object -First 1
        if ($line) { $version = $line.Matches[0].Groups[1].Value }
    } else {
        Write-Host "Skipping $Root (no Windows SDK metadata)"
        return
    }

    if ($id -cnotmatch '^[a-z][a-z0-9_-]{0,39}$' -or $id -match '^(con|nul|prn|aux|com[1-9]|lpt[1-9])$' -or
        $name -notmatch '^[\p{L}\p{N} +()._-]{1,64}$' -or $version -notmatch '^[a-z0-9._+-]{1,48}$' -or
        $bin -notmatch '^(\.|[a-z0-9_-]+)$') { throw "Invalid SDK metadata: $Root" }

    if ((Test-Path -LiteralPath "$Root\.mochi-sdk") -or (Test-Path -LiteralPath "$Root\.git")) {
        throw "Expected an exported SDK, not a checkout or installed tree: $Root"
    }
    $commands = Get-ChildItem -LiteralPath "$Root\$bin" -File -Filter '*.exe'
    if (!($commands | Where-Object { Get-X64Executable $_.FullName })) { throw "No Windows x64 command in $Root\$bin" }
    [pscustomobject]@{ Id = $id; Name = $name; Version = $version; Bin = $bin; Root = $Root }
}

$SdkDir = Get-LocalPath $SdkDir 'packages'
$Out = Get-LocalPath $Out 'out'
if (!$MakeNSIS) { $MakeNSIS = Join-Path ${env:ProgramFiles(x86)} 'NSIS\Bin\makensis.exe' }
$work = Join-Path ([IO.Path]::GetTempPath()) ("mochi-sdk-" + [guid]::NewGuid().ToString('N'))
[void][IO.Directory]::CreateDirectory($work)
try {
    if (!(Test-Path -LiteralPath $SdkDir -PathType Container)) {
        throw "Create $SdkDir and add exported SDK directories or ZIPs."
    }
    $packages = foreach ($item in Get-ChildItem -LiteralPath $SdkDir | Sort-Object Name) {
        if ($item.PSIsContainer) {
            $root = $item.FullName
        } elseif ($item.Extension -eq '.zip') {
            $root = Join-Path $work ([guid]::NewGuid().ToString('N'))
            [IO.Compression.ZipFile]::ExtractToDirectory($item.FullName, $root)
            $children = @(Get-ChildItem -LiteralPath $root -Force)
            if ($children.Count -eq 1 -and $children[0].PSIsContainer) { $root = $children[0].FullName }
        } else { continue }
        Read-Sdk $root
    }
    if (!$packages) { throw "No Windows SDKs found in $SdkDir. Add an exported CEXT SDK or a Windows SDK with sdk.json." }
    $packages = @($packages | Sort-Object Id)
    $duplicates = $packages | Group-Object Id | Where-Object Count -gt 1
    if ($duplicates) { throw "Duplicate SDK id: $($duplicates.Name)" }
    $packages | Format-Table Id, Name, Version, Bin | Out-Host
    if ($List) { return }

    [void][IO.Directory]::CreateDirectory("$work\packages")
    $sections = foreach ($sdk in $packages) {
        $dest = Join-Path $work "packages\$($sdk.Id)"
        if (Get-ChildItem -LiteralPath $sdk.Root -Recurse -Force -Attributes ReparsePoint) {
            throw "Extract SDKs without junctions or symbolic links: $($sdk.Root)"
        }
        Copy-Item -LiteralPath $sdk.Root -Destination $dest -Recurse -Force
        '!insertmacro Sdk {0} "{1} {2}"' -f $sdk.Id, $sdk.Name, $sdk.Version
    }
    $sections | Set-Content -Encoding UTF8 -LiteralPath "$work\components.nsh"
    "!define SdkCount $($packages.Count)" | Set-Content -Encoding ASCII -LiteralPath "$work\count.nsh"
    $packages | ForEach-Object { "$($_.Id) $($_.Bin)" } | Set-Content -Encoding ASCII -LiteralPath "$work\catalog.txt"
    Copy-Item -LiteralPath "$PSScriptRoot\setup.nsi" -Destination $work
    $compiler = "$env:WINDIR\Microsoft.NET\Framework64\v4.0.30319\csc.exe"
    $options = if ($TestBuild) { '/define:TEST' }
    & $compiler /nologo /optimize+ /platform:x64 /target:exe $options "/out:$work\store.exe" "$PSScriptRoot\Store.cs"
    if ($LASTEXITCODE) { throw 'Could not build the SDK installation helper' }
    $options = if ($TestBuild) { '/DTEST' }
    & $MakeNSIS /V2 /WX /INPUTCHARSET UTF8 $options "$work\setup.nsi"
    if ($LASTEXITCODE) { throw 'NSIS compilation failed' }
    [void][IO.Directory]::CreateDirectory($Out)
    $file = if ($TestBuild) { 'test-setup.exe' } else { 'mochiOS-SDK-Setup-x64.exe' }
    Copy-Item -LiteralPath "$work\mochiOS-SDK-Setup-x64.exe" -Destination "$Out\$file" -Force
    Write-Host "$Out\$file"
} finally {
    if ([IO.Path]::GetDirectoryName($work) -eq [IO.Path]::GetTempPath().TrimEnd('\') -and
        [IO.Path]::GetFileName($work) -match '^mochi-sdk-[0-9a-f]{32}$') {
        Remove-Item -LiteralPath $work -Force -Recurse
    }
}
