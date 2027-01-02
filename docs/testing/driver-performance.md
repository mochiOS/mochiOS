# Driver VM の性能測定

## 仮想環境で回収できる値

ワークスペースのルートで実行します。汎用 mDriver、System の initfs、AMD-V、KVM が必要です。下記の集計には mBoot の 23308a1 以降の試験手順を使用します。

```sh
set -eo pipefail
mkdir -p out/reports
run=$(mktemp -d out/reports/driver.XXXXXX)
make -C mboot isolated-nvme-pages-test MOCHIOS_INITFS="$PWD/out/images/system/initfs.img" 2>&1 | tee "$run/nvme.log"
python3 scripts/testing/driver_metrics.py "$run/events" "$run/nvme.log"
```

同じ集計コマンドに表示・入力の期限切れ試験の serial.log を渡すと、遮断開始から割り込み停止、DMA 停止、共有解除までの累積時間を ms で取得できます。各値の和は取りません。

| event | 計測区間 |
| --- | --- |
| shutdown | 遮断開始から各段階の終了までの累積時間。表示・入力の共有解除までの値は shared_ms |
| expiry | 期限超過の検出、DMA 停止、共有解除の各区間。elapsed_ms はこの3区間の合計 |
| denied | 更新拒否後の DMA 停止と共有解除。期限超過の検出時間は含まない |
| last_review | 最後の再検査で IPM を実行した区間の合計、最長、最後の値。単位は ms |

NVMe の期限切れと VM 障害では、shutdown の irq_ms は割り込みとバスマスターの停止まで、dma_ms は IOMMU の解除までの累積時間です。nvme_drivers はこの時点で遮断した PCI 要求元と Driver 番号の対応です。先に自主返却した機器は含めません。複数台をまとめて停止した場合の所要時間はグループ全体の値です。

NVMe は表示・入力用の共有ページを持ちません。生の shared カウンターは保持し、DMA 遮断から後続の処理の記録点までを post_dma_ms として分けます。VM 障害時にはリセット待ちを含む場合があります。期限切れではリセット前に記録するため、両者の post_dma_ms をリセット性能の比較には使えません。自主返却や通常完了の所要時間はこの記録からは求められません。

last_review は直前の cutoff に記録された TSC 周波数を使います。
周波数が不明なときは生のカウンター値だけを残し、換算値は null にします。
period は割り込みタイマーの設定値です。この行だけでは再検査全体の経過時間や全更新の分布は求められません。
shutdown と expiry は一部の区間が重なるため、両者を加算しないでください。

NVMe の elapsed_ms は Driver の記録区間全体です。個々の I/O 待ち時間や CPU 時間には使えません。exits は VMEXIT の回数、eoi は割り込み処理完了の通知回数です。実際に届いた割り込みの回数は別に採取します。失敗した試験のログからも記録を抽出できるため、試験の合否は終了コードで確認してください。

mBoot 031e409 以降の試験ログにある irq_remaps は QEMU の AMD-Vi が変換した割り込みの回数です。requester は PCI 要求元の16進表記、admin は管理キュー、io は入出力キューです。起動時の割り当て記録から Driver を特定します。初期化時の割り込みも含むため、読み取り1回あたりの回数や実機の割り込み数には換算できません。シリアル出力だけの場合はこの項目を省きます。変換記録がある場合は両キュー、割り当て、VMEXIT、試験完了のいずれかが欠けると集計を中止します。

## 表示・入力の再認可

