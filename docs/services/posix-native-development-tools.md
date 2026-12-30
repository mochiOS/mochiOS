# 開発者ツールの MPKG 配布

native 開発ツール（clang / LLD / ld / msign、SDK、サンプル）は System イメージへ
焼き込まず、通常の MPKG `org.mochios.development-tools` として管理者が `sudo /system/bin/mpk install` で導入します。
既定は無効です（`build/defaults.config` の `USER_INSTALL_DEVELOPER_TOOLS=n`）。

## ビルドと出力

1. `mmake menuconfig` の Userland で「Build and install native development tools」を
   有効にするか、`.config` へ `USER_INSTALL_DEVELOPER_TOOLS=y` を設定します。
2. 初回設定から試す場合は「ゲストへの導入条件」のディスク容量とアカウント設定もここで変更します。
   変更内容を確認し、`mdp workspace lock` で構成を記録します。
3. `mdp workspace build --select devkit-native` で LLVM 18.1.8、mochiOS 向け
   libc++ / libc++abi / libunwind、Clang / LLD、ld、msign を準備します。
   入力が変わっていない場合は既存のビルド結果を再利用できます。
4. 下記の署名用環境変数を設定し、`mmake development-tools-package` を実行します。
   SDK はプロデューサと同じ `out/cache/mdp/native-bindings.json` の
   `RUST_SDK` を使います。古い SDK への自動切り替えはありません。

`devkit-native` MDP プロデューサはツールのビルド入力として残りますが、System イメージへ
`system` / `manifests` / `metadata` を export しません（`build/mdp/policy.toml`）。
したがって `/system/developer` や built-in `development-tools` 登録は生成されず、
`build/mdp/image.py` も `devkit-native` をイメージの必須プロデューサにしません。

```text
out/images/system/development-tools/（従来の out/artifacts は移行済み環境の別名）
|-- org.mochios.development-tools-<version>-x86_64.mpkg
`-- org.mochios.development-tools-<version>-x86_64.mpkg.sha256
```

`scripts/mmake/build-development-tools-package.py` が
`scripts/mmake/stage-development-tools.py` でパッケージ用ルートを作り、
`mochios-package.toml` を生成して host の `mpack project` と
`msign package sign` を実行します。version は `--version`（既定 `1.0.0`）です。

配布用の実行ファイルは署名前に binutils の `objcopy --strip-all` で
シンボル表などを除きます。解析には生成元に保持した同一ビルドの実行ファイルを
使います。リンクに必要な SDK のオブジェクトとライブラリは加工しません。

`mpack project` は payload の size と SHA-256 を実測して manifest を作り、
ustar の mtime / uid / gid を固定し、payload を path 順に並べるため、
同じ入力からは同じ MPKG が得られます。署名も決定的です。

## 署名の扱い

署名済み MPKG には検証用の開発者証明書（`signatures/developer.cert`）を含めます。
秘密鍵やトークンは含めません。署名 identity は
ビルド時に外部から注入します。

- `--certificate` / `--key`、または
- `MOCHIOS_TEST_CERTIFICATE` / `MOCHIOS_TEST_SIGNING_KEY`

開発用の試験素材は `tools/devkit/fixtures/development` にあります。
同梱の `developer.cert.b64` は `fs.write.tmp` などを許可していないため、
このパッケージには使用できません。試験時にはパッケージ ID を
`org.mochios.development-tools` に限定し、下記の4ツールの要求権限を満たす
短期の開発用証明書と対応する鍵を使用してください。試験素材は公開されており、
本番で信頼してはいけません。

スクリプトに `--root-public-key` を渡す場合、開発用証明書の検証には
`issuer.pub` を使います。署名と検証の基準時刻は共通です。

### ローカル試験用の MPKG を作る

公開されている試験用 Issuer を信頼する使い捨ての開発イメージ専用です。
この Issuer は誰でも使えるので、本番環境で信頼したり、作成した MPKG を配布したりしないでください。
毎回新しい署名鍵を作って破棄するため、同じ鍵が必要な更新試験には使えません。

上記のツールをビルドした後、Linux でワークスペースのルートから実行します。
同名の出力がすでにある場合は、必要な MPKG と対応する `.sha256` を別の場所に保管してから実行してください。

```sh
(
  set -eu
  umask 077
  sign=out/build/os/host-tools/release/msign
  fixture=tools/devkit/fixtures/development
  d=$(mktemp -d /dev/shm/devtools.XXXXXX)
  trap 'find "$d" -depth -delete' EXIT
  export MOCHIOS_SIGNING_HOME="$d/identity"
  now=$(date +%s)
  "$sign" key generate --private-key "$d/application.key" --public-key "$d/application.pub"
  "$sign" certificate issue --issuer-key "$fixture/issuer.key" \
    --subject-public-key "$d/application.pub" \
    --developer-id 019f9e5ac6687902b0e72fe53abfbef1 --serial "$now" \
    --not-before "$((now-3600))" --not-after "$((now+86400))" \
    --scope exact:org.mochios.development-tools \
    --capability ipc.client --capability fs.read.all --capability fs.write.tmp \
    --capability fs.write.user --capability process.spawn --capability system.random.read \
    --output "$d/developer.cert"
  MOCHIOS_TEST_CERTIFICATE="$d/developer.cert" MOCHIOS_TEST_SIGNING_KEY="$d/application.key" \
    mmake development-tools-package
  cd out/images/system/development-tools
  file=org.mochios.development-tools-1.0.0-x86_64.mpkg
  sha256sum -c "$file.sha256"
)
```

続けて同じワークスペースのルートで、発行者とパッケージ ID を照合します。

```sh
out/build/os/host-tools/release/msign package verify \
  out/images/system/development-tools/org.mochios.development-tools-1.0.0-x86_64.mpkg \
  --root-public-key tools/devkit/fixtures/development/issuer.pub --unix-time "$(date +%s)"
