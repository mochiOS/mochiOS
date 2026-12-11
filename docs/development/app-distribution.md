# アプリ配布・開発環境 実装インターフェース（作業用）

状態: 実装中の作業定義。確定した製品仕様ではない。

この文書は、アプリの開発、パッケージ化、署名、配布、インストール、更新を
mochiOS上で一通り行えるようにする作業の、担当範囲と共有インターフェースを定める。

## 作業場所

- 隔離worktree: `C:\Users\srv\AppData\Local\Temp\opencode\appdist\mochiOS`
- 各projectのブランチ: `work/appdist`
- 正式統合は承認後。担当者は親の指示なく統合・公開しない。

## 制約

- 大きなビルドとVM実行は同時に1件まで。ビルドとVMは親が直列に実行する。
- C:の空き容量が少ない間は、担当者はビルドや大量のファイル生成を開始しない。
  `cargo check`、`cargo build`、QEMU起動は親の指示を待つ。
- 担当者は `git add`、`git commit`、`git checkout`、`git reset` など状態を変えるGit操作をしない。
  コミットは親が行う。
- 所有ファイル以外を編集しない。変更が必要になったら親へ報告する。
- 既存のAPI・プロトコル・ABIを壊す変更は最小限にし、理由を報告する。
- 完了報告には、変更したファイルの完全な一覧、行った確認と結果、未確認事項を書く。

## 用語とコンポーネント

| 名前 | 種別 | 役割 | 所有project |
| --- | --- | --- | --- |
| `pkg` | ゲストCLI | 検索、一覧、導入、更新、削除、情報表示 | `binaries/coreutils` |
| `mpack project` | ホスト／ゲストCLI | project設定からmanifestと未署名MPKGを生成 | `tools/devkit` |
| `msign package sign/verify` | ホスト／ゲストCLI | MPKGの署名と検証 | `tools/devkit` |
| `mochipkg.py` | ホストCLI | ビルド、pack、sign、verify、配布物生成をCIとローカルで共通化 | ルート `scripts/distribution` |
| `package.service` | サービス | MPKGの受取り、署名検証依頼、配置、一覧 | `services/package` |
| `signature.service` | サービス | manifest署名とpayload整合性の検証 | `services/signature` |
| AppStore | GUI | `package.service` 経由の導入・更新・削除と一覧表示 | `applications/appstore` |

## project設定 `mochios-package.toml`

projectディレクトリのルートに置く。`mpack project` と `mochipkg.py` が同じ形式を読む。
TOMLの下表で使用する機能だけを扱う（完全なTOMLではない）。

```toml
format = 1

[package]
id = "org.mochios.hello"
name = "hello"
version = "1.0.0"
vendor = "mochiOS Project"
kind = "binary"              # "binary" または "application"
architecture = "x86_64"
abi = "mochios-1"

[build]
source = "hello.c"
output = "hello"
command = ["clang", "-O2", "-o", "{output}", "{source}"]

[[payload]]
source = "hello"
path = "/bin/hello"
mode = "0755"
binary = true
requires = ["process.basic"]

[release]
repository = "mochiOS/app-distribution-test"
tag = "v{version}"
asset = "{id}-{version}-{architecture}.mpkg"
```

規則:

- `{output}` と `{source}` は `[build]` の値で置換する。`command` はprojectディレクトリで実行する。
- `[[payload]].source` はprojectディレクトリからの相対パスで、存在する通常ファイルであること。
- `[[payload]].path` は絶対パス。`package.service` が許可する `/bin/`、`/libraries/`、
  `/binary/services/`、`/binary/resources/`、`/applications/` の範囲に限る。
- `binary = true` のpayloadは `[[binary]]` としても宣言し、`requires` をCapability要求にする。
- `mode` は `0o001`〜`0o777`（`0o000` は署名側で拒否される）。setuid、setgid、stickyは扱わない。
- `package.id` は小文字の逆domain形式。
- `[release]` は `pkg` の検索・導入対象の識別子と配布物名を決める。`pkg` はこのファイルを読まない。

`mpack project` は次を生成する。

