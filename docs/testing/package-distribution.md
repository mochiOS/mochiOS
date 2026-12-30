# パッケージ配布 E2E 試験（QEMU/KVM）

2つのゲストを使い、mochiOS上でのアプリのビルド、MPKGの作成・署名、別の新規ゲストへの
導入、起動、更新、改変パッケージの拒否、削除を一通り確認する試験手順です。
実装は次の3ファイルに分かれます。

| ファイル | 役割 |
| --- | --- |
| [`scripts/testing/package_distribution.py`](../../scripts/testing/package_distribution.py) | VMに依存しない段階の状態機械、成功条件、結果形式、単体試験 |
| [`scripts/tests/package-distribution-kvm.py`](../../scripts/tests/package-distribution-kvm.py) | QEMU/QMP、ディスク抽出・注入、ゲスト操作、`--dry-run` |
| [`scripts/testing/mock_release_server.py`](../../scripts/testing/mock_release_server.py) | GitHub Releases互換の模擬配布先（Atom、`.mpkg`、`.sha256`、`release.json`） |

**2台を通した試験は未検証です。** 標準イメージに SDK と Bash はありません。
このドライバはゲスト A で SDK を導入せず、既定で Bash 用の `build.sh` を起動します。
標準の Terminal で動作確認したい場合は、先に
[SDK の導入と C の実行](../services/posix-native-development-tools.md)を参照してください。
手動でのビルド成功や `--dry-run` だけでは、ゲスト B への配布成功を確認できません。
導入済みパッケージの更新などを1台で試す経路は
[os-test autorun](package-distribution-autorun.md)に記載しています。

## 前提

### ホスト

- Linux（KVM）、`/dev/kvm` を読み書きできること。
- OVMF Secure Boot ファームウェア（`MOCHIOS_TEST_OVMF_CODE` / `MOCHIOS_TEST_OVMF_VARS` で指定可能）。
- virglを利用できるDRM render device。ヘッドレスでは `MOCHIOS_TEST_DISPLAY=egl-headless`。
  既存の [`scripts/testing/kvm.py`](../../scripts/testing/kvm.py) と同じ要件で、KVMやGLが
  使えない場合にTCGや描画無効へ自動的に切り替わることはありません。
- `qemu-system-x86_64`、`qemu-img`、`sfdisk`、`debugfs`、`dd`、`cp`。
- 十分な空き容量。ベースイメージの疎な複製（ゲストB用）と、同時に1つのqcow2 overlay
  （VMは順に起動する）を置けること。`cp --reflink=auto` が効くファイルシステムでは
  小さくなります。

### ゲストイメージ

通常イメージに加え、開発ツールが必要な場合は `mmake development-tools-package` で
生成した `org.mochios.development-tools` MPKG をゲストへ導入します
（[開発ツールの文書](../services/posix-native-development-tools.md)）。
System イメージには `/system/developer` を含めません。

| 導入後の配置 | 用途 |
| --- | --- |
| `/libraries/mochios-sdk/samples/hello/` | ビルドするサンプル（`hello.c`、`build.sh`） |
| `/libraries/mochios-sdk/bin/clang`、`ld`、`msign` | ゲスト内の開発ツール |
| （パッケージ外） | 開発用Developer Certificate、秘密鍵、Root公開鍵はharnessが注入する（試験専用） |

`build.sh` は `/libraries/mochios-sdk/bin` を`PATH`へ追加し、`/system` が不変であるため
`${TMPDIR:-/tmp}/hello` へ出力して、成功時だけそれを実行します。本試験は既定で
`/tmp/hello` をホストへ取り出します（`--binary-path` で変更可能）。

`pkg` は同じイメージへ `/system/bin/pkg` として配置されます。`mpack` は現時点で
ホストツールだけです（ゲスト向け成果物はない）。そのためMPKGの作成・署名はホスト側で
`mpack project` と `msign package sign` を使って行い、ゲストAはビルドを担当します。

### 署名identity

試験用fixtureだけを使います。

- `tools/devkit/fixtures/development/developer.cert.b64`（base64。ホストで復号）
- `tools/devkit/fixtures/development/developer.key`
- `tools/devkit/fixtures/development/root.pub`（ローカル検証用）

