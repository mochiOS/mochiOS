# パッケージ配布 E2E 試験（QEMU/KVM）

2つのゲストを使い、mochiOS上でのアプリのビルド、MPKGの作成・署名、別の新規ゲストへの
導入、起動、更新、改変パッケージの拒否、削除を一通り確認する試験手順です。
実装は次の3ファイルに分かれます。

| ファイル | 役割 |
| --- | --- |
| [`scripts/testing/package_distribution.py`](../../scripts/testing/package_distribution.py) | VMに依存しない段階の状態機械、成功条件、結果形式、単体試験 |
| [`scripts/tests/package-distribution-kvm.py`](../../scripts/tests/package-distribution-kvm.py) | QEMU/QMP、ディスク抽出・注入、ゲスト操作、`--dry-run` |
| [`scripts/testing/mock_release_server.py`](../../scripts/testing/mock_release_server.py) | GitHub Releases互換の模擬配布先（Atom、`.mpkg`、`.sha256`、`release.json`） |

ゲスト A には SDK 導入済みディスクまたは署名済みの開発ツール MPKG が必要です。
[SDK の導入手順](../services/posix-native-development-tools.md)を参照してください。
ゲスト B は別の初期イメージから作ります。ゲスト A のビルド成功や
`--dry-run` だけでは、ゲスト B への配布成功を確認できません。
1台で配布操作を試す経路は [os-test autorun](package-distribution-autorun.md) に記載しています。

## 前提

### ホスト

- Linux（KVM）、`/dev/kvm` を読み書きできること。
- OVMF Secure Boot ファームウェア（`MOCHIOS_TEST_OVMF_CODE` / `MOCHIOS_TEST_OVMF_VARS` で指定可能）。
- virglを利用できるDRM render device。ヘッドレスでは `MOCHIOS_TEST_DISPLAY=egl-headless`。
  既存の [`scripts/testing/kvm.py`](../../scripts/testing/kvm.py) と同じ要件で、KVMやGLが
  使えない場合にTCGや描画無効へ自動的に切り替わることはありません。
- `qemu-system-x86_64`、`qemu-img`、`sfdisk`、`debugfs`、`dd`、`cp`。
- 対話できるホスト端末と、ゲストの画面とキーボードを操作できる環境。
  ヘッドレスでは各ゲストの `vnc.sock` を使用します。
- 一度に起動する VM は1台です。試験先に、ベースディスクの疎な複製、qcow2 オーバーレイ、
  Data パーティションの抽出と検証、証跡のための容量を確保します。

### ゲストイメージ

通常イメージに加え、開発ツールが必要な場合は `mmake development-tools-package` で
生成した `org.mochios.development-tools` MPKG をゲストへ導入します
（[開発ツールの文書](../services/posix-native-development-tools.md)）。
System イメージには `/system/developer` を含めません。

| 導入後の配置 | 用途 |
| --- | --- |
| `/libraries/mochios-sdk/samples/hello/` | ビルドするサンプル（`hello.c`、`build.sh`） |
| `/libraries/mochios-sdk/bin/clang`、`ld`、`msign` | ゲスト内の開発ツール |

SDK 導入済みなら停止済み raw ディスクを `--builder-image` で指定します。省略時は
`--image` が両方のベースです。`--sdk-package` を指定すると、ゲスト A 専用の複製に
MPKG を置き、起動後に `sudo /system/bin/mpk install /tmp/install.mpkg` を実行します。
署名鍵はホストでのみ使用します。ゲスト A の変更はゲスト B に引き継ぎません。

#### SDK をゲスト A に導入する場合の容量と待ち時間

Data には MPKG 本体に加え、展開先と導入処理の一時領域が必要です。
開発ツール 1.0.0（約 155 MiB）の例では、128 MiB の Data に MPKG 本体も入りません。
試験用に既存の設定を控え、次の設定で `mmake image` を実行します。

```ini
IMAGE_DATA_SIZE_MB=1024
IMAGE_DISK_SIZE_MB=2432
```

起動前の空き容量検査は MPKG 本体の転送分だけを確認します。転送後は読み戻した
SHA-256 も照合します。導入後の空き容量や展開の成功はゲストで確認してください。
`--install-timeout` は本人確認の操作時間を含む各コマンドの制限です。
下記の初回設定の例では 1200 秒を確保します。結果の `sdk_install_seconds` は
コマンド入力から終了状態の取得までの実測時間で、本人確認の待ち時間も含みます。
試験後は元の設定に戻して `mmake image` を再実行してください。

#### ゲストの操作

初回設定やログインが必要なら `--interactive-setup` を指定します。ゲストごとにデスクトップが
表示されてからホスト端末で `ready` と入力してください。Terminal は試験側が開きます。
SDK 導入時もゲスト内で本人確認し、msh に戻ったらホスト端末で `ready` と入力します。

`pkg` は同じイメージへ `/system/bin/pkg` として配置されます。`mpack` は現時点で
ホストツールだけです（ゲスト向け成果物はない）。そのためMPKGの作成・署名はホスト側で
`mpack project` と `msign package sign` を使って行い、ゲストAはビルドを担当します。

### 署名identity

試験用fixtureだけを使います。

- `tools/devkit/fixtures/development/developer.cert.b64`（base64。ホストで復号）
- `tools/devkit/fixtures/development/developer.key`
- `tools/devkit/fixtures/development/issuer.pub`（ローカル検証用）

製品のRootや署名鍵は使いません。ゲストBの`package.service` / `signature.service` は
開発イメージに組み込まれた開発用Trust Snapshotで検証します。

## 手順

### ゲストA（ビルド）

