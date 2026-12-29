# Exercise the real NSIS sections with a disposable install root and a private registry key.
$ErrorActionPreference = 'Stop'
$work = Join-Path ([IO.Path]::GetTempPath()) ("mochi-test-" + [guid]::NewGuid().ToString('N'))
$root = Join-Path $work 'Program Files\mochiOS\SDK'
$packages = Join-Path $work 'packages'
$key = 'Software\mochiOS\SDKInstallerTest'
$hive = [Microsoft.Win32.Registry]::CurrentUser
$previous = $env:MOCHI_SDK_TEST_ROOT
$env:MOCHI_SDK_TEST_ROOT = $root

function Assert-True($Condition, $Message) {
    if (!$Condition) { throw $Message }
}

function Invoke-Setup($Arguments, $Expected = 0) {
    $process = Start-Process "$work\test-setup.exe" -ArgumentList "/S $Arguments" -Wait -PassThru -WindowStyle Hidden
    Assert-True ($process.ExitCode -eq $Expected) "Exit code $($process.ExitCode) for $Arguments"
}

function Get-TestPath {
    $environment.GetValue('Path', $null, [Microsoft.Win32.RegistryValueOptions]::DoNotExpandEnvironmentNames)
}

if ($hive.OpenSubKey($key)) { throw "Test key is already in use: $key" }
try {
    $environment = $hive.CreateSubKey("$key\Environment")
    $original = '%SystemRoot%\System32;' + ('C:\preserve;' * 110) + "$root\shared\bin"
    $environment.SetValue('Path', $original, [Microsoft.Win32.RegistryValueKind]::ExpandString)
    $command = "$env:WINDIR\System32\where.exe"
    foreach ($id in 'shared', 'linux', 'extra') {
        [void][IO.Directory]::CreateDirectory("$packages\$id\bin")
        $hostName = if ($id -eq 'linux') { 'x86_64-linux-gnu-ubuntu24.04' } else { 'x86_64-pc-windows-msvc' }
        $sdk = @{ id = $id; host = $hostName; version = '1.0'; name = "test $id" }
        if ($id -eq 'shared') { $sdk = @{ host = $hostName; version = '27.0-dp.1-shared.12' } }
        $sdk | ConvertTo-Json |
            Set-Content -LiteralPath "$packages\$id\sdk.json" -Encoding UTF8
        Copy-Item $command "$packages\$id\bin\$id.exe"
    }
    & "$PSScriptRoot\build.ps1" -SdkDir $packages -Out $work -TestBuild
    Invoke-Setup '/SDK=linux' 1
    Invoke-Setup '/SDK=extra'
    Assert-True (Test-Path "$root\extra\bin\extra.exe") 'Missing selected SDK'
    Assert-True (!(Test-Path "$root\shared")) 'Installed an unchecked SDK'
    Assert-True ((Get-TestPath) -ceq "$original;$root\extra\bin") 'Lost or truncated PATH'
    # A conflicting unowned file must roll back the whole selection.
    [void][IO.Directory]::CreateDirectory("$root\shared\bin")
    Set-Content "$root\shared\bin\shared.exe" 'unmanaged'
    Invoke-Setup '/SDK=extra,shared' 1
    Assert-True ((Get-Content "$root\shared\bin\shared.exe") -eq 'unmanaged') 'Overwrote an unowned command'
    Assert-True (Test-Path "$root\extra\bin\extra.exe") 'Rollback lost a previously installed SDK'
    Remove-Item -LiteralPath "$root\shared\bin\shared.exe"
    Invoke-Setup '/SDK=extra,shared'
    Assert-True (Test-Path "$root\shared\bin\shared.exe") 'Missing second SDK'
    Assert-True ((Get-TestPath) -ceq "$original;$root\extra\bin") 'Duplicated PATH entry'
    Assert-True ($environment.GetValueKind('Path') -eq 'ExpandString') 'Changed PATH type'
    Assert-True ($null -ne $hive.OpenSubKey("$key\Uninstall")) 'Missing uninstall entry'
    Set-Content -LiteralPath "$root\extra\notes.txt" -Value 'keep'
    $process = Start-Process "$root\Uninstall.exe" -ArgumentList "/S _?=$root" -PassThru -Wait -WindowStyle Hidden
    Assert-True ($process.ExitCode -eq 0) "Uninstaller failed: $($process.ExitCode)"
    Assert-True (!(Test-Path "$root\extra\bin\extra.exe")) 'Executable left behind'
    Assert-True (!(Test-Path "$root\shared")) 'SDK left behind'
    Assert-True (Test-Path "$root\extra\notes.txt") 'Removed unrelated files'
    Assert-True ((Get-TestPath) -ceq $original) 'Failed to restore PATH'
    Assert-True ($null -eq $hive.OpenSubKey("$key\Uninstall")) 'Uninstall entry left behind'
    if ($env:SDK_DIR -and (Test-Path -LiteralPath $env:SDK_DIR)) {
        & "$PSScriptRoot\build.ps1" -SdkDir $env:SDK_DIR -Out $work -TestBuild
        Invoke-Setup ''
        if (Test-Path "$root\cext") {
            & "$root\cext\cext.exe" --version
            Assert-True ($LASTEXITCODE -eq 0) 'The installed CEXT SDK cannot run'
            & "$root\cext\cext.exe" new "$work\sensor"
            Assert-True ($LASTEXITCODE -eq 0 -and (Test-Path "$work\sensor\src\main.rs")) 'Missing CEXT template'
            Assert-True ((Get-TestPath).Split(';') -contains "$root\cext") 'CEXT missing from PATH'
        }
        $process = Start-Process "$root\Uninstall.exe" -ArgumentList "/S _?=$root" -PassThru -Wait -WindowStyle Hidden
        Assert-True ($process.ExitCode -eq 0 -and (Get-TestPath) -ceq $original) 'Package removal failed'
    }
    Write-Host 'PASS SDK selection, host filtering, PATH, upgrade and uninstall'
} finally {
    $env:MOCHI_SDK_TEST_ROOT = $previous
    if ($environment) { $environment.Dispose() }
    $hive.DeleteSubKeyTree($key, $false)
    if ([IO.Path]::GetDirectoryName($work) -eq [IO.Path]::GetTempPath().TrimEnd('\') -and
        [IO.Path]::GetFileName($work) -match '^mochi-test-[0-9a-f]{32}$') {
        Remove-Item -LiteralPath $work -Force -Recurse
    }
}