```

`verified_package_id` が `org.mochios.development-tools` であることを確認します。

## ゲストへの導入条件

配布用の実行ファイルを軽量化した標準ビルドの例でも MPKG 単体が約154 MiB あり、既定のデータ領域
128 MiB には入りません。原本・検証用の一時領域・展開先の容量を確保してください。
初回設定から管理者を作成する開発用 VM では、`.config` の
`DEVELOPMENT_DEFAULT_ACCOUNT=n`、`IMAGE_DISK_SIZE_MB=2432`、
`IMAGE_DATA_SIZE_MB=1024` を使って `mmake image` を実行します。
署名済みの MPKG ができたら、ワークスペースのルートから
[起動時の転送](../development/mdp-and-mdev.md#transfer-a-package-at-boot)を使います。

```sh
MDEV_NAME=sdk MDEV_PACKAGE=out/images/system/development-tools/org.mochios.development-tools-1.0.0-x86_64.mpkg mmake run-existing
```

初回設定を完了し、ゲストの Terminal で次を実行します。

```sh
sudo /system/bin/mpk install /tmp/install.mpkg
```

1. コマンドの実行確認では、表示されたアカウント名を確認し、管理者のパスワードを入力します。
2. 導入の確認では、パッケージ名・版・発行者を確認します。管理者のアカウント名を入力し、
   Enter でパスワード欄に移ります。パスワードを入力して Enter で承認します。
3. Terminal に `Installation complete.` が表示されるまで待ちます。

`sudo` の実行許可と、検証済みの特定のパッケージを導入する許可は別です。
昇格後のプロセスの UID から元の操作ユーザーを特定できないため、2回目の名前欄は空欄です。

通常の Terminal の `msh` には `package.*` がなく、直接の `mpk` 起動は拒否されます。
導入後は `sudo pkg list` で本人確認を行い、SDK の ID とバージョンを確認できます。
組み込みの `pkg` に対する管理者起動は一覧取得に限られます。

`package.service` が署名・manifest・payload・配置先・既存 path との衝突を
検証し、管理者の同意を得てから `/libraries/mochios-sdk` へ配置します。

## 配置

`kind = "binary"` の許可先 `/libraries/` の下へ、SDK と同じツリーで置きます。

| 入力 | 配置先 | mode |
| --- | --- | --- |
| `out/cache/llvm/build-target/bin/clang-18` | `/libraries/mochios-sdk/bin/clang` | 0755 |
| `out/cache/llvm/build-target/bin/lld` | `/libraries/mochios-sdk/bin/ld.lld` | 0755 |
| `out/cache/rust/target/x86_64-unknown-mochios/release/ld` | `/libraries/mochios-sdk/bin/ld` | 0755 |
| `out/cache/rust/target/x86_64-unknown-mochios/release/msign` | `/libraries/mochios-sdk/bin/msign` | 0755 |
| SDK の CRT・script・runtime・builtins | `/libraries/mochios-sdk/lib/` | 0644 |
| SDK の `sysroot/lib`・headers | `/libraries/mochios-sdk/sysroot/` | 0644 |
| LLVM resource headers | `/libraries/mochios-sdk/lib/clang/18/include/` | 0644 |
| SDK の `manifest.toml`（あれば） | `/libraries/mochios-sdk/manifest.toml` | 0644 |
| `tools/devkit/samples/` | `/libraries/mochios-sdk/samples/` | 0644、`.sh` は 0755 |

`/libraries/mochios-sdk/bin` を `PATH` へ追加すると、絶対パスなしで clang / ld /
msign を実行できます。clang はリンカを名前で起動するため、標準シェルの msh では下記の手順で設定します。

### `/bin` 入口を置かない理由

MPKG v1 の payload は通常ファイルだけを許し、symlink を表現できません
（`docs/mpkg.md`）。`/bin/clang` を実体のコピーにすると、clang の realpath が
`/bin/clang` になり `../lib/clang/18/include` を失います。ラッパーを置く場合は
独自の実行 identity と `process.spawn` などの権限が必要になり、入口を増やすほど
Capability の面も増えます。そのため動かない `/bin` リンクは置かず、
`/libraries/mochios-sdk/bin` を明示して使います。

## SDK の探索

### clang

clang は自身の realpath から `../lib/clang/18/include` を探します。
`/libraries/mochios-sdk/bin/clang` の realpath では
`/libraries/mochios-sdk/lib/clang/18/include` が正しく見つかります。
driver へ target や SDK の追加引数は渡しません。

### ld

`tools/devkit/crates/linker-driver` は次の優先順で SDK を選びます。

1. `--mochios-sdk`
2. `MOCHIOS_SDK`
3. `--sysroot=<dir>/sysroot` の親（末尾が `sysroot` のときだけ）
4. 実行ファイルの `../`（`/libraries/mochios-sdk/bin/ld` なら
   `/libraries/mochios-sdk`）
5. `/libraries/mochios-sdk`（存在するときだけ）

必須ファイルの欠落・空ファイルはエラーです。compiler runtime は
`--compiler-runtime` または SDK の `manifest.toml` の `compiler_runtime` で選び、
manifest のない従来 SDK は `libgcc` です。

## 要求 Capability

実行ファイルごとに manifest へ明記します。`fs.write.all` は付けません。

| 実行ファイル | requires |
| --- | --- |
| `clang` | `fs.read.all`, `fs.write.tmp`, `fs.write.user`, `ipc.client`, `process.spawn`, `system.random.read` |
| `ld.lld` | `fs.read.all`, `fs.write.tmp`, `fs.write.user`, `ipc.client`, `system.random.read` |
| `ld` | `fs.read.all`, `fs.write.tmp`, `fs.write.user`, `ipc.client`, `process.spawn`, `system.random.read` |
| `msign` | `fs.read.all`, `fs.write.tmp`, `fs.write.user`, `ipc.client`, `system.random.read` |

- `fs.read.all` は System の SDK を読むため、`fs.write.tmp` / `fs.write.user` は
  `/tmp` とユーザー領域へ出力するために使います。
- `process.spawn` は子ツールを起動する clang と ld だけに与えます。
- `system.random.read` は clang と ld が子プロセスの起動時に乱数を用意するために必要です。
  clang と ld.lld は一時ファイル名の生成に、msign は署名鍵の操作に乱数を使います。
- `ipc.server` は与えません。4 ツールはいずれも endpoint を提供しません。

## ゲストで最初の C プログラムを作る

Edit で次の内容を入力し、ホームフォルダーに `hello.c` として保存します。
同名のソースや実行ファイルがある場合は、空の作業フォルダーを使ってください。

```c
#include <stdio.h>
int main(void) {
  puts("Hello Kinako");
  return 0;
}
```

Terminal の msh で保存先に移動し、次のコマンドを1行ずつ実行します。

```sh
cat hello.c
export SDK=/libraries/mochios-sdk
export PATH="$SDK/bin:$PATH"
clang -O2 -o hello hello.c
```

`valid AdHoc ELF signature` が表示され、エラーなくプロンプトに戻ったら
`./hello` を実行します。`Hello Kinako` が表示されれば成功です。
この署名はゲスト内で開発中のプログラムを実行するためのものです。

コンパイルが失敗しても前の実行ファイルが残ることがあります。
エラーが出たら、表示された行を Edit で修正して保存し、再度コンパイルしてください。

### SDK 付属のサンプル

同じ Terminal で、出力先に同名の `sample` がないことを確認して実行します。

```sh
clang -O2 -o sample "$SDK/samples/hello/hello.c"
```

成功後に `./sample Kinako` を実行します。
期待する出力は `hello from mochiOS, Kinako` です。

`clang` が見つからないときは `ls /libraries/mochios-sdk/bin` と `echo $PATH` で
導入先と検索先を確認します。設定は現在のシェルだけに有効です。
標準の `gcc` は mBoot 接続が必要です。付属の `build.sh` は Bash 用であり、
標準の msh では使えません。

## 試験用 identity を含めない

`stage-development-tools.py --package` は `--test-identity` を拒否し、
パッケージ用ルートに証明書・鍵を置きません。E2E 用の identity は harness が
別入力として注入します。以前の System イメージ配置（`/system/developer`）は
`stage-rootfs.sh` から呼ばれなくなりました。

## ゲストでの検証結果（2026-12-30）

QEMU/KVM（1 GiB、2 vCPU、ネットワークなし）で、上記の初回設定用イメージを起動しました。
試験に使った開発用 MPKG の SHA-256 は
`648fab5dd1a1118a53be8e8a586ed761c04746625a46cc2fb926c13c519ca27e` です。
試験ごとに署名鍵が異なるため、この値は今回の成果物だけを識別します。

- 初回の導入は本人確認でタイムアウトし、`Permission denied` になりました。
  同じ VM で再実行し、各入力欄の切り替わりを待って承認すると `Installation complete.` が表示されました。
- Edit で作った `hello.c` をコンパイルし、リンク、署名検証、`Hello Kinako` の出力まで確認しました。
- `int main(void) { return }` と書いた `bad.c` に対する `clang -O2 -o hello bad.c` は
  `bad.c:1:25: error: expected expression` を返しました。既存の `./hello` は引き続き実行できました。
- 同じセッションで SDK 付属のサンプルもビルドし、`./sample Kinako` で
  `hello from mochiOS, Kinako` を確認しました。最後のメモリ記録は
  `exhausted=0 contiguous_failed=0` でした。

## 過去のビルドの検証記録

- `tests/test_development_tools_stage.py`: パッケージ配置と、mock の
  `mpack` / `msign` を使う生成フローを含む 9 件成功
- `services/posix/tests/development_tools_stage.py`: 既存の System イメージ配置
  8 件成功（後方互換）
- `bash -n scripts/mmake/stage-rootfs.sh` 成功
- `scripts/tests/image-applications-test.py`: 既存の `pkg` fixture 不足で 3 件失敗
  （この変更とは独立。stage-rootfs.sh は `pkg` を配置するが test fixture が
  古い）
- 開発用のパッケージ限定証明書を使い、`mmake development-tools-package` で
  実際の MPKG を作成し、`msign package verify` と SHA-256 の照合に成功。
  約190 MiBのため、既定の128 MiBのDataには配布ファイル単体も収まりません。
- 1 GiB の QEMU/KVM で msh の変数展開と PATH によるコマンド探索を確認。
- 2 vCPU、メモリ 1 GiB、Data 1 GiB、`DEVELOPMENT_DEFAULT_ACCOUNT=n` の
  `mmake image` で初回設定から管理者を作成し、署名済み 1.0.0 の導入完了を確認。
  使用した MPKG の SHA-256 は
  `6ea93775fef4b00a7f17aafddb7a67dba32ea7eb417c352334294cdfd42d9001`。
- 大きな実行ファイルを読み込む際の一時領域を実行前に返す変更後、上記と同じ
  MPKG を導入し、`/libraries/mochios-sdk/bin/clang --version` が
  `clang version 18.1.8`、`Target: x86_64-unknown-mochios` を表示して
  msh に戻ることを確認しました。
- 同じゲストで上記の PATH を設定し、hello.c のコンパイルを試すと、
  `fork-child` がユーザーモードのページフォルトで停止しました。
  この試験のメモリ枯渇カウンターは 0 です。導入した MPKG 内の Clang では
  RIP `0x48bf036` は POSIX クライアントの `request_frame::<256>` 内で
  スタックへ書き込む命令です。アドレスは上記の MPKG に限ります。
  コンパイル完了、リンク、サンプル実行は未確認です。

### 同じ条件での再試験（1 GiB、2 vCPU、KVM）

初回設定で作成した管理者で開発用 MPKG を導入し、上記の SDK と PATH を設定しました。
次の順序は、異なる大きさのツールを繰り返し起動した後のメモリ使用量も再現するためのものです。

```sh
ld --version
clang -O2 -c -o hello.o "$SDK/samples/hello/hello.c"
ls
clang -o hello hello.o
clang -### -O2 -o hello "$SDK/samples/hello/hello.c"
clang -O2 -o hello "$SDK/samples/hello/hello.c"
```

- MPKG `3d85ed60046426cf939aff0766daa29449ff6a52249084e550e6dc199acb3d98`
  で LLD 18.1.8 と hello.o の生成を確認。リンク時は msh が clang を起動できず、
  シリアルの物理ページ枯渇カウンターは 0 から 2 へ増加しました。
- 転送済みページを順次解放するランタイムを含む MPKG
  `4bb73c5c17e1ff45350d9240ba0d86e9f94f515465233fc15fae98844a058688`
  では同じ分割手順で clang が再起動し、ld が ld.lld の SIGKILL を報告しました。
  この時点の枯渇カウンターは 0 です。終了原因は未確定です。
- 一括実行では clang が別の clang を起動する構成を `-###` で確認しました。
  実行時に `exec: map ELF failed` と `posix_spawn failed: Not enough space` が出て、
  枯渇カウンターは 1 になりました。リンク完了と hello の実行は未確認です。

### ヒープ拡張と配布用 ELF の軽量化後

同じゲスト構成、同じコマンド順で、`hello.o` 生成後のカーネルヒープ確保量
（シリアルの `heap_bytes`）を比較しました。プロセスの常駐量やピーク値とは異なります。

| 条件 | 確保済みヒープ（バイト） | 一括実行が停止した段階 |
| --- | ---: | --- |
| 変更前 | 205651968 | 子プロセスの ELF 配置 |
| ヒープを段階的に拡張、同一 MPKG | 142868480 | 子プロセスの ELF 配置 |
| 上記に加えて配布用 ELF を軽量化 | 103284736 | リンク |

軽量化後の MPKG の SHA-256 は
`6d7fc6b52a8b597981c50cc079d0e6a0411d3e81160f84ff56df25c45a89911b` です。
一括実行の終了まで物理ページ枯渇は 0 回でした。分割・一括ともに ld.lld が
SIGKILL で終了しました。この版の ld.lld は一時ファイル名の生成で
`arc4random` を使い、`getentropy` が失敗すると `raise(9)` を呼びます。
この MPKG の ld.lld は `system.random.read` を要求していません。
