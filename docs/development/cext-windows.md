# Windows x64 向け CEXT SDK の配布

配布単位は `cext.exe` と同じ階層に `toolchain` がある SDK フォルダーです。
作成済みの ZIP を使う場合は「インストーラーに組み込む」から始めてください。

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

## インストーラーに組み込む

1. ZIP を空のフォルダーに展開します。`cext.exe`、`toolchain`、`Cargo.toml`、`*.rs`、
   `crates`、`examples`、`docs`、`readme.md`、`license` の配置を維持します。
   SDK には Rust コンパイラーや Visual Studio を含めません。
2. Inno Setup の Script Wizard なら、アプリ名を `mochiOS CEXT SDK`、対象を x64 とし、
   ユーザー単位の導入を選びます。管理者権限は不要です。
   [PrivilegesRequired](https://jrsoftware.org/ishelp/topic_setup_privilegesrequired.htm) は `lowest`、
   配置先は `{localappdata}\Programs\mochiOS\CEXT` を推奨します。
3. [Files](https://jrsoftware.org/ishelp/topic_filessection.htm) で展開先の中身全体を
   `{app}` に再帰コピーします。`{app}\cext.exe` と `{app}\toolchain` が並ぶことを確認します。
   CLI のため、デスクトップショートカットや完了時の引数なし起動は不要です。
4. PATH に追加する場合は、ユーザーの PATH に `{app}` を重複なく加えます。
   アンインストール時に除去するのは今回追加した項目だけです。
   [ChangesEnvironment](https://jrsoftware.org/ishelp/topic_setup_changesenvironment.htm) は
   環境変数の変更を通知します。PATH の編集自体は別途必要です。
5. 更新時もインストール先を固定します。`cext new` が生成したプロジェクトは SDK の
   `crates/cext-sdk` を参照します。ユーザーのプロジェクトや共有の Rust 環境は削除対象から外します。

## 導入後の確認

新しい PowerShell を開き、実際のインストール先で確認します。
`test` と `build` には、指定版の Rust、`rust-src`、MSVC と Windows SDK が必要です。
`check`、`index`、`package` は Rust のセットアップ前でも実行できます。

```powershell
$sdk = "$env:LOCALAPPDATA\Programs\mochiOS\CEXT"
& "$sdk\cext.exe" --version
$channel = (Get-Content "$sdk\toolchain" -Raw).Trim()
rustup toolchain install $channel --profile minimal --component rust-src
.\scripts\tests\cext\sdk.ps1 -Sdk $sdk
```

最後のコマンドはソースツリーにある検証用スクリプトです。配布先では
[SDK の導入手順](../../cexts/readme.md) に沿って新規プロジェクトで動作確認できます。
ホスト試験だけでは mochiOS 上の起動とデバイス動作は確認できません。