1. 各payloadの `size` と `sha256` を持つ `manifest.toml`
2. `payload/root/...` または `payload/bundle/...` のustar stream
3. MPKG v1 header（32 bytes、非圧縮）

manifestの `[[file]].path` は `$/名前`、`[[binary]].path` は導入先の絶対パスとする
（既存 `scripts/build-sample-mpkg.pl` と同じ対応）。

## 配布物

署名済みの1リリースは次のファイルで構成する。

```text
<package.id>-<version>-<architecture>.mpkg
<package.id>-<version>-<architecture>.mpkg.sha256
release.json
```

`release.json` は少なくとも `package_id`、`name`、`version`、`architecture`、
`abi`、`sha256`、`size`、`tag`、`asset`、`requires`、`min_os_version` を持つ。
形式は `format: 1` で固定する。

GitHub Releasesの配置:

- tag: `v<version>`
- asset: `mochios-package.toml` の `[release].asset`
- checksum asset: `<asset>.sha256`
- メタデータ asset: `release.json`
- 発見には `https://github.com/<owner>/<repo>/releases.atom` を使う（認証不要）。
- 取得URLは `https://github.com/<owner>/<repo>/releases/download/<tag>/<asset>`。

## ゲスト側リポジトリ設定

`pkg` は次の行形式の設定を読む（TOMLではない）。

```text
# name package-id owner/repo [base-url]
mochi-test org.mochios.hello mochiOS/app-distribution-test
```

- `#` 以降はコメント。空行は無視。
- `base-url` は省略時 `https://github.com`。開発・試験用にだけ明示する。
- 設定ファイルの探索順は `/libraries/mochios-sdk/pkg/repositories.conf`、
  次に `$HOME/.config/pkg/repositories.conf`。
- この設定は検索先の指定だけであり、署名の信頼判断には使わない。
  最終的な受入れ判断は `package.service` と `signature.service` が行う。

## CLI契約

### `pkg`

```text
pkg list [--json]
pkg search <query> [--json]
pkg info <package-id>
pkg install <path.mpkg | package-id[@version]>
pkg update <path.mpkg | package-id[@version]>
pkg remove <package-id>
```

- `install`/`update` は `mochios-package-client` を使い、`package.service` の
  Install/Updateだけを呼ぶ。payloadを直接配置しない。
- ローカルの `.mpkg` は絶対パスへ変換して渡す。
- リモートは `release.json` と `.sha256` を取得し、SHA-256を確認してから
  `Expected { package_id, version, source_digest }` を渡す。
- ダウンロード先は `/tmp/pkg-<package-id>-<version>.mpkg`。失敗時は削除する。
- 終了値: `0` 成功、`1` 引数エラー、`2` 見つからない、`3` ネットワーク、
  `4` 拒否、`5` 検証失敗、`6` 再試行可能（WouldBlock）。
- `--json` は機械可読出力。キーは `package_id`、`name`、`version`、`kind`、
  `installed`、`available`、`source`。
- GitHub応答は大きさを上限付きで読み、HTML/Atomのタグ名とURLだけを厳密に扱う。
- TLSと証明書検証は `network.service` に任せ、自前で無効化しない。

### `mochipkg.py`

```text
mochipkg.py build   --config <mochios-package.toml> [--sdk DIR] [--output DIR]
mochipkg.py pack    --config <...> --elf <...> --output <...>
mochipkg.py sign    --input <...> --certificate <...> --key <...> --output <...>
mochipkg.py verify  --package <...> --root-public-key <...> [--unix-time N]
mochipkg.py release --config <...> --package <...> --output DIR [--base-url URL]
mochipkg.py all     --config <...> --output DIR [--sdk DIR]
```

- `build` は `[build].command` をSDK環境で実行する。SDKがない場合は明示的に失敗する。
- `pack` は `mpack project` を呼ぶ。
- `sign` は `msign package sign` を呼ぶ。
- `verify` は `msign package verify --root-public-key` を呼ぶ。
- `release` は上の3ファイルを決定的に生成する。
- テスト鍵は `tools/devkit/fixtures/development/` を使う。製品鍵としては使わない。
- CIでは `MOCHIOS_TEST_CERTIFICATE`、`MOCHIOS_TEST_SIGNING_KEY`、
  `MOCHIOS_TEST_ROOT_PUBLIC_KEY` を優先する。