製品のRootや署名鍵は使いません。ゲストBの`package.service` / `signature.service` は
開発イメージに組み込まれた開発用Trust Snapshotで検証します。

## 手順

### ゲストA（ビルド）

1. ベースイメージのqcow2 overlayでゲストAを起動し、デスクトップとTerminalの準備を待つ。
2. SDK と Bash を用意した環境で、ドライバの既定の `--build-command` を実行する。
   終了値0、`hello from mochiOS` の出力、`/tmp/hello` の生成を確認する。
   出力先を変えた場合は `--binary-path` を合わせる。
   標準の msh は `export` に対応するが、Bash 用スクリプトは解釈できない。
3. 抽出前にゲストで `sync` を実行し、終了値0を確認する。
4. ゲストAをQMPで一時停止し、`qemu-io osdisk "flush"` で書き込みを確定してから
   Dataパーティションを`qemu-img convert -U`で取り出す。
5. `debugfs dump` で `/tmp/hello` をホストへ取り出し、ゲストAを再開する。
   取り出したファイルはELF64・x86-64・little-endianであること（magic、machine、長さ）に加え、
   e_phoff/e_phentsize/e_phnum と e_shoff/e_shentsize/e_shnum が指す表全体がファイル内に
   収まることをホストで検証する（切り詰めELFを拒否）。
6. ホストで `mpack project` → `msign package sign` → `msign package verify` を実行し、
   続けて `scripts/distribution/mochipkg.py release` で `.sha256` と `release.json` を
   生成する（MPKGの作成経路と配布物の生成器をE2Eでも共通化する）。
7. 同じゲストAセッションで hello を再度ビルド・`sync`・ELF検証して取り出し、v2.0.0と
   改変候補v2.0.1（正規に署名した後にpayloadを1 byte改変）をホストで作成する。
8. ゲストAを停止・回収してからゲストBを起動する（**VMは同時に1つだけ**）。
   `build-v2` 段階は、取り出したv2 ELFからホスト側で再パッケージし、ゲストBへ注入した
   MPKGとSHA-256が一致すること、および2回のゲストビルドが一致することを確認する。

### ファイル受け渡し

ゲスト間で共有するFSドライバは使わず、ホスト経由で受け渡します。

- ゲストA → ホスト: 実行中に一時停止し、Dataパーティションを抽出して`debugfs dump`。
  抽出前にゲストで `sync` を実行し、取り出したELFを検証する。
- ホスト → ゲストB: ゲストBの起動**前**にベースイメージを疎なraw複製し、Dataパーティションを
  一度取り出して`debugfs -w`で `/tmp/pkgtest/` へ書き込み、rawディスクへ書き戻す。
  その後、そのrawディスクをbacking fileとしてゲストBのoverlayを作る。

ゲストBのディスクは起動中に変更しないため、この方法が最も単純です。`/tmp` はData上に
ありますが、イメージが起動時に`/tmp`を消去する実装の場合は `--inbox /home/<user>/pkgtest`
などへ変更します（試験側の設定だけで対応できます）。

### ゲストB（導入・起動・更新・拒否・削除）

Terminalで次の順に操作します。各コマンドは `Process exiting with code: N` とシェルの
プロンプトで完了を判定し、画面の見た目だけでは判定しません。

| 段階 | 入力 | 期待結果 |
| --- | --- | --- |
| `install-v1` | `pkg install /tmp/pkgtest/org.mochios.hello-1.0.0-x86_64.mpkg` | 終了値0、`pkg list --json` が1.0.0かつ`installed=true`、`/bin/hello` が存在 |
| `launch-v1` | `/bin/hello` | 終了値0、`hello from mochiOS` を出力 |
| `update-v2` | `pkg update /tmp/pkgtest/org.mochios.hello-2.0.0-x86_64.mpkg` | 終了値0、一覧が2.0.0、`/bin/hello` が起動 |
| `reject-tampered` | `pkg update /tmp/pkgtest/hello-2.0.1-tampered.mpkg` | 終了値が4（拒否）または5（検証失敗）、一覧は2.0.0のまま、`/bin/hello` は引き続き起動 |
| `remove` | `pkg remove org.mochios.hello` | 終了値0、`pkg list --json` が終了値0で解析可能なJSONを返し一覧から消える、`ls` が非0かつ `No such file or directory` を出力 |

