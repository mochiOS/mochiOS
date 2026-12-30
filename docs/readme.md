# mochiOS ドキュメント

初めて試す場合は、[ビルドと起動](../readme.md#build)の手順で仮想マシンを起動してください。開発中の OS です。既定の開発用 VM は起動のたびに新しいディスクを使います。作業を残す場合は、先に [VM の種類と保存方法](development/mdp-and-mdev.md#vm-environments)を確認してください。

## デスクトップを使う

- [プロフィール写真を変える、Dock を表示する、通知を確認する、削除したファイルを戻す](desktop.md)
- [Edit の下書きが復元されたときの保存と終了](development/desktop-architecture.md#復元した書類の保存と終了)
- [アプリやファイルを探す](development/desktop-architecture.md#ランチャーのファイル検索)

## アプリを作る

[アプリ開発の始め方](development/readme.md)で、mochiOS 上で C を書く方法と、Linux で GUI アプリを開発する方法を選べます。

| 目的 | 読む資料 |
| --- | --- |
| mochiOS でコンパイルする | [開発者ツールの導入と最初の C プログラム](services/posix-native-development-tools.md) |
| ウインドウを作る | [Counter のサンプル](../tools/devkit/samples/counter/readme.md)・[ViewKit の Rust API](../libraries/viewkit/docs/rust.md) |
| 標準の外観と操作をそろえる | [omochi Interface Design Guidelines](../libraries/viewkit/docs/omochi.md)・[アイコン](../libraries/viewkit/docs/symbols.md) |
| アプリの権限を決める | [アプリマニフェスト](application-manifest.md)・[実行時の同意](services/posix-execution-consent.md) |
| 配布ファイルを作る | [パッケージの考え方](packages.md)・[MPKG 形式](mpkg.md)・[証明書](certificates.md) |
| 導入と更新を試す | [起動時に MPKG を渡す](development/mdp-and-mdev.md#transfer-a-package-at-boot)・[pkg コマンドの作業定義](pkg-cli.md) |

[Terminal でローカルの MPKG を導入・更新・削除する](development/local-mpkg.md)

## OS を開発する

[ワークスペースを用意](../contributing.md)し、[ビルド設定](build-configuration.md)と [MDP・mdev の操作](development/mdp-and-mdev.md)を確認してください。

| 調べたいこと | 入口 |
| --- | --- |
| 起動と復旧 | [起動経路](boot.md)・[OS 更新の現状と移行条件](os-update-design.md) |
| デスクトップの責務と設定の保存先 | [Binder・Settings・各サービスの分担](development/desktop-architecture.md) |
| 実行ファイルの扱い | [起動ポリシー](services/posix-launch-policy.md)・[署名の検証](services/signature.md) |
| ネットワーク | [IPv4 の構成](networking.md)・[DNS](network/dns.md)・[HTTP](network/http.md)・[TLS](network/tls.md) |
| 信頼情報の管理 | [証明書データベース](security/certificate-database.md)・[信頼情報の同期](services/update.md) |
| 障害の調査 | [ローカル診断](services/crash-diagnostics.md)・[診断情報の送信](services/diagnostics-upload.md) |

## 動作を確かめる

[統合テスト](testing.md)ではホスト試験とゲスト試験を区別しています。アプリ配布の検証は[開発用ゲストでの自動実行](testing/package-distribution-autorun.md)と[別のゲストへの配布試験](testing/package-distribution.md)で対象が異なります。後者の実測範囲は[試験結果](testing/package-distribution.md#実測結果)を参照してください。

[Kinako の完成チェックリスト](checklist/mochios-27-kinako-checklist.md)と [GUI 品質チェックリスト](checklist/gui-quality-checklist.md)には開発中の要件も含まれます。未確認の項目は動作保証の対象に含めません。