## 担当とファイル所有

同じファイルの編集担当は常に1人。

### 実装担当1: SDK・開発環境

- `scripts/mmake/stage-development-tools.py`
- `scripts/mmake/stage-rootfs.sh`
- `build/defaults.config`
- `docs/services/posix-native-development-tools.md`
- `tools/devkit/samples/hello/**`（`hello.c`、`build.sh`、`readme.md`）
- `tools/devkit/readme.md`（必要な場合のみ）

成果物: 開発者ツールを `org.mochios.development-tools` の MPKG として生成し、`pkg` で導入すると
`/libraries/mochios-sdk` にclang、ld、msign、mpack、SDK、サンプルが配置され、ゲストで
`/libraries/mochios-sdk/samples/hello/build.sh` から `hello` をビルド・実行できるようにする。
試験用署名identityはパッケージに含めず、試験入力として別に注入する。
`pkg` の `/system/bin/pkg` 配置行も `stage-rootfs.sh` に追加する（pkg本体は担当2）。

### 実装担当2: `pkg` CLI

- `binaries/coreutils/src/bin/pkg.rs`（新規）
- `binaries/coreutils/src/lib.rs`（共有helperを置く場合だけ）
- `binaries/coreutils/Cargo.toml`
- `binaries/coreutils/Cargo.lock`（依存追加時。親がビルド環境で確定）
- `binaries/coreutils/manifest.toml`
- `applications/appstore/src/main.rs`
- `docs/pkg-cli.md`（新規）

成果物: 上記CLI契約。AppStoreは一覧の再取得を行い、CLI導入後の同じ
`package.service` 結果を表示できるようにする。

### 実装担当3: GitHub配布・CI

- `tools/devkit/crates/mpack/src/project.rs`（新規）
- `tools/devkit/crates/mpack/src/{cli.rs,main.rs}`
- `tools/devkit/crates/mpack/tests/**`（新規）
- `scripts/distribution/**`（新規）
- `.github/workflows/package-distribution.yml`（新規）
- `docs/build/application-distribution.md`

成果物: `mpack project`、`mochipkg.py`、CI workflow、ローカルHTTPの模擬配布先。
CIはテスト鍵とテスト配布先だけを使い、製品鍵を要求しない。

### 実装担当4: QEMU検証

- `scripts/tests/package-distribution-kvm.py`（新規）
- `scripts/testing/package_distribution.py`（新規）
- `scripts/testing/mock_release_server.py`（新規）
- `docs/testing/package-distribution.md`（新規）
- `tests/catalog.toml`

成果物: 2つのゲストを使う試験手順と自動化。v1導入、起動、v2更新、改変パッケージの拒否、
削除。実行コマンド、期待結果、実測結果の保存形式を定める。ビルド環境がない間は
dry-runとホスト側の状態機械の単体試験までを行い、未実行と明記する。

### 独立レビュー1: 署名と権限

対象: 上記すべての候補差分と試験結果。署名・ハッシュ検証、発行者の継続性、
権限の境界、信頼できないパッケージの拒否を確認する。

### 独立レビュー2: 再現性と障害復旧

対象: 上記すべての候補差分と試験結果。新規ゲストでの手順の再現性、CLIとCIの設定の一致、
更新の途中失敗時の状態と再試行を確認する。

## 依存関係

```text
担当1 (SDK/sample) ────────┬─> 担当4 (QEMU)
担当2 (pkg) ───────────────┤
担当3 (mpack/CI/release) ───┘
担当1, 2, 3 の成果物 ─> レビュー1, レビュー2
```

担当4はインターフェースだけを前提に先行して準備し、統合後に実VMで確認する。

## 検証の段階

1. 静的検査と単体試験（ビルド環境がなくても可能な範囲）
2. ホストビルド（`mpack`、`pkg`を含む関連crate）
3. OSイメージビルド（開発ツール有効）
4. QEMUでのエンドツーエンド試験

現時点ではC:の空き容量が不足しているため、1までを行う。2以降は
ビルド環境（十分な空き容量とKVM）が用意できた時点で親が直列に実行する。
