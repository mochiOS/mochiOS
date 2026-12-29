# ホスト試験の検査項目と準備

配布用の `out/artifacts/disk.img` とステージ済みパッケージを用意します。
通常は無視されるイメージ依存の2件も最後に明示実行します。

| 試験 | 検査対象 |
|---|---|
| `mnu-abi` | 起動媒体の操作番号、識別応答、制御フレームとネイティブキューの符号化 |
| `mochios-boot-storage` | System・Data の操作変換と範囲制限、カタログと管理端点の権限分離 |
| `boot_logger_native` | 初回loggerへの引数、端点作成、宣言読取り、生成、待機、短い返信 |
| `inherited_export_native` | 起動引数を作るサービスの処理とmnuの実際のハンドル表、委譲、子への登録、参照回収 |
| `boot_data` | 実際のext4で初回flush失敗、読取り専用への移行、領域外読取り、参照回収後の再マウント |
| `namespace_failure_stops_before_any_dependent_child` | filesystem、POSIX、driversの生成失敗と各READY・HELLO失敗で後続を起動しないこと |

| 起動時の送信先 | 起動媒体の継承キー | 権限 |
|---|---|---|
| capability、service-manager | SYSTEM、DATA、REGISTRATION、CATALOG、UPDATE | SEND、TRANSFER |
| filesystem | SYSTEM、DATA、CATALOG | SEND |
| drivers | REGISTRATION | SEND |
| update | UPDATE | SEND |
| logger、signature、package、POSIX | なし | なし |

継承試験はcore→capability、capability→service-manager、service-managerから
filesystem、drivers、updateへの5経路を独立に実行します。各経路で正常系と
子生成失敗、合計15か所で欠落・TRANSFER不足・子側の登録衝突を確認します。
最初の子がDataを保持したまま、親による再発行と子による再委譲を拒否し、
子の終了後に参照数が戻ることを確認します。POSIXにはファイルシステム制御用と
起動プロセス用の2件だけを許可します。
さらに中継中の別名参照6件と、末端でのSystemとDataの欠落・重複・世代違い・
オープン失敗を確認します。ホストではIPCや生成の境界に試験用の応答を使います。

`domain_transfer` はIPCの相手を模擬し、実装本体でフレームを組み立てます。
256 KiB の要求を 64 回に分割し、制限を縮めた場合や途中で応答が失われた
場合の確定バイト数も検査します。プロセス生成時の失敗は
`spawn_preparation_native` で段階ごとに注入します。

sdk.sh は一時ディレクトリに SDK を書き出し、jq で MDP の配布一覧と照合します。
独立プロジェクトとサンプル 2 件をオフラインでビルドし、重複と空の起動索引を拒否します。
事前に [SDK の前提ツール](../../../../cexts/readme.md) と Cargo キャッシュを用意します。