1. ベースイメージのqcow2 overlayでゲストAを起動し、デスクトップとTerminalの準備を待つ。
2. Terminal の msh で SDK の bin を PATH に追加し、Clang で `hello.c` をコンパイルする。
   出力名には毎回ランダムな接尾辞を付ける。成功後に `/tmp/hello-<token>` を起動し、終了値0と `hello from mochiOS` の出力を確認する。
   コマンドごとに `echo` と `$?` を使い、実行ごとに異なる識別子付きの結果を Data に記録する。
   ホストは一時停止した VM から結果を読み取る。欠落、不完全な結果、識別子の不一致は成功として扱わない。
   コンパイラの処理中に入力が欠ける場合があるため、出力ファイルの生成を待ってから終了値を取得する。
   ファイルの出現だけでは成功としない。独自コマンドは標準入力を読み取らないものに限る。
3. 抽出前に `/system/bin/sync /tmp/hello-<token>` を実行し、終了値0を確認する。
   このコマンドは指定ファイルを同期する。引数なしで全ボリュームを同期する機能はない。
4. ゲストAをQMPで一時停止し、`qemu-io osdisk "flush"` で書き込みを確定してから
   Dataパーティションを`qemu-img convert -U`で取り出す。
5. `debugfs dump` で `/tmp/hello-<token>` をホストへ取り出し、ゲストAを再開する。
   取り出したファイルはELF64・x86-64・little-endianであること（magic、machine、長さ）に加え、
   e_phoff/e_phentsize/e_phnum と e_shoff/e_shentsize/e_shnum が指す表全体がファイル内に
   収まることをホストで検証する（切り詰めELFを拒否）。
6. ホストで `mpack project` → `msign package sign` → `msign package verify` を実行し、
   続けて `scripts/distribution/mochipkg.py release` で `.sha256` と `release.json` を
   生成する（MPKGの作成経路と配布物の生成器をE2Eでも共通化する）。
7. 同じゲストAで更新用の [hello-update.c](../../tests/hello-update.c) を別の出力先に2回ビルドする。
   ソースは起動前に私有ディスクへ配置し、読み戻して SHA-256 を照合する。各回で起動・同期・ELF 検証を行う。
   更新版は `updated hello from mochiOS` と出力し、旧版と ELF が異なることを要求する。v2.0.0と
   改変候補v2.0.1（正規に署名した後にpayloadを1 byte改変）をホストで作成する。
8. ゲストAを停止・回収してからゲストBを起動する（**VMは同時に1つだけ**）。
   `build-v2` 段階は、取り出したv2 ELFからホスト側で再パッケージし、ゲストBへ注入した
   MPKGとSHA-256が一致すること、および更新版の2回のビルドが一致することを確認する。

### ファイル受け渡し

ゲスト間で共有するFSドライバは使わず、ホスト経由で受け渡します。

- ゲストA → ホスト: 実行中に一時停止し、Dataパーティションを抽出して`debugfs dump`。
  抽出前にゲストで `sync` を実行し、取り出したELFを検証する。
- ホスト → ゲストB: ゲストBの起動**前**にベースイメージを疎なraw複製し、Dataパーティションを
  一度取り出して`debugfs -w`で `/tmp/pkgtest/` へ書き込み、rawディスクへ書き戻す。
  書き戻した Data から3件とも読み出し、元のファイルと SHA-256 が一致した場合だけ、そのrawディスクをbacking fileとしてゲストBのoverlayを作る。

ゲストBのディスクは起動中に変更しないため、この方法が最も単純です。`/tmp` はData上に
ありますが、イメージが起動時に`/tmp`を消去する実装の場合は `--inbox /home/<user>/pkgtest`
などへ変更します（試験側の設定だけで対応できます）。

### ゲストB（導入・起動・更新・拒否・削除）

ゲスト B には本人確認できる管理者が必要です。ホストの対話端末から試験を開始し、
ゲストの Terminal で要求内容を確認して本人確認を行います。各操作で複数回の確認が必要な場合があります。
msh のプロンプトに戻ったらホスト側に `ready` と入力します。パスワードはゲストだけに入力してください。
試験は `|&` で出力を保存し、固有の印と `PIPESTATUS` からコマンドと記録処理の終了値を確認します。

| 段階 | 入力 | 期待結果 |
| --- | --- | --- |
| `install-v1` | `sudo mpk install /tmp/pkgtest/org.mochios.hello-1.0.0-x86_64.mpkg` | 終了値0、`sudo pkg list --json` が1.0.0かつ`installed=true`、`/bin/hello` が存在 |
| `launch-v1` | `/bin/hello` | 終了値0、`hello from mochiOS` を出力 |
| `update-v2` | `sudo mpk update /tmp/pkgtest/org.mochios.hello-2.0.0-x86_64.mpkg` | 終了値0、一覧が2.0.0、`/bin/hello` が起動 |
| `reject-tampered` | `sudo mpk update /tmp/pkgtest/hello-2.0.1-tampered.mpkg` | 終了値5と署名済み内容との不一致を示す出力、一覧は2.0.0のまま、`/bin/hello` は引き続き起動 |
| `remove` | `sudo mpk remove org.mochios.hello` | 終了値0、`sudo pkg list --json` が終了値0で解析可能なJSONを返し一覧から消える、`ls` が非0かつ `No such file or directory` を出力 |
権限不足で導入できなかった場合、改変パッケージの検証に成功したとは判定できません。

