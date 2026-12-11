# パッケージ配布の自動実行（os-test autorun）

対話的な Terminal 入力を使わず、ホストがディスクへ注入した MPKG を使って
ゲストの `os-test` に導入・更新・改変拒否・削除を実行させる開発用の経路です。
結果は既存の `MOCHIOS_TEST_JSON` / `MOCHIOS_TEST_FINISH` フレームをシリアルから
解析します（新しいレポート形式はありません）。

## 有効化

`.config` に次を明示します。

```sh
USER_AUTORUN_OS_TEST=y
DEVELOPMENT_SYSTEM_SIGNATURES=y
DEVELOPMENT_DEFAULT_ACCOUNT=y
```

既定値は `USER_AUTORUN_OS_TEST=n` です。実際のイメージ組み立てを行う
`build/mdp/image.py` は、`USER_AUTORUN_OS_TEST=y` のとき上の開発用2項目が無ければ
`Error` で組み立てを失敗させます。製品イメージで誤って有効化されたまま出荷できない
ようにするためです。

有効化すると rootfs へ次を配置します。

| 配置 | 内容 |
| --- | --- |
| `/system/setup/session-startup.json` | 起動時に Terminal を開く宣言的な起動ポリシー |
| `/system/applications/Terminal.app/os-test-autorun.json` | 上記ルールが参照する未導入アプリ一覧（常に未導入なので発火する） |
| `/system/config/os-test-autorun.conf` | 有効化されたことの記録 |
| `/var/config/applications/org.mochios.terminal/users/{testuser,root}/settings.toml` | Terminal の既定プロファイルを `/bin/os-test --autorun` にする |
| `/bin/os-test`、`/bin/pkg` | `/system/bin/*` への symlink（manifest は `/bin` 名前空間を宣言するため） |

同じフラグで `/bin/os-test` と `/system/bin/msh` の manifest にだけ
`kernel.debug`、`package.*`、`net.*` を追加します。これはレポート出力
（`DebugWrite`）と、os-test から `pkg` を子プロセスとして起動するために
必要な開発用の付与です。`capability.service` の判断ロジックは変更しません。
付与は `extend-manifest.py` がステージ用の manifest コピーを作り、通常の
manifest binding / verification を通したうえで行われます。autorun が無効な
ビルドでは manifest も起動設定も一切変わりません。

## ゲストのテストプラン

`os-test --autorun` は `/tmp/test-inbox/plan.conf` を読みます。ホストドライバが
Data パーティションへ注入する `key=value` 形式です（`#` 行と空行は無視）。

```text
run_id=00112233445566778899aabbccddeeff
cases=package.distribution
package_id=org.mochios.hello
payload=/bin/hello
launch_marker=hello from mochiOS
v1=/tmp/test-inbox/org.mochios.hello-1.0.0-x86_64.mpkg
v1_version=1.0.0
v2=/tmp/test-inbox/org.mochios.hello-2.0.0-x86_64.mpkg
v2_version=2.0.0
tampered=/tmp/test-inbox/org.mochios.hello-3.0.0-x86_64-tampered.mpkg
```

`run_id` は32桁の小文字16進、`cases` は `os-test` が持つケースIDのカンマ区切りです。
`package.distribution` は通常のテスト一覧（`os-test RUN_ID`）には含まれず、
`--autorun` または `--case package.distribution` でのみ実行されます。通常の
KVM試験のケース一覧は変わりません。

## ケースの検証内容

| 段階 | 操作 | 成功条件 |
| --- | --- | --- |
| 導入 | `pkg install <v1>` | 終了値0、一覧が v1 で `installed=true`、ペイロードが起動してマーカーを出力 |
| 更新 | `pkg update <v2>` | 終了値0、一覧が v2、ペイロードが起動 |
| 改変拒否 | `pkg update <改変MPKG>` | 終了値5（検証失敗）、一覧は v2 のまま、ペイロードは引き続き起動 |

終了値4は `EXIT_REFUSED`（権限・同意の拒否）であり、改変検出の証拠にはしません。
| 削除 | `pkg remove <package_id>` | 終了値0、一覧から消える、ペイロードが存在しない |

終了値0や「既に導入済み」を改変拒否の成功として扱いません。一覧が JSON として
壊れている場合も「パッケージ無し」とはみなしません。

## ホストドライバ

`tests/package_distribution_kvm.py` は1台の QEMU を起動し、シリアルのフレームを
`scripts/testing/model.py` の `GuestSession` / `SerialReport` で検査します。

```sh
# VM を起動しない計画検査
python3 tests/package_distribution_kvm.py --dry-run --run-id 00112233445566778899aabbccddeeff

# 実VM（Linux/KVM、OVMF、DRM、USER_AUTORUN_OS_TEST=y のイメージ）
python3 tests/package_distribution_kvm.py \
  --image out/images/system/disk.img \
  --v1  /path/org.mochios.hello-1.0.0-x86_64.mpkg \
  --v2  /path/org.mochios.hello-2.0.0-x86_64.mpkg \
  --tampered /path/org.mochios.hello-3.0.0-x86_64-tampered.mpkg
```

`--output`（既定 `out/reports/os-test-package-distribution/`）の下に実行IDごとの
`result.json`、`plan.conf`、`serial.log`、画面を保存します。次の場合だけ
`status=pass` になります。

- 全ケースの `result` が `pass` で、かつ
- 最終の `MOCHIOS_TEST_FINISH` まで受信している（欠けたら失敗）。

タイムアウト、QMP切断、ゲストの異常終了、フレーム不正、実行中にイメージが
変わった場合は失敗として記録し、VM は `finally` で停止・回収します。

## 未確認点（KVM実行時に確認する）

- `os-test` のレポートは既存のネイティブ診断出力（`DebugWrite`）を使い、`kernel.debug`
  を要求する。開発用 manifest 付与でこの Capability を渡す設計だが、実機で frame が
  出ることはまだ確認できていない。frame が出ない場合はドライバがタイムアウトで失敗する
  （成功扱いにはならない）。
- `pkg install/update/remove` の実行許可（同意）が、事前付与だけで通るかは未確認。
  同意表示の自動承認は行わない。
- `/tmp/test-inbox` が起動時に消去されないこと。
- ホスト側 `tests/package_distribution_kvm.py` の実 VM 実行は、完全なシリアル
  フレーム列が得られた時点で初めて `pass` になる。それまでは `error`/`fail` と記録する。