導入・更新・削除は`package.service`経由で同意を求めることがあります。既定では
`(?i)(approve|allow|consent|permission)` に一致する表示が出たときだけ `y` を1回入力します
（`--consent-pattern`、`--consent-response`）。実際の同意表示が異なる場合は、統合時に
設定を合わせます。同意入力を無視して成功させることはしません。

改変候補は、正規に署名した2.0.1のpayloadを1 byteだけ反転したものです。manifestの
digestとpayloadが一致しなくなるため、署名検証で拒否される必要があります。同じversionを
再導入して「既に導入済み」で拒否された場合と区別するため、versionを上げています。

試験用manifestの`[[payload]].requires`は空にしています。開発用fixtureのDeveloper
Certificateが許可するCapabilityは`fs.read.all`と`ipc.client`だけで、helloの実行に追加の
Capability要求は不要だからです。Capability解決そのものは別の試験で確認します。

### 使用後の回収

成功・失敗・中断のいずれでも`finally`でQEMUを終了し、overlay、firmware変数コピー、
QMP/VNCソケット、ゲストBのraw複製を削除します。SIGTERMは例外へ変換して`finally`を通し、
さらに`atexit`の非常用回収を登録します。ログと画面だけを証跡として残します。VMや一時
ディスクを残すオプションはありません。

## 各段階の成功条件

段階は `build-v1`、`package-v1`、`install-v1`、`launch-v1`、`build-v2`、`update-v2`、
`reject-tampered`、`remove` の順に固定されています。各段階は開始時に明示的な
チェック（名前・比較種別・期待値）を宣言し、**すべてのチェックに観測値があり、一致した
場合だけ** `pass` になります。

| 段階 | 主なチェック |
| --- | --- |
| `build-v1` | `guest=A`、`build.exit=0`、`build.output` が greeting を含む、`sync.exit=0`、`binary.exists=true` |
| `package-v1` | `mpack.exit=0`、`sign.exit=0`、`verify.exit=0`、`release.exit=0`、`mpkg.sha256` がSHA-256形式、`manifest.version=1.0.0` |
| `install-v1` | `guest=B`、`install.exit=0`、`list.version=1.0.0`、`list.installed=true`、`payload.exists=true` |
| `launch-v1` | `launch.exit=0`、`launch.output` が greeting を含む |
| `build-v2` | `sync.exit=0`、`verify.exit=0`、`manifest.version=2.0.0`、`binary.reproducible=true`、`mpkg.sha256 != v1`、`payload.sha256` がELFのSHA-256と一致、`injected.sha256` が注入済みMPKGと一致 |
| `update-v2` | `update.exit=0`、`list.version=2.0.0`、`launch.exit=0` |
| `reject-tampered` | `update.exit ∈ {4,5}`、`list.version=2.0.0`、`launch.exit=0` |
| `remove` | `remove.exit=0`、`list.exit=0`、`list.absent=true`、`payload.absent=true`、`payload.absent.output` が not-found を含む、`evidence.captured=true` |

`build-v2` のゲストビルドと`sync`は、VMを同時に動かさないためゲストAの1セッションで
`package-v1`直後に実行し、その結果を段階の実測値として記録します。段階自体は、
取り出したv2 ELFからホストで再パッケージしてゲストBへ注入したMPKGとSHA-256を比較し、
manifestのpayload digestとELFのSHA-256も結び付けます。2回のゲストビルドのELFが一致する
ことは`binary.reproducible`のチェックとして評価し、measurementだけでは済ませません。

`manifest.version` と `mpkg.sha256` は設定値ではなく、生成されたMPKGのヘッダ・tar・
`manifest.toml` をホスト側で読み直して得た値です。

## 失敗時の判定

- チェックの観測値が欠けた場合、または一致しなかった場合はその段階を `fail` とし、以降を
  `skipped` にして試験全体を失敗させる。`skipped` と `not-run` は成功に数えない。
- 段階の順序を飛ばして開始することはできない（状態機械が拒否する）。
- ゲストのpanic、PAGE FAULT、起動失敗、QMP切断、タイムアウトは、その段階の失敗として記録し
  VMを回収する。