`install-v1`、`update-v2`、`reject-tampered` は、ゲスト B の Data から
`--payload-path` のファイルを取り出し、SHA-256 を `installed.sha256` に記録します。
導入直後はゲスト A の v1、更新後と改変版の拒否後は v2 の実行ファイルとの一致が必要です。
出力の欠落、空ファイル、読み取り失敗は不合格です。各回で新しい一時ディレクトリを使います。

改変候補は、正規に署名した2.0.1のpayloadを1 byteだけ反転したものです。manifestの
digestとpayloadが一致しなくなるため、署名検証で拒否される必要があります。同じversionを
再導入して「既に導入済み」で拒否された場合と区別するため、versionを上げています。

試験用manifestの`[[payload]].requires`は空にしています。開発用fixtureのDeveloper
Certificateが許可するCapabilityは`fs.read.all`と`ipc.client`だけで、helloの実行に追加の
Capability要求は不要だからです。Capability解決そのものは別の試験で確認します。

### 使用後の回収

成功・失敗・中断のいずれでも`finally`でQEMUを終了し、overlay、firmware変数コピー、
QMP/VNCソケット、両ゲストのraw複製を削除します。SIGTERMは例外へ変換して`finally`を通し、
さらに`atexit`の非常用回収を登録します。報告書、配布物、ログと画面を証跡として残します。VMや一時
ディスクを残すオプションはありません。

## 各段階の成功条件

段階は `build-v1`、`package-v1`、`install-v1`、`launch-v1`、`build-v2`、`update-v2`、
`reject-tampered`、`remove` の順に固定されています。各段階は開始時に明示的な
チェック（名前・比較種別・期待値）を宣言し、**すべてのチェックに観測値があり、一致した
場合だけ** `pass` になります。

| 段階 | 主なチェック |
| --- | --- |
| `build-v1` | `guest=A`、`build.exit=0`、`program.output` が greeting を含む、`sync.exit=0`、`binary.exists=true` |
| `package-v1` | `mpack.exit=0`、`sign.exit=0`、`verify.exit=0`、`release.exit=0`、`mpkg.sha256` がSHA-256形式、`manifest.version=1.0.0` |
| `install-v1` | `guest=B`、`install.exit=0`、`list.exit=0`、`list.version=1.0.0`、`list.installed=true`、`payload.exists=true` |
| `launch-v1` | `launch.exit=0`、`launch.output` が greeting を含む |
| `build-v2` | `sync.exit=0`、`verify.exit=0`、`manifest.version=2.0.0`、`binary.reproducible=true`、`mpkg.sha256 != v1`、`payload.sha256` がELFのSHA-256と一致、`injected.sha256` が注入済みMPKGと一致 |
| `update-v2` | `update.exit=0`、`list.exit=0`、`list.version=2.0.0`、`list.installed=true`、`launch.exit=0`、`launch.output` が greeting を含む |
| `reject-tampered` | `update.exit=5`、`update.output` が `package contents do not match the signed manifest` を含む、`list.exit=0`、`list.version=2.0.0`、`list.installed=true`、`launch.exit=0`、`launch.output` が greeting を含む |
| `remove` | `remove.exit=0`、`list.exit=0`、`list.absent=true`、`payload.absent=true`、`payload.absent.output` が not-found を含む、`evidence.captured=true` |

`build-v2` のゲストビルドと`sync`は、VMを同時に動かさないためゲストAの1セッションで
`package-v1`直後に実行し、その結果を段階の実測値として記録します。段階自体は、
取り出したv2 ELFからホストで再パッケージしてゲストBへ注入したMPKGとSHA-256を比較し、
manifestのpayload digestとELFのSHA-256も結び付けます。更新版の2回のゲストビルドのELFが一致する
ことは`binary.reproducible`のチェックとして評価し、measurementだけでは済ませません。

`manifest.version` と `mpkg.sha256` は設定値ではなく、生成されたMPKGのヘッダ・tar・
`manifest.toml` をホスト側で読み直して得た値です。

標準サンプルではさらに `build-v2` で `binary.changed=true` を要求します。
`update-v2` と `reject-tampered` では起動したプログラムから更新版固有の文字列を確認します。
`--build-command` を指定した場合は従来どおり同じコマンドの再現性を検証し、
実行ファイルの入れ替えを確認したことにはなりません。

## 失敗時の判定

- チェックの観測値が欠けた場合、または一致しなかった場合はその段階を `fail` とし、以降を
  `skipped` にして試験全体を失敗させる。`skipped` と `not-run` は成功に数えない。
- 段階の順序を飛ばして開始することはできない（状態機械が拒否する）。
- ゲストのpanic、PAGE FAULT、起動失敗、QMP切断、タイムアウトは、その段階の失敗として記録し
  VMを回収する。
- `reject-tampered` は終了値0や「既に導入済み」でも失敗。権限不足（4）は合格としない。終了値が5でも、versionが
  変わったり`/bin/hello`が起動しなければ失敗。
- `pkg list --json` が終了値0でもJSONとして解析できない場合、`remove` は「不在」と
  みなさず失敗する。`ls` は終了値だけでなく、期待する not-found 出力を含むことを確認する。
- 抽出前の`sync`失敗、取り出したELFのmagic・machine・長さの不一致、`release.json`と
  MPKGのversion・SHA-256の不一致も失敗。
- 改変MPKGのSHA-256が元と異なること、およびmanifestのpayload digestと一致しないことを
  ホスト側でも確認して記録する（`artifacts/tampered.json`）。
- 実VM試験では、画面は補助証跡であり合否判定には使わない。合否はコマンド出力と終了値、
  抽出したファイル内容で決める。

## 証跡の保存先と形式

`--output`（既定 `out/reports/package-distribution/`）の下に実行IDごとのディレクトリを作ります。

