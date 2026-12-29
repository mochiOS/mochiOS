# 起動構成とスロット別の受入試験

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
