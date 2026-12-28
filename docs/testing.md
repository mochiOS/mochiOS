# mochiOS の統合テスト

`mmake test` は対象のOSイメージをKVMで起動し、ゲスト内で登録済みの必須試験を実行します。
`mmake host-test` はVMを起動せず、ホストで共通ライブラリ・プロトコル・認可処理などを確認する簡易版です。
リリース前の品質確認には、対象成果物と対応するKVM試験結果を使用します。

## 実行方法

ゲスト試験の結果をシリアルへ送るには `kernel.debug` が必要です。
通常の開発イメージで Terminal から起動した `os-test` にこの権限がない場合、
結果の送信時に `SysError { raw: -262138 }`（AccessDenied）が表示され、ホスト側はタイムアウトします。
その場合は下記の「開発用イメージの自動起動試験」を使ってください。
通常のシェルへの権限追加は不要です。自動起動での合格は製品イメージの合格を意味しません。

```sh
mmake host-test
mmake test
```

詳細な標準出力も表示する場合は `mmake -v host-test` / `mmake -v test` を使います。
Python 3.11以降と、Rust/Cargoの開発環境が必要です。依存crateは通常の開発環境準備で
取得しておきます。ホスト試験のCargo実行はofflineです。
KVM試験には `/dev/kvm`、QEMU、OVMF、VirGLを使用できるDRMデバイスとデスクトップ環境が必要です。
KVMや描画環境が利用できない場合はエラーになり、TCGや描画無効への自動切り替えは行いません。
画面を表示しないホストでは、OpenGLを利用できる環境で次のように実行します。

```sh
MOCHIOS_TEST_DISPLAY=egl-headless mmake test
```

標準のKVM試験は起動ディスクに加え、読み取り専用の空の仮想ディスク（33 MiB、論理セクター4 KiB）を接続します。
`storage.inventory` はこのディスクの容量と読み取り専用状態、起動側のマウントを確認します。
追加ディスクへの読み書きやマウントは試験範囲に含みません。
通常の1台構成での `os-test RUN_ID` はこの試験を除き、KVMの `os-test --kvm RUN_ID` と
自動起動試験はカタログに従って実行します。

既定のUEFI環境は開発用鍵が登録されたOVMFです。別の署名環境を確認する場合は
`MOCHIOS_TEST_OVMF_CODE` と `MOCHIOS_TEST_OVMF_VARS` で対象ファームウェアと登録済み変数ファイルを指定します。
変数ファイルとOSディスクは実行ごとにコピー／overlayを作成するため、入力成果物は書き換えません。

既存の配布候補をビルドし直さず確認する場合は、同じ実行器に対象を渡します。

```sh
python3 scripts/test.py kvm --image /absolute/path/to/disk.img
python3 scripts/test.py host --list
python3 scripts/test.py kvm --list
```

### 開発用イメージの自動起動試験

デスクトップのランチャーを介さずにゲスト試験を実行する場合は、開発用構成で
`USER_AUTORUN_OS_TEST=y` を選び、次のコマンドを実行します。

```sh
MOCHIOS_TEST_AUTORUN=1 MOCHIOS_TEST_DISPLAY=egl-headless mmake -v test
```

KVM、VirGL、EGL と、Data パーティションの処理に使う sfdisk、debugfs が必要です。
テスト計画は起動ごとにディスクの作業コピーへ書き込みます。元のイメージは変更しません。
Terminal の画面とシリアル上のゲスト試験開始を待ちます。ランチャーのキーボード操作はこの経路の検査対象外です。
製品構成では使えません。試験後は元の設定に戻し、`mmake image` で通常イメージを再生成します。

## 登録と共通ライブラリ

試験一覧は [`tests/catalog.toml`](../tests/catalog.toml) に置きます。ホスト試験はコマンドと制限時間、
ゲスト試験は必須IDと制限時間を登録します。ゲストが返す一覧はホストの登録内容と完全一致する必要があります。
古いゲストバイナリや試験の削除によって、実行件数が減ったまま成功することを防ぎます。

[`scripts/testing/`](../scripts/testing/) がプロセスの終了・制限時間・QMP操作・結果検査・集計を共有します。
[`mochios-test-support`](../user/crates/test-support/) はlibtestに依存しないRustの試験ライブラリです。
試験関数は `Result<(), String>` を返し、各ケースを新しい通常プロセスに分離して実行します。
ケースが停止した場合はその子プロセスを終了させ、失敗を報告します。

ゲストの入口は `/system/bin/os-test` です。通常のTerminalとmshから起動し、通常のCapability検査を通ります。
対話入力を必要とせず、ホストが注入した受信箱でパッケージ配布ケースを自動実行する開発用経路は
[package-distribution-autorun](testing/package-distribution-autorun.md) を参照してください。
結果は実行IDを付けたJSONとして、既存のネイティブ診断出力からシリアルへ送ります。
結果送信にネットワーク接続は不要です。通常のログと区別するframeを付け、
全ケース・最終集計・終了値の完了frameが一致するまで成功にしません。
カーネルやサービスに試験専用の権限付与・承認APIは追加しません。

最初のKVM試験群は、ネイティブ実行識別、Handleの権限縮小とIPC転送、ファイルのrename/unlink、
FDのoffset共有、子プロセスの終了値、スレッド、旧起動認可経路の拒否、署名改変の拒否を対象とします。
GUIはデスクトップとTerminalを通した通常起動を確認します。
更新・復旧・全GUI操作・完全なPOSIX互換性は、それぞれの必要なケースを追加して確認します。

## 結果と品質確認

結果は `out/tests/host/<実行ID>/` または `out/tests/kvm/<実行ID>/` に保存します。
`out/tests/host/latest` と `out/tests/kvm/latest` は、それぞれ最後に完了した実行を指します。

- `result.json`：ケースごとの結果、対象commitと作業差分のhash、試験一覧のhash、経過時間。
- `junit.xml`：CIで集計できる結果。
- KVMではイメージのSHA-256、実際のQEMU引数とKVM／DRM確認結果、シリアルログ、ゲストの結果、画面も保存します。

全必須ケースの成功と最終結果の受信を確認した場合だけ終了コード0になります。
`mmake test` は同じ依存グラフ内で `image` を生成してから試験を実行します。
イメージ生成に失敗した場合はmmakeが非0で終了し、KVM試験は開始しません。
ビルド失敗もJSONに保存する必要がある場合は、外側のmmakeを使わず
`python3 scripts/test.py kvm --build` を実行します。
失敗・未実行・タイムアウト・不正な結果・通信切断は非0です。skipを成功に数えません。
イメージが実行中に変わった場合もエラーになります。

`host-test` の成功はKVM試験の代わりにはなりません。品質承認では `mode = kvm` の結果と
承認対象のイメージhashを照合し、登録された試験範囲を確認します。作業中の変更は結果に記録されます。
直近のコマンドの成功も必須です。ビルド失敗後に、以前の `latest` を今回の成功結果として扱いません。
リリースチェックリスト全体の承認は、必要な試験・機種・人による確認を含む各項目と対応付けます。

GUIの見た目・操作感は[GUI品質の内部チェックリスト](checklist/gui-quality-checklist.md)で手動確認します。
ViewKitの部品テストとOS基盤の自動試験を継続し、手動確認で繰り返し再発する操作を自動化の候補へ追加します。
