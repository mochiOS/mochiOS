# 通常PATHの開発ツール（321）

`mmake menuconfig`のUserlandで「Build and install native development tools」を
有効にすると、`mmake run` / `mmake image`は`development-tools`を経由して必要な
ツールをビルドし、その後`/system/developer`へ配置します。既定値はnです。
無効時はLLVMのダウンロード・構成・ビルドを実行しません。

LLVM 18.1.8の公式ソースを固定SHA-256で検証し、ホスト用TableGen、mochiOS用の
libc++ / libc++abi / libunwind、Clang / LLDとresource headersを順に生成します。
ldとmsignもmochiOS用にビルドし、msignのDeveloper CA通信機能は含めません。
既存のSDK・移植パッチ・クロスビルドスクリプトを使用します。

同じUserland内の`USER_DEVELOPER_TOOLS_JOBS`で並列数を設定できます（既定2）。
並列数だけを変えてもLLVMを再ビルドしません。`mmake -v development-tools`で
この処理だけを実行し、詳細ログを表示できます。初回は大きなソース取得とビルドが必要です。

`out/llvm-port/state/`に段階ごとの入力・出力状態を保存し、変更がなければCMakeや
Cargoを再実行しません。生成物の欠落も毎回確認し、必要な段階から復旧します。
既存の未管理LLVMソースディレクトリは上書きせず、エラーにします。

| 入力 | イメージ内 |
| --- | --- |
| out/newlib-port/sdkのCRT・script・runtime・標準ライブラリ・headers | /system/developer/lib、sysroot |
| out/llvm-port/build-target/bin/clang-18、bin/lld | /system/developer/bin/clang、ld.lld |
| out/llvm-port/build-target/lib/clang/18/include | /system/developer/lib/clang/18/include |
| out/rust-std/target/x86_64-unknown-mochios/releaseのld、msign | /system/developer/bin/ld、msign |

`/system/bin`のclang・ld.lld・ld・msignは相対symlinkです。LLVMのrealpathと、runtimeが
起動時に保持するgetexecnameのcanonical pathにより、既存driverの隣接SDK検出を使います。
カーネルへSDKの配置、PATH、サービス名の知識は追加しません。

配置は`scripts/mmake/stage-development-tools.py`へ共通化しました。SDKは生成・再生成せず、
既存manifestのversionと内容を維持します。compiler_runtimeのlibgcc / compiler-rt選択は
ldと同じファイル名を使います。欠落・空入力、不正なmanifest、異なるarchitecture、
ELF interpreterを要求するtool、既存の配置先との衝突は公開前にエラーとします。
ELF64 / x86_64 / staticの検査はbuild profileの確認であり、出所の認証やCapability付与ではありません。

SDKとresource headersだけをコピーし、入力tree外へのheaderリンクやディレクトリへのリンクを
取り込みません。既存のtool pathを上書きせず、配置途中の失敗では自身の出力を回収します。
umask 077でもSDKのdirectoryは0755、toolは0755、それ以外のfileは0644です。

msignはオンライン証明書取得を省いた既存実装のnative buildを使用しました。
ネットワーク依存を含むmsignのnative移植、C++ SDKの配置、実行時の共通署名検証と
保護されたCLI / GUIのCapability同意、完全POSIX互換性は引き続き必要です。

配置の5試験、stage-rootfs.shの構文確認とrootfs-stageのdry-runが成功しました。
記録は`out/checks/mochios-development-tools-321-host.log`と同接頭辞のdry-run.logです。
native_clang_driverは既定で通常PATHを使い、診断SDKだけを明示するときは
`--tool-directory PATH`を指定します。clangへSDKやtargetの追加引数は渡しません。

通常Dockから開いたTerminal / mshで、ツールの絶対パスやMOCHIOS_SDKを指定せずに
native_clang_driverの全gateが成功しました。clangのtarget取得14,424ms、
compile / link / 自動署名 / msign verify 105,946ms、全試験211,024msでした。
./mainの正確なstdoutと終了値37、compile / link失敗後の旧ELFのbyte一致、
msignによる改変拒否、cleanupとprompt復帰を確認しています。負荷やcache条件を
揃えていないため、319の診断配置との性能比は主張しません。
画面はout/checks/mochios-development321-complete.png、入力と結果は
out/checks/mochios-development-tools-321-artifacts.jsonです。