```text
out/reports/package-distribution/<実行ID>/
  result.json                    # 状態機械の結果（下記）
  junit.xml                      # 段階ごとの testcase
  package-v1.log                 # mpack/msign/mochipkg のコマンドと出力
  prepare-v2.log
  prepare-tampered.log
  artifacts/
    developer.cert               # 復号した開発用証明書（秘密鍵は含めない）
    hello-v1                     # ゲストAがビルドした実行ファイル
    releases/
      v1.0.0/
        org.mochios.hello-1.0.0-x86_64.mpkg
        org.mochios.hello-1.0.0-x86_64.mpkg.sha256
        release.json             # mochipkg.py release が生成
      v2.0.0/
        org.mochios.hello-2.0.0-x86_64.mpkg
        org.mochios.hello-2.0.0-x86_64.mpkg.sha256
        release.json
    hello-2.0.1-tampered.mpkg
    tampered.json                # 改変箇所とSHA-256
    rebuild-v2/releases/v2.0.0/   # build-v2 で再パッケージしたMPKG（SHA照合用）
  guest-a/
    serial.log  qemu.log  vm.json  desktop.png  terminal.png
  guest-b/
    serial.log  qemu.log  vm.json  desktop.png  terminal.png
  guest-b-evidence/              # Dataパーティションから回収したログ
    var_log_services_package.service.log
    var_log_services_signature.service.log
    list-final.json
```

`result.json` の最小形:

```json
{
  "format": 1,
  "test": "package-distribution",
  "mode": "kvm",
  "run_id": "20261210T100328Z-e77d4a5b",
  "status": "fail",
  "seconds": 0,
  "image": {"path": "...", "sha256": "...", "size": 0},
  "commit": "...",
  "source_dirty": true,
  "stages": [
    {
      "id": "build-v1",
      "status": "pass",
      "seconds": 12.3,
      "checks": [
        {"name": "build.exit", "kind": "equals", "expected": 0,
         "actual": 0, "ok": true, "detail": ""}
      ],
      "measurements": {},
      "logs": ["guest-a/serial.log"],
      "detail": "",
      "skip_reason": ""
    }
  ]
}
```

- `status` は全体で `pass` / `fail` / `not-run`。全段階が `pass` のときだけ `pass`。
- 各段階の `status` は `pass` / `fail` / `skipped` / `not-run` / `running`。
- `mode` が `dry-run` の場合の全体 `status` は常に `not-run` で、試験成功を意味しない。
- `commit` は取得できない場合 `null` とし、`git_error` に理由を記録する（失敗扱いにはしない）。

## 実行コマンド

ホスト単体試験（QEMU不要）:

```sh
python3 -m unittest scripts.testing.package_distribution scripts.testing.mock_release_server
```

手順と状態機械のdry-run（QEMUを起動しない。終了値0は「計画が有効」であり、試験成功ではない）:

```sh
python3 scripts/tests/package-distribution-kvm.py --dry-run
# 証跡も保存する場合
python3 scripts/tests/package-distribution-kvm.py --dry-run \
  --output out/reports/package-distribution
```

実VM試験（KVM、OVMF、DRM、イメージ、ホストツールが必要）:

```sh
python3 scripts/tests/package-distribution-kvm.py \
  --image out/images/system/disk.img \
  --builder-image "${BUILDER_IMAGE:?SDK 導入済みディスクのパスを指定}"
```

初回設定から始める場合は、上記の容量設定でビルドしたイメージと署名済みの開発用 MPKG を使います。

```sh
python3 scripts/tests/package-distribution-kvm.py \
  --interactive-setup --timeout 2700 --install-timeout 1200 \
  --sdk-package out/images/system/development-tools/org.mochios.development-tools-1.0.0-x86_64.mpkg
```

主なオプション:

| オプション | 既定値 |
| --- | --- |
| `--build-command` | `/libraries/mochios-sdk/bin/clang -O2 -o /tmp/hello /libraries/mochios-sdk/samples/hello/hello.c` |
| `--binary-path` | `/tmp/hello` |
| `--sync-command` | `/system/bin/sync /tmp/hello`（ビルドと同期の両コマンドは出力パスを独立した引数で指定。実行時に同じ接尾辞を付ける） |
| `--not-found-marker` | `No such file or directory`（削除後の`ls`で期待する出力） |
| `--ls` | `/system/bin/ls` |
| `--inbox` | `/tmp/pkgtest` |
| `--package-id` / `--package-name` | `org.mochios.hello` / `hello` |
| `--version-v1` / `--version-v2` | `1.0.0` / `2.0.0` |
| `--payload-path` | `/bin/hello` |
| `--launch-marker` | `hello from mochiOS` |
| `--release-base-url` | 未指定（指定時は `mochipkg.py release --base-url` へ渡す） |
| `--min-os-version` | `1.0.0`（`mochipkg.py release --min-os-version` へ渡す） |
| `--mpack` / `--msign` | `out/build/os/host-tools/release/{mpack,msign}`（存在する候補を探索） |
| `--certificate` / `--signing-key` / `--root-public-key` | `tools/devkit/fixtures/development/` |
| `--timeout` / `--command-timeout` / `--install-timeout` | 1800 / 600 / 300 秒 |

ホスト試験は [`tests/catalog.toml`](../../tests/catalog.toml) の `package-distribution` に登録しています。
KVM試験はイメージとゲストツールが揃って実際に実行できるようになってから、既存のゲスト試験形式へ
追加します（現在は未登録）。

## 模擬配布サーバー

