# mochiOS SDK Installer

Windows x64 用の NSIS インストーラーです。ビルド時に検出した SDK を選択画面に表示します。
インストールにネットワーク接続は不要です。

## ビルド

Windows に NSIS 3.13、Windows PowerShell 5.1、.NET Framework 4.x と GNU Make を用意します。
`installer/windows/packages/` に、信頼できる配布用 SDK フォルダーまたは ZIP を 1 SDK につき 1 つ置きます。
[CEXT SDK の書き出し方](../../docs/development/cext-windows.md) も参照してください。

```sh
make -C installer/windows list
make -C installer/windows test
make -C installer/windows
```

出力は `out/mochiOS-SDK-Setup-x64.exe` です。入力と出力は Git 管理外です。
`SDK_DIR`、`OUT`、`MAKENSIS` で入力先、出力先、コンパイラーを指定できます。
WSL 上の GNU Make からも Windows の PowerShell と NSIS を実行できます。
Windows で Make を使わない場合はこのディレクトリで `.\build.ps1` を実行します。

## SDK を追加する

CEXT は `cext.exe`、`toolchain` と SDK クレートから識別します。
ほかの SDK はルートの `sdk.json` にホストと配布情報を記載します。

```json
{
  "id": "shared",
  "name": "mochiOS Shared SDK",
  "version": "27.0-dp.1-shared.12",
  "host": "x86_64-pc-windows-msvc",
  "bin": "bin"
}
```

`host` は開発機の OS です。ビルド対象の `target` とは別に判定します。
Shared SDK の既存形式では `version` に `shared` があれば `id` と `name` は省略できます。
`bin` はコマンドのある直下のディレクトリ名です。既定は `bin`、ルートなら `.` を指定します。
Windows x64 の実行ファイルが必要です。Linux 版は掲載しません。同一 ID の重複はエラーになります。

## 導入と削除

管理者権限で `%ProgramFiles%\mochiOS\SDK\<id>` に配置し、コマンドのディレクトリをシステム PATH に追加します。
新しいターミナルを開いてください。再実行すると選択した SDK だけを更新し、選択外の既存 SDK は保持します。
サイレント導入では `/S /SDK=cext` のように ID を指定できます。複数ならカンマで区切ります。

「インストールされているアプリ」の mochiOS SDK からまとめて削除できます。
各 SDK の `.mochi-sdk` に記録したファイルと追加した PATH 項目を削除します。
`make test` は一時フォルダーと HKCU の専用テストキーを使用し、実際のシステム PATH を変更しません。