検証VMを停止し、解析プロセスの復帰処理を終えました。一時probeだけを撤去して通常イメージを
再生成し、既存実行体・SDK・toolの398ファイルと4つのsymlinkをimageから読み戻して照合しました。
提供SDKの入力hashは変わらず、probeの不在と配布成果物6件のchecksumも確認しました。
記録は同接頭辞のreadback.jsonとnormal-image.logです。製品の393ファイルと4リンクは保持しています。

## 実行ファイルを結び付けたpackage情報（330）

開発ツールを配置するとき、system/packages/development-tools/manifest.tomlも生成します。
package IDはorg.mochios.development-tools、kindはbinaryです。4つのbinary entryは
system/developer/bin内の実際のパスを選び、それぞれのfile entryへ結び付けます。
fileにはコピー後の全bytesのSHA-256、size、0755のmodeを記録します。
ELF headerとloadable segmentの検査もコピー後に行い、入力の事前検査だけには依存しません。

供給されたSDKのmanifest.tomlは元のままコピーし、OSのpackage情報とは別に保持します。
SDKの生成・再生成やファイル書換えは行いません。package情報だけで信頼やgrantは作らず、
stage-rootfsが既存のmsign package built-in-recordを実行して検証recordを生成します。
それをimmutableなSystem generationから既存のverified_manifestとCatalogが認証します。

要求権限は、既存のnative compiler試験で使ったfs.read.all、fs.write.tmp、fs.write.user、
ipc.client、ipc.server、process.spawn、system.random.readを明示します。
これはmshのidentityやtrusted prompt roleを与えるものではありません。
各toolを更に小さいgrant setで動かす試験は別途必要です。

既存のpackage・SDK・command aliasの上書きを拒否します。途中の公開で失敗したときは、
今回公開したSDK、packageとaliasだけを回収し、他のpackageは保持します。
umask 077でもpackage directoryは0755、manifestは0644です。

配置8件、既存の認証・schema・署名・brokerの53件、実際の4ツールを使う1件と、
配置済み38 manifestのschema検査1件、計63件の
host試験が成功しました。実tool試験は既存msignで生成したrecordを本番のresolverとCatalogで
認証し、元codeの受理と改変・切詰め・追記の拒否、manifest差し替えの拒否を確認します。
コピー後の非LOAD trailerを含む計測、公開失敗時の回収と既存package保持も検査しています。
記録はout/checks/mochios-installed-tools-330-のstage-host.log、host.log、real-host.logです。

今回は配置処理と認証metadataの変更です。kernel / IPC / libc / runtimeの境界は変えておらず、
KVMは起動していません。この新packageのidentity・grantで4ツールを実行した証拠や、
通常exec全体への共通署名認可の接続が済んだ証拠とは扱いません。完全POSIX環境のgoalも継続します。
通常イメージにはmanifestとverificationの2ファイルだけを追加し、検証対象403ファイルと
4つのcommand linkを読み戻して照合しました。既存の実行ファイル、SDKとkernelは不変です。
6成果物のchecksumも確認し、記録は同接頭辞のnormal-image.logとreadback.jsonにあります。

## 開発サンプルと試験用署名identity

`USER_INSTALL_DEVELOPER_TOOLS=y`のとき、`stage-development-tools.py`はSDKと4つのtoolに
加えて、`tools/devkit`のサンプルと公開済みの開発用署名fixtureを`/system/developer`へ
同じ原子配置で収録します。入力の欠落・空ファイル・不正なbase64・Developer Certificate v1
でない証明書は、公開前にエラーになります。

