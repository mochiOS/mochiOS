# `pkg` パッケージCLI

状態: 実装中の作業定義。確定した製品仕様ではない。

`pkg` はmochiOSのゲストCLIで、インストール済みパッケージの一覧・検索・情報表示と、
リポジトリまたはローカル`.mpkg`からの導入・更新・削除を行います。
実際の配置・署名検証・所有者の継続性チェックは`package.service`と
`signature.service`が行い、`pkg`はペイロードを直接配置しません。

実装: `binaries/coreutils/src/bin/pkg.rs`、配置: `/system/bin/pkg`（互換名前空間`/bin`からも参照可能）。

## Terminal で導入済みの一覧を確認する

```sh
sudo pkg list
sudo pkg list --json
```

どちらも実行のたびに管理者の本人確認が必要です。Esc で取り消すと一覧は表示されません。
この経路では、署名と配置先を確認した組み込みの `/system/bin/pkg` に限り、
`package.inspect`、`ipc.client`、`fs.read.all` だけを許可します。
`sudo` では管理者のホームが使われます。個人のリポジトリ設定を確認するコマンドではありません。

通常の Terminal からは下記の構文のうち一覧だけを上記の方法で実行できます。
ローカル MPKG の変更には [管理者として mpk を使う手順](development/local-mpkg.md)を参照してください。

## CLI が解釈する構文

```text
pkg list [--json]
pkg search <query> [--json]
pkg info <package-id>
pkg install [--allow-downgrade] <path.mpkg | package-id[@version]>
pkg update [--allow-downgrade] <path.mpkg | package-id[@version]>
pkg remove <package-id>
```

- `list`: `mochios_package_client::installed()` の結果を表示します。
- `search`: 設定されたリポジトリのリリースフィードを検索します。バージョン指定の
  ない`install`/`update`は同じフィードから最新版を選びます。
- `info`: インストール状態と、設定されたリポジトリで公開されているバージョンを表示します。
- `install`/`update`: ローカルの`.mpkg`は絶対パスへ変換して渡します。ローカルパッケージは
  MPKGヘッダーとustarから`manifest.toml`の`package.id`/`package.version`を読み、
  ファイル全体のSHA-256とともに`Expected { package_id, version, source_digest }`を付けます。
  リモート指定は`release.json`と`.sha256`を取得し、SHA-256を確認してから同じ`Expected`を
  付けて`package.service`へ要求します。
- `install`/`update`: 既に導入済みのパッケージへ適用する場合、候補が導入済み
  バージョンより古いと拒否します（終了値4）。明示的にダウングレードするときだけ
  `--allow-downgrade`を指定します。ローカル`.mpkg`もmanifestからバージョンを読むため
  同じ検査を行います。`package.service`のInstall意味論（既存版をupdateとして扱うか）は
  未確認のため、`install`も安全側で同じ検査にしました。
- `remove`: `package.service`のRemoveだけを呼びます。

配布先を差し替える環境変数はありません。

### 終了値

| 値 | 意味 |
| --- | --- |
| 0 | 成功 |
| 1 | 引数・設定の形式エラー |
| 2 | パッケージ・バージョン・リポジトリが見つからない |
| 3 | ネットワーク、HTTP、TLS、IPCの失敗 |
| 4 | 拒否（権限不足、httpのURL、HTTP 401/403、暗黙のダウングレードなど） |
| 5 | 検証失敗（サイズ上限、`release.json`不正、ローカルMPKG不正、SHA-256不一致など） |
| 6 | 再試行可能（`WouldBlock`。パッケージ状態や信頼データが変化した） |

`search`は一致0件なら0、リポジトリが未設定なら2を返します。`info`はインストール済みにも
設定済みにも存在しない場合だけ2を返します。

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
- 探索順は`/libraries/mochios-sdk/pkg/repositories.conf`、次に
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
- パッケージは`/tmp/pkg-<package-id>-<version>-<pid>-<request-id>.mpkg`へ
  `Range`要求で分割ダウンロードし、宣言サイズとSHA-256を照合します。名前は
  プロセスIDと要求IDを含むため、並行実行や再実行で既存ファイルを上書きしません
  （`create_new`で作成）。失敗時は一時ファイルを削除します。
