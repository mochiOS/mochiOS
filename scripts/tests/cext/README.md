# CEXT V1 起動転送の受入試験

ワークスペースのルートで実行します。通常の配布イメージには
`virtqueue.cext` を組み込みます。テスト用の echo、readonly と初期プロセスの
`cext-acceptance` 機能は配布対象外です。

## ホスト

`sdk.sh` は配布用 SDK だけを使い、テンプレートと両サンプルの `cext test`、
障害注入、該当件数ゼロと失敗時の終了ステータス、本番ビルドへのテスト混入防止を確認します。
[テストの書き方と障害の一覧](../../../cexts/README.md#ホストでのテスト) を参照してください。

```sh
bash scripts/tests/cext/host.sh
bash scripts/tests/cext/sdk.sh
```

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
事前に [SDK の前提ツール](../../../cexts/README.md) と Cargo キャッシュを用意します。

## ネイティブ x86_64

1. 通常構成のカーネルを一度ビルドします。ELFの依存情報とデバッグシンボルに
   `drivers/virtio-common/native.rs` や `virtqueue::` が含まれないことを確認します。
2. 通常起動には配布イメージのコピーを使います。試験用には起動索引の入力先を
   別に作り、`out/build/os/image/mdp-initfs/extensions/virtqueue.cext` をコピーし、
   `bash scripts/tests/cext/build-echo.sh "$extensions"` で同じディレクトリに
   `echo.cext` を追加します。
3. 試験用の core サービスを mochiOS SDK で `--features cext-acceptance` を付けて
   ビルドします。試験用 initfs と索引を再生成し、通常の署名手順を経て
   同じカーネルで起動します。シリアルの `CEXT block + echo PASS` は
   非ストレージ要求、管理者の競合と交代、Dataの末尾の同一内容での書戻し・同期・再読、Systemの
   256 KiB 読取りとlogger宣言の読取りまで通過したことを示します。
   最初のCOMMITは完了後に結果不明を返し、QUERY で確認します。
   この試験は使い捨てディスクで実行し、system-only-test は無効にします。
4. ゲスト停止後、起動前にログが空だった作業用ディスクを検査します。
   `python3 scripts/tests/cext/check-boot.py disk.img --desktop` はDataを一時ファイルへ
   読み出し、SystemのLBAと起動順を検査します。A/Bでは `--slot A` または
   `--slot B` を付けます。過去の起動ログが残る媒体では今回の起動の証明には使えません。

## AArch64 と保護構成

`bash scripts/tests/cext/arm64.sh` はQEMUのvirtマシンとCortex-A53、GICv2を使います。
試験用のGPT媒体と初期プロセスをビルドし、実行トレースの合否シンボルを検査します。
RAM媒体の書込みは同一起動中のみ有効です。

mBootのテスト環境では `mboot/scripts/test-device-io.sh` の
`protected`、`system`、`nvme-release`、`nvme-pending`、`nvme-stop`、
`nvme-quarantine-stall` を個別に実行します。隔離を確認できないケースでは
停止を期待します。システム全体の起動とサービス順序は別途検査します。

## スロット別の再実行

`images` は同一のビルドから生成した `ab-layout.img`、`ab-slot-b.img`、
`rootfs/system/services` があるディレクトリです。両ディスクのDataは未起動の
状態を使います。新規の出力先を指定し、元のディスクは書き換えません。
x86_64はKVM、開発用OVMF、署名済みの起動イメージを使います。

```sh
bash scripts/tests/cext/native-ab.sh "$images" "$results/native"
# cext-acceptance を有効にし、echo と readonly を両方追加した試験イメージ
CEXT_SDK_TEST=1 bash scripts/tests/cext/native-ab.sh "$sdk_images" "$results/sdk"
bash scripts/tests/cext/protected-ab.sh "$images" "$only_initfs" "$normal_initfs" "$results/protected"
bash scripts/tests/cext/arm64.sh
```

SDK 試験では上記の手順 2 でさらに
`bash cexts/cext build cexts/examples/readonly "$extensions"` を実行します。
標準の block.driver を含む System と組み合わせます。A/B の両方でシリアルの
echo 成功と drivers.log の機器 2 の READY を確認し、デスクトップ公開まで検査します。
A が失敗しても B を実行し、一方でも失敗すれば終了コードは非ゼロです。
`SMP=1` と `BOOT_TIMEOUT=90` で CPU 数と制限時間を個別に指定できます。

保護構成用の2つのinitfsは、それぞれ `system-only-test` 有効・無効のcoreを
`pack-boot-module.pl` で梱包したものです。事前に `mochios-system`、
`block-adapter`、mDriverとファームウェアを用意します。
`MODES="data mdriver only deny"` の部分集合で個別に再実行できます。

| 構成 | AとBでの判定方法 |
|---|---|
| ネイティブ | UEFIが状態から選択した署名付きスロット、Systemの実LBA、Dataに残ったREADY順とデスクトップ起動 |
| Systemのみ | GPTから取得し署名したSystemのLBA・長さと実際の初期読取り |
| System＋Data | 上記に加えて別Data媒体の読取り・書込み・同期、loggerからスロット9までの実行承認 |
| mDriver | 同じSystemの初期読取りと、実行承認後に別の使い捨てテスト媒体で保護デバイスが起動すること |
| 承認拒否 | 初期ページ不一致によりIPMが停止し、mDriver起動・System読取りが起きないこと |
| AArch64 | 状態コピーから選択したRAM媒体の固有の内容・LBA、端点の範囲、同期、再読、永続更新の拒否。従来の2区画も実行 |

保護構成はmBootの署名ポリシーで各System領域を指定します。
試行回数の消費・確定・ロールバックはネイティブの永続ディスクで検査します。
RAM媒体では未確定の試行を拒否します。

### 自動割り当てと分割転送

SDK 試験用の echo と readonly に加え、次の 4 件を同じ起動索引に置きます。
`sdk` は展開した SDK、`work` は空の作業ディレクトリです。

```sh
for slot in 0 1 2 3; do
    "$sdk/cext" new "$work/probe$slot" --slot "$slot"
    "$sdk/cext" build "$work/probe$slot" "$extensions"
done
```

署名後に上記の `CEXT_SDK_TEST=1` で A/B を確認します。固定 4 枠の後に echo と
readonly が割り当てられます。起動 IPC の添付上限を超えるため、2 回目の転送が欠けると
readonly の READY は記録されません。