| 入力 | イメージ内 | mode |
| --- | --- | --- |
| `tools/devkit/samples/hello/` | `/system/developer/samples/hello/` | 0644、`build.sh`のみ0755 |
| `fixtures/development/developer.cert.b64`（base64を復号） | `/system/developer/test-identity/developer.cert` | 0644 |
| `fixtures/development/developer.key` | `/system/developer/test-identity/developer.key` | 0600 |
| `fixtures/development/root.pub` | `/system/developer/test-identity/root.pub` | 0644 |
| `fixtures/development/issuer.pub` | `/system/developer/test-identity/issuer.pub` | 0644 |
| 上記の説明 | `/system/developer/test-identity/readme.md` | 0644 |

`test-identity`は開発イメージと試験専用です。fixtureの`root.key`と`issuer.key`は
イメージへ配置しません。`developer.cert`は`msign identity import --certificate`が
そのまま読める正規のraw bytesで、identityの鍵と証明書の対応はimport時にmsignが検証します。
`root.pub`は開発用Root公開鍵であり、製品イメージの信頼設定には使いません。
keyは0600で配置されるため、一般ユーザーが使う場合はrootのstoreへimportするか、
自分の作業ディレクトリへ0600のままコピーしてから実行してください。

## 有効化と版の管理

既定はnです（`build/defaults.config`の`USER_INSTALL_DEVELOPER_TOOLS=n`、
`USER_DEVELOPER_TOOLS_JOBS=2`）。イメージが肥大するため既定をyにしません。有効化は
`mmake menuconfig`のUserlandで「Build and install native development tools」を選ぶか、
`.config`へ次を設定して`mmake image`（または`mmake run`）を実行します。

```text
USER_INSTALL_DEVELOPER_TOOLS=y
USER_DEVELOPER_TOOLS_JOBS=2
```

無効時はLLVMの取得・ビルドと`/system/developer`への配置を行いません。開発ツールの版と
構成はリポジトリで固定します。LLVMは18.1.8の公式ソースを固定SHA-256で検証し、
`tools/devkit/sdk/sources.lock.json`はSDKのgit/SDK入力とpatch checksumを記録します。
SDKのversionと内容は供給された`manifest.toml`を維持し、ステージ時に生成・書換えません。
`binaries/coreutils`の`pkg`は`/system/bin/pkg`として同じrootfsへ配置されます。

## ゲストでのビルドと実行

開発ツール有効のイメージでTerminal / mshを開き、次を実行します。

```sh
/system/developer/samples/hello/build.sh
```

`build.sh`は`/system/developer/bin/clang`（`CC`で上書き可能）を使い、SDKやtargetの
追加引数を渡しません。clang driverが自身のrealpathに隣接するSDKを検出します。
`/system`は不変のSystemイメージなので実行ファイルは`${TMPDIR:-/tmp}/hello`へ出力し、
成功時だけそれを実行します。`OUTPUT`で出力先を変更できます。compilerがない場合、
compile / linkが失敗した場合、実行ファイルが生成されなかった場合は非0で終了します。

署名identityを使う場合は、専用のstoreへimportしてから未署名MPKGを署名します。

```sh
msign identity import test-dev \
  --certificate /system/developer/test-identity/developer.cert \
  --key /system/developer/test-identity/developer.key
msign package sign-auto /tmp/Example.mpkg --identity test-dev
```

## 未対応事項

- `mpack`はホストツール（`out/build/os/host-tools`）としてのみビルドされ、
  mochiOSターゲット向けの成果物は現時点でありません。ゲスト内でMPKGを作るには、
  まず`tools/devkit`の`mpack`をtarget向けにビルドする構成が必要です。
- Rustコンパイラと`cargo`はゲストイメージに含みません。
- C++ SDK（libc++ / libc++abi / libunwind）の配置は未対応です。
- `test-identity`は開発用の公開鍵・秘密鍵であり、製品の信頼境界ではありません。
- `msign package verify --root-public-key`は現行実装では証明書のissuer公開鍵を要求します。
  ゲストには`test-identity/issuer.pub`を配置するため、この試験用identityで署名したMPKGの
  検証は可能です。`root.pub`はRoot鍵であり、Developer Certificateの直接検証には使えません。

`scripts/mmake/stage-development-tools.py`の構文確認と、既存の`development_tools_stage.py`
（`stage_tools`の4引数呼び出し）で後方互換性を確認しています。イメージビルドとVM実行は
未実行です。