- チェックサムと`release.json`の`sha256`が一致しない場合、宣言サイズと実際の
  ダウンロード長が一致しない場合、最終的なSHA-256が一致しない場合は導入しません。

## セキュリティ境界

- Atom/HTML/`release.json`は信頼しない入力です。サイズ上限（Atom 2 MiB、
  `release.json` 256 KiB、パッケージ 256 MiB）を設け、タグ名は`v<version>`の
  厳密な形式だけを受理します。
- Atomの`link`はダウンロードURLには使いません。リンクはフィードURLに対して解決し、
  リリースタグを示す場合はタイトルのタグと一致するときだけ受理します。ダウンロードURLは
  検証済みのタグと設定から構築します。
- HTTPSと証明書検証は`network.service`に任せ、`pkg`がTLS検証を無効化することはありません。
- SHA-256を確認したパッケージだけを`package.service`へ渡し、最終判断は
  `package.service`（署名・所有者継続性）が行います。ローカル`.mpkg`のmanifest解析は
  要求の固定のためだけで、署名検証の代わりではありません。
- `/system/bin/pkg`が必要とするCapabilityは`binaries/coreutils/manifest.toml`に明示しています:
  `fs.read.all`、`fs.write.tmp`、`ipc.client`、`net.connect`、`net.tls.connect`、
  `net.http.request`、`package.inspect`、`package.install`、`package.remove`、
  `package.update`。`fs.write.all`は要求しません。
- `fs.read.all`は、`/libraries/mochios-sdk/pkg/repositories.conf`とユーザーが指定する任意の
  ローカル`.mpkg`を読むために必要です。ABIのCapabilityカタログには`/system`向けの
  より狭い読み取りCapabilityがなく（`fs.read.user`、`fs.read.tmp`、
  `fs.read.applications`、`fs.read.removable`では届かない）、書き込みは
  `fs.write.tmp`に限定しています。
- パッケージIDは`docs/mpkg.md`では小文字の逆domain形式を推奨していますが、
  `pkg`は`package.service`と同じ検証規則（英数字、`.`、`-`、`_`。`.`と`..`は不可）
  を受け入れます。CLIだけを厳しくすると、サービスが受理するパッケージを
  `pkg`が拒否してしまうためです。

## AppStoreとの関係

AppStoreは同じ`package.service`を使います。ウィンドウが再びアクティブになったとき
（`ViewEvent::FocusChanged { focused: true }`）にインストール済み一覧を再取得するため、
`pkg`で導入したパッケージもAppStoreの表示に反映されます。

この再取得はUIスレッドで同期的に`package.service`へ問い合わせます。ViewKitには
このアプリから安全に使えるworker/timer配送がなく、`State`はUIスレッド所有のため、
非同期化は行っていません。問い合わせは読み取り専用のList 1回だけで、フォーカスを
得たときに限られます。

## 既知の制約

- 配布物名は上記の固定形式です。`mochios-package.toml`の`[release].asset`を
  変更したプロジェクトは`pkg`の対象外です。
- `release.json`の`min_os_version`と`requires`は評価しません。互換性の最終判断は
  `package.service`が行います。
- アーキテクチャは`x86_64`のみです。依存関係の自動解決はありません。
- バージョンは`mpack project`と同じ規則です（ASCII英数字と`.`、`-`、`+`、`_`、
  128 bytes以下。`.`/`..`単独と`..`を含むものは不可）。数値比較はbest-effortで、
  非数値成分を含む版は辞書順にフォールバックします。
- リポジトリ設定は最初に見つかったファイルだけを読み、システム設定を
  ユーザー設定で上書きすることはできません。
- 一覧取得は`package.service`が動作している必要があります。
- ローカル`.mpkg`のmanifest解析は最小のTOML部分集合です。`[package]`の`id`と
  `version`だけを読み、エスケープ付き文字列や複数行文字列は拒否します。
  MPKG v1（非圧縮ustar）だけを対象とし、署名検証は行いません。
- ホスト環境では`package.service`がないため、パッケージ操作は失敗します。
  純粋な解析関数の単体試験だけがビルド環境なしで実行できます。
