# `pkg` パッケージCLI

状態: 実装中の作業定義。確定した製品仕様ではない。

`pkg` はmochiOSのゲストCLIで、インストール済みパッケージの一覧・検索・情報表示と、
リポジトリまたはローカル`.mpkg`からの導入・更新・削除を行います。
実際の配置・署名検証・所有者の継続性チェックは`package.service`と
`signature.service`が行い、`pkg`はペイロードを直接配置しません。

実装: `binaries/coreutils/src/bin/pkg.rs`、配置: `/bin/pkg`。

## 使い方

```text
pkg list [--json]
pkg search <query> [--json]
pkg info <package-id>
pkg install <path.mpkg | package-id[@version]>
pkg update <path.mpkg | package-id[@version]>
pkg remove <package-id>
```

- `list`: `mochios_package_client::installed()` の結果を表示します。
- `search`: 設定されたリポジトリのリリースフィードを検索します。バージョン指定の
  ない`install`/`update`は同じフィードから最新版を選びます。
- `info`: インストール状態と、設定されたリポジトリで公開されているバージョンを表示します。
- `install`/`update`: ローカルの`.mpkg`は絶対パスへ変換して渡します。リモート指定は
  `release.json`と`.sha256`を取得し、SHA-256を確認してから
  `Expected { package_id, version, source_digest }` 付きで`package.service`へ要求します。
- `remove`: `package.service`のRemoveだけを呼びます。

配布先を差し替える環境変数はありません。

### 終了値

| 値 | 意味 |
| --- | --- |
| 0 | 成功 |
| 1 | 引数・設定の形式エラー |
| 2 | パッケージ・バージョン・リポジトリが見つからない |
| 3 | ネットワーク、HTTP、TLS、IPCの失敗 |
| 4 | 拒否（権限不足、httpのURL、HTTP 401/403など） |
| 5 | 検証失敗（サイズ上限、`release.json`不正、SHA-256不一致など） |
| 6 | 再試行可能（`WouldBlock`。パッケージ状態や信頼データが変化した） |

`search`が0件でも成功です。`info`はインストール済みにも設定済みにも存在しない場合だけ2を返します。

### `--json`

機械可読出力は配列で、各要素のキーは共通です。

```json
{
  "package_id": "org.mochios.hello",
  "name": "hello",
  "version": "1.2.0",
  "kind": "application",
  "installed": true,
  "available": true,
  "source": "https://github.com/mochiOS/app-distribution-test"
}
```

- `installed`: そのパッケージIDがインストール済みか。
- `available`: `list`では設定に行があるか、`search`ではリリースが存在するか。
- `source`: リポジトリの配布元URL。設定にないインストール済みパッケージは`installed`。

## リポジトリ設定

```text
# name package-id owner/repo [base-url]
mochi-test org.mochios.hello mochiOS/app-distribution-test
```

- `#`以降はコメント、空行は無視します。
- 1行3列または4列です。`base-url`の既定は`https://github.com`です。
- `base-url`は`https://`だけを受け付けます。`http://`は理由を表示して拒否します（終了値4）。
- 探索順は`/system/developer/pkg/repositories.conf`、次に
  `$HOME/.config/pkg/repositories.conf`です。最初に見つかったファイルだけを読みます。
- この設定は検索先の指定だけです。署名の信頼判断には使いません。

## 配布物の構造

`owner/repo`のGitHub Releasesを前提とします。

```text
tag:    v<version>
asset:  <package-id>-<version>-x86_64.mpkg
        <asset>.sha256
        release.json
URL:    <base-url>/<owner>/<repo>/releases/download/<tag>/<asset>
```

- バージョン一覧は`<base-url>/<owner>/<repo>/releases.atom`（認証不要）から取得します。
- `release.json`は`format`、`package_id`、`name`、`version`、`architecture`、
  `abi`、`sha256`、`size`、`tag`、`asset`を検証します。
- `architecture`は`x86_64`、`abi`は`mochios-1`に固定します。
- `.sha256`は`sha256sum`形式（digestのみ、または`digest  <asset>`）を受け付け、
  `release.json`の`sha256`と一致することを要求します。
- パッケージは`/tmp/pkg-<package-id>-<version>.mpkg`へ`Range`要求で分割ダウンロードし、
  宣言サイズとSHA-256を照合します。失敗時は一時ファイルを削除します。

## セキュリティ境界

- Atom/HTML/`release.json`は信頼しない入力です。サイズ上限（Atom 2 MiB、
  `release.json` 256 KiB、パッケージ 256 MiB）を設け、タグ名は`v<version>`の
  厳密な形式だけを受理します。
- Atomの`link`はダウンロードURLには使いません。リンクはフィードURLに対して解決し、
  リリースタグを示す場合はタイトルのタグと一致するときだけ受理します。ダウンロードURLは
  検証済みのタグと設定から構築します。
- HTTPSと証明書検証は`network.service`に任せ、`pkg`がTLS検証を無効化することはありません。
- SHA-256を確認したパッケージだけを`package.service`へ渡し、最終判断は
  `package.service`（署名・所有者継続性）が行います。
- `/bin/pkg`が必要とするCapabilityは`binaries/coreutils/manifest.toml`に明示しています:
  `fs.read.all`、`fs.write.tmp`、`ipc.client`、`net.connect`、`net.tls.connect`、
  `net.http.request`、`package.inspect`、`package.install`、`package.remove`、
  `package.update`。`fs.write.all`は要求しません。

## AppStoreとの関係

AppStoreは同じ`package.service`を使います。ウィンドウが再びアクティブになったとき
（`ViewEvent::FocusChanged { focused: true }`）にインストール済み一覧を再取得するため、
`pkg`で導入したパッケージもAppStoreの表示に反映されます。

## 既知の制約

- 配布物名は上記の固定形式です。`mochios-package.toml`の`[release].asset`を
  変更したプロジェクトは`pkg`の対象外です。
- `release.json`の`min_os_version`と`requires`は評価しません。互換性の最終判断は
  `package.service`が行います。
- アーキテクチャは`x86_64`のみです。依存関係の自動解決はありません。
- リポジトリ設定は最初に見つかったファイルだけを読み、システム設定を
  ユーザー設定で上書きすることはできません。
- 一覧取得は`package.service`が動作している必要があります。
- ホスト環境では`package.service`がないため、パッケージ操作は失敗します。
  純粋な解析関数の単体試験だけがビルド環境なしで実行できます。
