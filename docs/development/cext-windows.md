# Windows x64 向け CEXT SDK の配布

配布単位は `cext.exe` と同じ階層に `toolchain` がある SDK フォルダーです。
作成済みの ZIP を使う場合は「NSIS で配布する」から始めてください。

## ソースから書き出す

Windows x64 で Rustup の MSVC 環境と Visual Studio Build Tools の「C++ によるデスクトップ開発」
（MSVC x64 と Windows SDK）を用意します。WSL は使いません。
mochiOS のワークスペースで、`cexts`、`core/crates/abi` と
`KERNEL_RUST_TOOLCHAIN` を設定した `.config` が必要です。

PowerShell でワークスペースのルートから実行します。書き出し先は毎回新しくします。
Cargo の初回実行にはインターネット接続または依存クレートのキャッシュが必要です。

```powershell
$sdk = Join-Path $env:TEMP ("cext-sdk-" + [guid]::NewGuid())
$pin = (Select-String -Path .config -Pattern '^KERNEL_RUST_TOOLCHAIN=' | Select-Object -Last 1).Line
if (!$pin) { throw "KERNEL_RUST_TOOLCHAIN is missing" }
$channel = $pin.Split('=', 2)[1].Trim('"')
rustup toolchain install $channel --profile minimal --component rust-src
if ($LASTEXITCODE) { throw "Rust installation failed" }
cargo "+$channel" run --release --manifest-path cexts/Cargo.toml -p cext-cli -- export $sdk
if ($LASTEXITCODE) { throw "CEXT export failed" }
.\scripts\tests\cext\sdk.ps1 -Sdk $sdk
Compress-Archive -Path "$sdk\*" -DestinationPath "$sdk.zip"
```

## NSIS で配布する

[Windows インストーラー](../../installer/windows/readme.md) に ZIP を渡します。
同じ CEXT SDK の展開済みフォルダーと ZIP を両方置かないでください。

```powershell
New-Item -ItemType Directory -Force installer/windows/packages | Out-Null
Copy-Item "$sdk.zip" installer/windows/packages/cext.zip
make -C installer/windows list
make -C installer/windows
```

生成された `installer/windows/out/mochiOS-SDK-Setup-x64.exe` を開き、
CEXT SDK を選択します。管理者権限が必要です。
他の SDK と併用できます。Rust と Visual Studio Build Tools は別途用意します。

## 導入後の確認

新しい PowerShell で `cext --version` を実行します。
次の試験はソースツリーのルートから実行します。

```powershell
$sdk = "$env:ProgramFiles\mochiOS\SDK\cext"
$channel = (Get-Content "$sdk\toolchain" -Raw).Trim()
rustup toolchain install $channel --profile minimal --component rust-src
.\scripts\tests\cext\sdk.ps1 -Sdk $sdk
```

配布先では [SDK の導入手順](../../cexts/readme.md) に従って新規プロジェクトで動作確認できます。
ホスト試験だけでは mochiOS 上の起動とデバイス動作は確認できません。