[専用 RAM と機器の停止](../../mboot/docs/verification.md#専用-ram-と機器の停止) に従って環境変数を設定し、ワークスペースのルートで実行します。試行ごとに出力先を分けます。

```sh
set -eo pipefail
mkdir -p out/reports
export EA_EVIDENCE_DIR=$(mktemp -d out/reports/renewal.XXXXXX)
export EA_EVIDENCE_DIR="$PWD/$EA_EVIDENCE_DIR"
make -C mboot system-window-timeout-test 2>&1 | tee "$EA_EVIDENCE_DIR/build.log"
python3 scripts/testing/driver_metrics.py "$EA_EVIDENCE_DIR/metrics" "$EA_EVIDENCE_DIR"/system-window-timeout.*/serial.log
```

30 秒の署名期限内に成功した更新を初回から記録します。ウォームアップはありません。
`renewals` の `elapsed` は mBoot が申請の準備を始める直前から、IPM の応答と機器・共有範囲の再照合を経て、延長を判定する時点までの TSC tick 数です。
`ipm` はこのうち IPM の実行に割り当てた区間の合計です。VM 出入りの時間を含み、IPM 内の CPU 時間とは異なります。拒否・応答期限切れの申請は成功件数に含めません。

隔離確認後に標本と周波数を出力します。`accepted` は成功件数、`saved` は記録件数です。32 件を超えると先頭 32 件だけを保存し、`complete` は false、分位点は null になります。全件が揃うと `elapsed_p50_ms`、`elapsed_p99_ms` と対応する `ipm_*` を最近順位法で算出します。標本が 5 件なら p99 は最大値です。実機での長期分布には使えません。試験の合否、環境、ハッシュはそれぞれ `result`、`environment`、`sha256` で確認してください。

## 実機比較

同じホストと物理機器で native と driver-vm を交互に実行します。比較する構成ごとに CPU 固定、キュー数、キュー深度、I/O サイズ、アクセス範囲、読み書き比率、キャッシュ条件を揃えます。初期計画はウォームアップ 10 秒、測定 60 秒、各 10 試行です。対応しない構成は理由を記録して集計から外します。通常 I/O、再認可、失効は別々のファイルにします。

各モードの JSON は以下の項目を持ちます。集計器は計測済みの値を読み込みます。実機用の負荷生成やカウンター収集は含みません。

| キー | 値 |
| --- | --- |
| mode | native または driver-vm |
| phase | io、renewal、revocation のいずれか |
| conditions | machine、device、firmware、kernel、workload、affinity、cpus、queues、depth、block_bytes、warmup_s、duration_s、trials。機器は同じ個体を識別できる値、workload は範囲とキャッシュ条件を含む設定の識別子。比較する両側で完全一致が必要 |
| status | 測定済みは measured（省略可）。構成が未対応なら unsupported とし、reason に理由を記載して samples を省略。測定失敗には使わない |
| unavailable | 欠測したカウンター名をキー、理由を値とするオブジェクト。例 `{"vmexits":"通常の Linux では対象外"}` |
| samples | ウォームアップを除いた試行ごとのオブジェクトの配列 |
| samples 内の latency_ns | io と renewal は完了した各操作の遅延の配列。io では固定サイズの完了1件につき1要素 |
| elapsed_ns | io の試行の実測経過時間 |
| revocation_ns | revocation で遮断開始から共有解除までの時間。各試行で1回測定 |
| cpu_ns、peak_rss_bytes、vmexits、interrupts、copied_bytes | 同じ対象範囲で測った試行単位のカウンター。取得不能は null とし、unavailable に理由を残す |

```sh
python3 scripts/testing/driver_metrics.py "$run/compare" native.json driver-vm.json
python3 -B scripts/tests/driver-metrics-test.py
```

machine から affinity までは空白だけでない文字列、cpus から trials までは正の整数で指定します。io の各試行ではウォームアップ終了後に duration_s 秒以上測定してください。指定時間に満たない試行がある場合は集計を中止します。

新しい出力先に原本と SHA-256、summary.json を残します。既存ディレクトリには書き込みません。operations は全試行の操作件数です。失効試験では試行数と一致します。処理量は B/s、試行ごとのカウンターと処理量は試行間の中央値、操作遅延は全試行をまとめた最近順位法の p50 と p99 です。vm_over_native は Driver VM の値を native の値で割った比です。分母がゼロの場合や欠測がある場合は null です。

失効試験では各試行の `revocation_ns` から p50 と p99 を計算します。従来の集計値 `revocation_ns` も中央値として残します。全試行を通して一度でも欠測したカウンターは集計値と比率を null にし、`unavailable` に理由を要求します。実測値 0 は欠測に含みません。旧形式で理由が不足する場合は、原本を保存したまま別のファイルに理由を補ってください。

片側が未対応の場合は、測定できた側の集計だけを残し、unsupported に対象と理由を記録します。vm_over_native は null になります。