`pkg` の検索・導入は `https://github.com/<owner>/<repo>/releases.atom` と
`.../releases/download/<tag>/<asset>` を使います。`mock_release_server.py` はこの形の
Atomフィードと `.mpkg`、`.sha256`、`release.json` を返します。

```sh
python3 scripts/testing/mock_release_server.py \
  --release-dir out/reports/package-distribution/<実行ID>/artifacts/releases \
  --port 8080
```

`<release-dir>/<tag>/` に資産を置きます。`<asset>.sha256` がある場合は起動時に実体と照合し、
不一致なら起動しません。`Range: bytes=...`（単一rangeのみ）に対応し、`206` と
`Content-Range` を返すため、2 MiBを超える資産の分割ダウンロードも再現できます。
不正なrangeは `416` と `Content-Range: bytes */<size>` を返します。

**HTTPは本番経路では使えない。** ゲストの`pkg`はHTTPSのみを受け付ける方針であり、
`repositories.conf` の `base-url` を明示してもTLSと証明書検証は`network.service`が行います。
したがって平文HTTPの模擬配布先は、ホスト側のツール試験やダウンロード内容の確認にだけ使い、
ゲストからの導入試験とは分けます。ゲストで試験する場合は、ローカルファイル導入
（本試験の既定経路）を使うか、TLS試験用イメージと証明書を用意します。

TLS試験用の証明書についての調査結果:

- `docs/network/trust-store.md` は、テスト用Web PKI Rootを `test-web-pki` feature
  （`MOCHIOS_NETWORK_TEST_WEB_PKI=1` のテストイメージのみ）で
  `user/crates/tls-client/test-fixtures/test-root.cert.pem` から読み込むと記録している。
- `scripts/tls-http-smoke-server.py` は同じfixtureディレクトリの `server.cert.pem`、
  `server.key.pem`、`untrusted-server.*`、`expired-server.*` を使う。
- このworktreeでは `user` projectがチェックアウトされていない（ディレクトリが空）ため、
  fixtureファイルの実在をここでは確認できなかった。TLSのE2Eには、テスト用Rootを
  有効にしたイメージ、base-urlのホスト名に一致するサーバー証明書、`mock_release_server.py` の
  `--tls-cert/--tls-key` が必要になる。

## 実測結果

2026-12-30 時点。ホスト試験とゲスト内での動作確認を分けて記載します。

| 確認 | 結果 |
| --- | --- |
| `python3 -m unittest scripts.testing.package_distribution scripts.testing.mock_release_server` | 40件成功 |
| `python3 scripts/tests/package-distribution-kvm.py --dry-run` | 終了値0、`status=not-run`、全8段階が`not-run`、未観測の段階が成功にならないことと段階順の到達性を確認 |
| `python3 -m unittest discover -s tests -p test_distribution_builder.py` | 18件成功。古い実行ファイル、未生成、非ゼロ終了、不完全な記録、同期失敗、不正な一覧、既定の応答設定を含む |
| QEMU/KVMでの2ゲストE2E | **8/8 合格**（下記の対話試験） |
| SDK 未導入の負例 | Clang の起動が終了コード127で失敗し、0/8で停止（20261230T043724Z-f2c3ecd6） |

### 実行ファイルを変更した更新試験

試験 ID `20261230T073217Z-e8084094`、8/8 合格。以下の初回設定試験と同じ
KVM 条件で、保護入力による本人確認を含めて 1219 秒。開始時の親は
`fe0dd474` で、この試験の変更を含む作業ツリーを使用した。

| ゲスト B の操作 | `/bin/hello` の出力 |
| --- | --- |
| 1.0.0 を導入 | `hello from mochiOS` |
| 2.0.0 に更新（終了値 0） | `updated hello from mochiOS` |
| 改変版 2.0.1 を拒否（終了値 5） | `updated hello from mochiOS` |
| 削除 | 一覧に登録なし、ファイルなし |

ゲスト A で生成した旧版 ELF の SHA-256 は
`dc9b0a49639d70a2b61798d914247402d42fea74acc28a88f62caf0e03bdca9d`。
更新版は2回とも `3faa7f5c8315f830e4dd46ca4484f689595f9811ec8329400c53fd5436bb2640`。
ローカル配布の検証であり、更新中の電源断は含まない。

### 初回設定からの2ゲスト試験

試験 ID `20261230T070615Z-f06096a2`。標準の `mmake image` で初回設定を有効にし、
ディスク 2432 MiB、Data 1024 MiB を使用した。QEMU 8.2.2 / KVM で各ゲストを
1 GiB、2 CPU で順に起動した。初回設定と Terminal の保護入力は対話操作。
本人確認と操作待ちを含む所要時間は 1234 秒。各導入操作の制限は 600 秒とした。

- A で署名済みの開発ツールを導入（終了値 0）。同じサンプルを2回ビルドし、
  実行結果と ELF の一致を確認。ホストで版を変えて梱包・署名した。
- B で 1.0.0 を導入・起動し、2.0.0 へ更新して再度起動した。
  ペイロードを変更した 2.0.1 は署名済みマニフェストとの不一致で拒否（終了値 5）。
  2.0.0 が一覧に残り、起動も成功した。
- 削除後は一覧から消え、`ls /bin/hello` は `NotFound`（2）を返した。

試験開始時の親は `e8effe27` で、services `d8aa476` と試験コードの作業中の変更を含む。
ローカル配布の試験であり、公開サービス経由の配信や異なる ELF 間の移行は対象外。

### SDK 導入済みゲストでの部分試験

