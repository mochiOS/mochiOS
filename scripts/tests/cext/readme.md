# CEXT V1 起動転送の受入試験

ワークスペースのルートで実行します。通常の配布イメージには
`virtqueue.cext` を組み込みます。テスト用の echo、readonly と初期プロセスの
`cext-acceptance` 機能は配布対象外です。

## Windows x64

PowerShell で `./cexts/installer/windows/sdk.ps1 -Sdk C:\work\sdk` を実行します。
導入済み SDK を使い、作業用の一時ディレクトリで作成、障害注入、ビルド、索引生成と再パッケージを確認します。
[配布用 SDK の作成手順](../../../cexts/installer/windows/sdk.md) も参照してください。

## Linux

`sdk.sh` は配布用 SDK だけを使い、テンプレートと両サンプルの `cext test`、
障害注入、該当件数ゼロと失敗時の終了ステータス、本番ビルドへのテスト混入防止を確認します。
[テストの書き方と障害の一覧](../../../cexts/docs/guide.md#ホストでのテスト) を参照してください。

```sh
bash scripts/tests/cext/host.sh
bash scripts/tests/cext/sdk.sh
```

- [ホスト試験の検査項目と準備](docs/host.md)
- [起動構成とスロット別の受入試験](docs/boot.md)
