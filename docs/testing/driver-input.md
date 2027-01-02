# 入力 VM から input.service までの確認

同じ起動の mBoot シリアル記録、System のサービスログ、操作結果を一組で保存します。機器の接続先、起動媒体との共有の有無、イメージのハッシュを記録します。

1. シリアル記録の `IPM approved input: System RO, Driver RW, DMA excluded` と、対象 Driver の `reported input ready`、`input page queried` を確認します。Ready だけでは Linux が個々の機器を認識したことは確認できません。
2. i8042 を使わない構成でマウスを動かし、ボタンを押して離します。Alt と Space で検索を開き、Alt を離してから Space を押して検索が開いたままか確認します。Esc で閉じます。
3. System の input.service のステータスログで次の行を確認します。

```text
input.service: shared input received key pair, motion and click (ordinary only)
```

この行は共有経路でキーの押下と解放、ポインター移動、ボタンの押下と解放が揃ったときにサービス起動ごとに一度だけ出ます。欠落通知時には途中の記録を破棄し、サービスが補った解放は数えません。複数の入力 VM を統合した場合は個々の機器を識別できません。物理入力や本人の承認を証明する記録には使えません。

切断試験は [mBoot の USB 引き渡し手順](../../mboot/docs/verification.md) に従い、Alt とボタンを押したまま機器を交換します。再接続後に修飾キーやドラッグ状態が残らないことを画面で確認します。仮想機器の試験結果と実機の記録は別々に保存します。