- `reject-tampered` は終了値0や「既に導入済み」でも失敗。終了値が4/5でも、versionが
  変わったり`/bin/hello`が起動しなければ失敗。
- `pkg list --json` が終了値0でもJSONとして解析できない場合、`remove` は「不在」と
  みなさず失敗する。`ls` は終了値だけでなく、期待する not-found 出力を含むことを確認する。
- 抽出前の`sync`失敗、取り出したELFのmagic・machine・長さの不一致、`release.json`と
  MPKGのversion・SHA-256の不一致も失敗。
- 改変MPKGのSHA-256が元と異なること、およびmanifestのpayload digestと一致しないことを
  ホスト側でも確認して記録する（`artifacts/tampered.json`）。
- 実VM試験では、画面は補助証跡であり合否判定には使わない。合否はシリアル出力と終了値、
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
    tmp_pkgtest_list-final.json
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
  --mpack out/build/os/host-tools/mpack \
  --msign out/build/os/host-tools/msign
```

主なオプション:

| オプション | 既定値 |
| --- | --- |
| `--build-command` | `/libraries/mochios-sdk/samples/hello/build.sh` |
| `--binary-path` | `/tmp/hello` |
| `--sync-command` | `sync`（抽出前にゲストで実行） |
| `--prompt` | `/ $`（コマンド完了を判定するプロンプト） |
| `--not-found-marker` | `No such file or directory`（削除後の`ls`で期待する出力） |
| `--pkg` / `--ls` | `/system/bin/pkg` / `/system/bin/ls` |
| `--inbox` | `/tmp/pkgtest` |
| `--package-id` / `--package-name` | `org.mochios.hello` / `hello` |
| `--version-v1` / `--version-v2` | `1.0.0` / `2.0.0` |
| `--payload-path` | `/bin/hello` |
| `--launch-marker` | `hello from mochiOS` |
| `--release-base-url` | 未指定（指定時は `mochipkg.py release --base-url` へ渡す） |
| `--min-os-version` | `1.0.0`（`mochipkg.py release --min-os-version` へ渡す） |
| `--mpack` / `--msign` | `out/build/os/host-tools/{mpack,msign}`（存在する候補を探索） |
| `--certificate` / `--signing-key` / `--root-public-key` | `tools/devkit/fixtures/development/` |
| `--consent-pattern` / `--consent-response` | `(?i)(approve\|allow\|consent\|permission)` / `y` |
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

2026-12-10時点。実VMは未実行。

| 確認 | 結果 |
| --- | --- |
| `python3 -m unittest scripts.testing.package_distribution scripts.testing.mock_release_server` | 38件成功（1.07秒） |
| `python3 scripts/tests/package-distribution-kvm.py --dry-run` | 終了値0、`status=not-run`、全8段階が`not-run`、未観測の段階が成功にならないことと段階順の到達性を確認 |
| QEMU/KVMでの2ゲストE2E | **未実行**。ビルドとVM実行が禁止されている環境で、イメージとホストツールが未生成 |

実VMの結果は、実行後にこの表へ実行ID、イメージSHA-256、各段階の実測値、失敗理由を追記します。

## 統合時の未確定点

- ゲストのcoreutils一覧に `sync` が無い。既定の `--sync-command sync` が失敗する場合は、
  coreutilsへ追加するか、同等の書き込み確定コマンドを `--sync-command` で指定する必要がある
  （`sync` 無しで抽出すると、未書き戻しのデータを読む可能性があるため成功扱いにしない）。
- `pkg list --json` の正確な出力形（一覧が配列か `packages` キーか）は両方を受け付ける実装に
  しているが、実際の出力で確認が必要。
- 同意プロンプトの文言と応答（`y` か Enter か、パスワード欄か）。
- `package.service` / `signature.service` のログファイル名。
- ゲストの `/tmp` が起動時に消去されるか。消去されるなら `--inbox` を変更する。
- `/system/bin/ls` の not-found 出力文言。異なる場合は `--not-found-marker` を合わせる。
- `scripts/distribution/mochipkg.py release` のCLI・出力が変わった場合は追従が必要。
- 開発ツールイメージでの `build.sh` の実行（`#!/usr/bin/env bash` を使うため、ゲストに
  bashが無い場合は失敗する。その場合はサンプル側の修正が必要で、本試験は失敗を隠さない）。