標準の `mmake image` と `mmake run-existing` で起動した 1 GiB の KVM ゲストに
開発者ツール 1.0.0 を導入した。本人確認を終えて Terminal に戻った状態から、
試験ドライバー（`ef00c683`）のビルド・抽出・パッケージ作成処理を呼び出した。
この試験では起動済みの raw ディスクを使用した。ゲスト A の自動起動や
ゲスト B への配布を含む一括実行ではない。

同一の `hello.c` を異なる出力先に2回ビルドした。どちらもコンパイル、実行、ファイル同期の
終了値は 0 で、標準出力は `hello from mochiOS`。抽出した x86-64 ELF はいずれも
2,355,728 バイトで、`cmp` で一致した。以下はホスト側でテスト鍵を使って署名・検証した結果。

| 対象 | SHA-256 |
| --- | --- |
| 両方の ELF | `dc9b0a49639d70a2b61798d914247402d42fea74acc28a88f62caf0e03bdca9d` |
| MPKG 1.0.0 | `4a772a0a9069c70af3becef007e7bf781ac860bd9327803f3e9b61fd3ef356ab` |
| MPKG 2.0.0 | `2649f09ed9c2ea9e4306476e0757b55a065db26d38cd194dbe768de9a393fb58` |

## 統合時の注意点

- `package.service` / `signature.service` のログファイル名。
- 今回のイメージでは起動後も `/tmp/pkgtest` の3件を読み出せた。
- `/system/bin/ls` は `No such file or directory` を出力した。異なる場合は `--not-found-marker` を合わせる。
- `scripts/distribution/mochipkg.py release` のCLI・出力が変わった場合は追従が必要。

## 組み込み pkg の一覧取得

2026-12-30、services の `ccb5bd2` 相当を組み込んだ標準イメージで、下記と同じ条件の新規ゲストを使った。

| Terminal での操作 | 結果 |
| --- | --- |
| `pkg list --json`、`sudo pkg search hello`、`sudo pkg install /tmp/v1.mpkg` | 本人確認に進まず拒否（13） |
| `sudo pkg list --json` で Esc | 拒否（13）。一覧は表示されなかった |
| 同じコマンドで本人確認 | 導入済み一覧を JSON 形式で表示 |
| `sudo /system/bin/pkg list` | 再度本人確認し、通常形式で表示。終了値 0 |
| `sudo mpk install /tmp/v1.mpkg` で導入後、`sudo pkg list` | 本人確認後、一覧に `hello 1.0.0 org.mochios.hello (binary)` が追加された |

### Terminal の出力先による違い

2026-12-30、KVM（1 GiB、2 CPU）の新規ゲストで以下を確認した。msh `c0b963a` と同じ実装を使用。

| 操作 | 実測結果 |
| --- | --- |
| `ls /tmp/absent 2>/tmp/err`、続いて `ls /tmp/missing 2>>/tmp/err` | 最初の終了値は 1。ファイルに NotFound が 2 件 |
| `sudo pkg list --json` | 管理者認証後に JSON を表示、終了値 0 |
| `pkg list --json`、`sudo pkg search hello` | いずれも Permission denied（13） |
| `sudo pkg list --json >/tmp/list` | 認証画面の前に Permission denied（13） |
| `sudo mpk install /tmp/v1.mpkg >/tmp/out 2>/tmp/installerr` | 終了値 1。標準出力は空、標準エラーには sudo の拒否（13）。導入処理には進んでいない |

通常ファイルには filesystem の `open_rights` が WAIT を付与しない。sudo の標準入出力のエクスポートと
仲介側の `Stdio::new` は WAIT を要求する。この制約があるため、ファイルが存在するだけでは
パッケージ操作や一覧取得の成功を判定できない。

### パイプでの保存と認証取り消しの区別

2026-12-30、KVM（1 GiB、2 CPU）の新規ゲストで、coreutils `3decba1` と msh `2d86021` の実装を使用した。
[保存手順](../development/local-mpkg.md#一覧をファイルに保存する) の出力先を試行ごとに分けた。

| 操作 | 結果 |
| --- | --- |
| `os-test --case runtime.child-stdio` | 終了値 0。日本語の引数と標準出力、8,196 バイトのバイナリ入力、ファイルと標準入力の連結順を確認 |
| 管理者認証で Esc | `Permission denied`、各段の終了値は `1 0`。出力先を読んでも一覧は表示されない |
| 管理者認証を完了 | 各段の終了値は `0 0`。保存先を `cat` で読み戻し、導入済みの項目と配列末尾を画面で確認 |

`$?` はいずれも末尾のコマンドの結果だけを返す。自動試験では各段の終了値に加え、一覧を JSON として解析し、
対象 ID とバージョンを照合する必要がある。この手動確認には 2 ゲスト間の一括試験を含めていない。

## Terminal で連続して本人確認する場合

2026-12-30、services `9d6a8fa` の [表示先の維持](../services/posix-execution-consent.md) を
下記と同条件の新規ゲスト（KVM、1 GiB、2 CPU）で確認した。

1. `sudo mpk install /tmp/v1.mpkg` で 1.0.0 を導入し、起動した。
2. `sudo mpk remove org.mochios.hello` のコマンド実行を認証し、続く削除確認で Esc を押した。
   終了値は 1 で、`/bin/hello` は起動できた。
3. 2.0.0 への更新は終了値 0。署名後に変更した 2.0.1 は内容不一致で終了値 5。
   再度起動でき、`sudo pkg list` に 2.0.0 と表示された。
4. 削除をもう一度実行した。コマンドの本人確認に続いて 2.0.0 の削除確認が表示され、
   承認後に再試行なしで終了値 0。`ls /bin/hello` は NotFound（2）。

ホスト試験 `security-and-ipc` では、次の poll より前に確認を要求すると表示先が消える問題を
修正前に再現した。修正後は別の確認要求として同じ端末に届き、前回の応答や
表示前の入力を受け付けない。前回のゲストでの WouldBlock は発生箇所の記録がなく、
同じ原因だったかは確定していない。

## ペイロード不一致の再試験

2026-12-30、user `f34d96f`、services `54df5e8`、coreutils `f4d2363` で下記と同条件の
新規ゲストを起動し、Terminal から次の結果を確認した。

| 操作 | 結果 |
| --- | --- |
| `sudo mpk install /tmp/v1.mpkg` と `sudo mpk update /tmp/v2.mpkg` | ともに終了値 0。各操作後に `/bin/hello` が `hello from mochiOS` を出力 |
| `sudo mpk update /tmp/bad.mpkg` | 2.0.1 を承認後、`mpk: package contents do not match the signed manifest` を表示。直後の `echo $?` は 5 |
| `/bin/hello` と `sudo pkg list` | 起動して終了値 0。一覧は `hello 2.0.0 org.mochios.hello (binary)` |
| `sudo mpk remove org.mochios.hello` | 初回は承認画面の前に WouldBlock（原因未特定）。再実行で 2.0.0 の削除を承認し終了値 0。`ls /bin/hello` は NotFound（2） |

以下の PermissionDenied（13）は修正前の記録。この節は単独の対話試験の記録。2ゲスト試験の結果は「実測結果」を参照。

## 別ゲストでの手動確認

2026-12-30、`mmake -j 2 -v image` で初回設定を有効にした
（`DEVELOPMENT_DEFAULT_ACCOUNT=n`）。標準の試験用 `prepare_guest_disk` で
上記の 1.0.0、2.0.0 と、同じ ELF を使って署名後にペイロードを変更した 2.0.1 を
新規ディスクの Data に配置した。KVM 有効、1 GiB、2 CPU の別ゲストで
ローカルアカウントを作成し、Terminal から本人確認と同意の両画面を操作した。

| 操作 | 確認した結果 |
| --- | --- |
| `sudo /system/bin/mpk install /tmp/v1.mpkg` | 1.0.0 の承認後に `Installation complete.`。実行すると hello from mochiOS |
| `sudo /system/bin/mpk update /tmp/v2.mpkg` | 2.0.0 の承認後に `Update complete.`。同じ出力を確認 |
| `sudo /system/bin/mpk update /tmp/bad.mpkg` | 2.0.1 の承認後に PermissionDenied（13）。再び起動でき、続く削除画面に 2.0.0 と表示 |
| `sudo /system/bin/mpk remove org.mochios.hello` | `Removal complete.`。`ls /bin/hello` は NotFound（2） |

通常の Terminal で `pkg list --json` と `sudo /system/bin/pkg install /tmp/v1.mpkg` は権限不足となった。
この結果は `mpk` での操作記録であり、`pkg` の検証失敗終了値 5 や一覧の取得を含む8段階の合格には数えない。

## Terminal 内での管理者認証（2026-12-30）

標準の `mmake image` から起動した KVM ゲストでの対話試験。2 ゲストの一括試験とは別に記録する。

- Terminal `c7a923a` で `sudo mpk install /tmp/v1.mpkg |& cat >/tmp/install` を実行。
  実行と導入の本人確認後、`PIPESTATUS` は `0 0`。記録は `Installation complete.`、
  `/bin/hello` は `hello from mochiOS` を出力した。
- Terminal `8f09609`、1 GiB で `sudo pkg list --json |& cat >/tmp/list` を実行。
  コマンド直下に認証要求、下端に保護入力の表示が出た。本人確認後に表示が消え、
  保存先に導入済みパッケージの JSON が出力された。
- 左右分割後、右側の `sudo pkg list |& cat >/tmp/cancel` を Ctrl+C で取り消した。
  `PIPESTATUS` は `1 0`。保存先には権限拒否のみが出力された。

## 更新中断からの復旧試験（2026-12-30）

標準の `mmake image` と 1 GiB の KVM を使用。前回の2ゲスト試験で作成した
署名済み Hello 1.0.0 と 2.0.0 を別の新規ゲストで導入・更新しました。
保護された端末で本人確認し、通常更新では終了値 0 と
`updated hello from mochiOS` を確認しました。

- 置換前に試験 VM を強制終了。未同期の Data でサインイン画面まで起動し、
  保護中の Data 全体が起動前とバイト単位で一致しました。
- 別の実行で、実行ファイルの inode が変わった直後に試験 VM を停止して
  Data のコピーを取得。実行ファイルは 2.0.0、検証記録と manifest は 1.0.0 でした。
  停止したコピーに対して `e2fsck -fp` で旧 inode の参照数を 3 から 2 に修正し、
  `e2fsck -fn` に合格した Data を同じ標準イメージの作業コピーに戻して起動しました。
- 起動後に Data を再取得し、実行ファイル、検証記録、manifest の3点を更新前と
  バイト比較して一致を確認。更新記録ディレクトリは空で、再検査も成功しました。
  実行ファイルの SHA-256 は停止時の
  `3faa7f5c8315f830e4dd46ca4484f689595f9811ec8329400c53fd5436bb2640` から
  `dc9b0a49639d70a2b61798d914247402d42fea74acc28a88f62caf0e03bdca9d` に戻りました。

ファイルシステムが rename 中に作る `.mochios-orphan-rename-*` が1件残りました。
所有元を証明できないファイルを名前で削除しないため、パッケージ側の清掃対象には含めません。

同じ署名済みの 1.0.0 と 2.0.0 を使い、1 GiB KVM で確定後の復旧も確認しました。
通常の更新では両版を実行し、終了値 0 と出力の変化を確認しました。

- QEMU を一時停止し、`draft`、`pending`、`committed` が同じ inode を指し、
  旧ファイル3件が残る時点の Data を取得しました。ディスク上での確定記録の存在を
  判定基準とし、同期呼び出しが返った時刻までは特定していません。
- このコピーをオフライン検査後に起動し、復旧の途中でもう一度停止して別のコピーを
  取得しました。旧実行ファイルの inode 解放とディレクトリエントリ削除の間で中断され、
  2つ目のコピーでは `e2fsck -fp` が解放済み inode への参照を除去しました。
  `e2fsck -fn` に合格後、このコピーからも起動しました。
- どちらの起動でも更新記録に有効な項目は残らず、実行ファイル・検証記録・manifest が
  通常更新完了時の 2.0.0 とバイト単位で一致しました。両方とも復旧後の
  `e2fsck -fn` に合格しました。再起動後のアプリ実行と物理媒体の電源断は対象外です。

### 削除の確定前後での復旧（2026-12-30）

services `27dc46a` と同じ実装を標準の `mmake image` でビルドし、
KVM（1 GiB、2 CPU）で上記の署名済み Hello 1.0.0 を導入しました。
Terminal の保護入力で本人確認して起動と出力を確認し、削除を実行しました。
試験 VM を一時停止して、次の2時点の Data を別々に取得しました。

- 実行ファイルの削除を観測し、`pending` があり `committed` がない時点。
  再起動後の実行ファイル、verification.bin、manifest.toml は導入時のコピーと
  バイト単位で一致しました。
- `committed` と退避リンク3件が残った時点。再起動後は3件とも元のパスに存在せず、
  削除状態を維持しました。

両方とも停止したコピーを `e2fsck -fp` と `e2fsck -fn` で検査してから
標準イメージの作業コピーに戻し、起動後に記録ディレクトリが空であることを確認しました。
物理媒体での電源断、復元後のアプリ実行、AppStore 自動更新設定付きの実機削除は対象外です。

### Terminal の管理者入力と通常削除（2026-12-30）

Terminal `fcf35db`、services `27dc46a` の標準イメージを 1 GiB、2 CPU の KVM で起動。
新規アカウントで、管理者ユーザー名の入力中は文字が表示される旨、Enter で次に進むと
パスワードを表示しない旨が、プロンプトと下部の案内に区別して表示されることを確認しました。
sudo とパッケージの承認はそれぞれ正規の保護入力で行いました。

Hello 1.0.0 の導入、実行、削除はいずれも終了値 0、実行結果は `hello from mochiOS`。
削除後の `ls /bin/hello` は終了値 1、`No such file or directory` でした。
先行試験では同じエラー出力を取得したものの、終了値の記録が時間内に作られませんでした。
試験側の判定や制限時間は変更していません。

### 新規インストール中の中断（2026-12-30）

標準の `mmake image` から KVM（1 GiB、2 CPU）で起動し、保護入力で本人確認して
署名済み Hello 1.0.0 を導入。導入と実行は終了値 0、出力は `hello from mochiOS`。
同一の導入中に QEMU を一時停止して Data のコピーを2つ取得しました。
両方とも `/bin/hello` と `new-0` が同じ inode を指していました。

各コピーに対してオフラインで `e2fsck -fp`、`e2fsck -fn` を実行し、
services `6949575` の復旧処理を含む標準イメージで別々に起動しました。
導入時点のビルドと復旧時点のビルドの間で、再同期のエラー処理、復旧ループの分離、
新規ファイルのモード処理を変更しています。

| 取得時の記録 | 再起動後の Data |
| --- | --- |
| draft と pending | 実行ファイル、verification.bin、manifest.toml は全件存在しない |
| 上記と committed | 同じ3件が通常導入時のコピーとバイト単位で一致 |

いずれも復旧用ディレクトリの有効な項目はゼロで、復旧後のコピーの `e2fsck -fn` に合格。
手動のオフライン検査を含む試験であり、物理媒体の修復、Linux rootfs の復旧、
再起動後のアプリ実行は対象外です。元のゲストでは続けて削除が終了値 0 で完了しました。
削除後の `ls` は出力ファイルが生成されましたが、試験の終了値記録を取得できず
タイムアウトしました。通常削除の一括試験成功としては扱いません。

### 新規導入の復旧処理を含む2ゲスト配布試験（2026-12-30）

実行 ID `20261230T111749Z-aa4436a2`。標準の `mmake image` で作成したイメージを使い、
KVM で各ゲストに 1 GiB を割り当て、初回設定から順に起動しました。
試験開始時のルートは `049e27dc`、作業ツリーに変更あり。
イメージの SHA-256 は `73a8217e40f529425fdec72299f5901ef208f85edd0900f3d58387b2e7ce20d6`。
Data 1024 MiB、ディスク 2432 MiB、導入待ち上限 600 秒。本人確認を含む全体で約22分。
結果は 8 段階すべて合格、スキップなし。

- A で開発ツール MPKG を導入し、Hello をビルドして実行。ホストで梱包・署名・検証。
- B で 1.0.0 を導入・起動後、2.0.0 に更新。両版とも実行ファイルは A の生成物と一致。
- 改変した 2.0.1 の更新は終了値 5。2.0.0 の一覧表示、実行ファイルの SHA-256 と
  `updated hello from mochiOS` の出力を再確認。
- 削除は終了値 0。一覧に該当項目がなく、実行ファイルの参照は ENOENT。

この試験はローカル MPKG を使用。ネットワーク配布や導入中の電源断は含みません。
