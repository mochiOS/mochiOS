# mochiOS Package Format

この文書を `.mpkg` のコンテナ形式、manifest、署名、配置規則の正本とします。
証明書の wire format、信頼境界、失効および Root ローテーションは
[mochiOS の証明書と署名検証](certificates.md)を参照してください。

## 1. 現行バージョン

現行実装は MPKG v1 です。コンテナは 32 bytes の MPKG header と、無圧縮の
ustar stream で構成します。Zstandard を示す compression 値 `1` は header の
予約値として解析できますが、`signature.service` と `package.service` は
`ENOTSUP` で拒否します。

## 2. MPKG header

整数はすべて little-endian です。

```text
Offset  Size  内容
0x00    4     magic: "MPKG"
0x04    2     major version: 1
0x06    2     minor version: 0
0x08    2     header size: 32
0x0a    1     compression: 0
0x0b    1     flags: 0
0x0c    8     tar stream の byte 数
0x14    12    reserved: すべて 0
```

magic、version、header size、flags、reserved、実際の tar stream 長が一致しない
パッケージは拒否します。

## 3. コンテナ構造

```text
manifest.toml
signatures/
|-- manifest.sig
`-- developer.cert
payload/
|-- root/
`-- bundle/
```

必須ファイルは次の 3 個です。

- `manifest.toml`
- `signatures/manifest.sig`
- `signatures/developer.cert`

v1 は Root から Developer Certificate への 1 段だけを扱います。
`signatures/chain/`、および上記以外の `signatures/` 内エントリは拒否します。

## 4. ustar 制約

現行 parser が受理する typeflag は通常ファイル (`0` または NUL) と
ディレクトリ (`5`) だけです。symlink、hard link、device、FIFO、PAX、GNU 拡張は
拒否します。

各 path は UTF-8 の相対 path とし、次を拒否します。

- 空 path、絶対 path、末尾 `/`
- `.` または `..` segment
- `//`、backslash、NUL
- 同じ byte 列の path の重複
- `manifest.toml`、`signatures/`、`payload/` 以外の top-level entry

現行 parser は Unicode normalization や case folding を行いません。したがって
package producer は path に ASCII を使うべきです。

tar の uid、gid、uname、gname、mtime はインストール属性に使用しません。
mode は manifest の `[[file]].mode` を使います。

## 5. manifest.toml

現行 parser がインストールと Capability 解決に使用する基本形式は次です。

```toml
format = 1

[package]
id = "org.example.tool"
name = "example-tool"
version = "1.0.0"
vendor = "Example Developer"
kind = "binary"
architecture = "x86_64"
abi = "mochios-1"

[[file]]
id = "main"
path = "$/example-tool"
digest = "sha256:0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"
size = 123456
mode = "0755"

[[binary]]
path = "/bin/example-tool"
file = "main"
kind = "application"
requires = ["process.basic"]
```

`package.id`、`package.name`、`package.version` は必須です。`package.id` は小文字の
逆 domain 形式を使用します。`package.kind` は `binary` または `application` です。
kind がない古い manifest は binary として扱います。

`[[file]]` は少なくとも 1 個必要です。各 entry の `path`、`size`、完全な
SHA-256 digest、mode と payload を照合します。manifest にない payload 通常
ファイル、および payload がない `[[file]]` は拒否します。mode は `0o000` から
`0o777` だけを許可し、setuid、setgid、sticky bit は拒否します。

`[[binary]].requires` はその binary の必須 Capability 一覧です。現行 v1 には
optional request の表現はありません。1 個でも Developer Certificate の
`allowed_capabilities` または Binary Policy を超える場合、起動時の Capability
解決全体を拒否します。

### Native共有ライブラリの依存宣言

別packageのnative libraryを承認する場合、利用側の署名済みmanifestに次を記録します。

```toml
[[library_dependency]]
package = "org.example.runtime"
developer = "org.example.developer"
subject_key_id = "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"
provenance = "verified-package"
abi = "example-runtime-1"
```

5項目すべて必須です。`subject_key_id`はinstall recordの署名鍵IDと同じ32 bytesを64桁の
hexで表し、`sha256:` prefixは付けません。`provenance`は`built-in`、`verified-package`、
`development`のいずれかです。built-inの場合もdeveloper / key / provenanceを照合します。
未知の項目、同じ項目の再指定、同一packageの依存宣言の重複、不完全な宣言は拒否します。

この宣言は依存先packageが公開する`kind = "library"`のbinary群と、そのpackageが明示した
library依存を承認します。通常のdata file、applicationやserviceのbinaryをlibraryとして
承認するものではありません。各libraryには、そのpackage自身の`[[file]]`への`file` IDと
一致するインストール先が必要です。利用側は依存先の`[[binary]]`や`[[file]]`を複写しません。
一つの共有packageを複数アプリから参照でき、同じpathを複数packageが所有する登録を避けられます。

依存先はinstall recordと同一のmanifest snapshotを認証してから使います。宣言したpackage ID、
developer、鍵ID、provenance、ABIの一致と、利用側がarchitectureを指定した場合はその一致を
確認します。providerのversion更新後もこれらが一致すれば、利用側のmanifestを変更せずに
更新後の認証済みfile digestを使えます。ABIや鍵の変更には利用側の承認の更新が必要です。
同一packageを一回の起動中に再読込せず、循環・共有依存も同じsnapshotを使います。
別の経路から同じpackageに異なる制約が指定された場合も、その制約を省略せず照合します。

実際のlibraryはcallerの読み取りscopeから取得し、捕捉済みbyte列を当該packageのsize / digestと
比較します。別packageのCapabilityや実行identityを利用側へ加算しません。依存先を自動で
download / installする機能はこの宣言には含めず、未installなら起動時に`ENOENT`を返します。
認証・ABI・内容の不一致は`EACCES`、export pathの所有の重複は`EEXIST`で拒否します。
認可graphはrootを含む256 package、8192 libraryを上限とし、超過は`E2BIG`を返します。
これは認可するmetadataの上限で、実際にlinkするELF scopeの制約とは別です。

### 5.1. 読み取り専用リソース

`library_dependency`の意味は変更しません。データ公開と利用は別に宣言します。
providerは署名対象の既存file IDを、インストール先と独立した論理名へ対応付けます。

```toml
[[resource_export]]
name = "font-data-v1"
files = { "sans/regular.ttf" = "font-regular" }
```

consumerはproviderのidentityとexportを固定し、実際に利用するbinaryでaliasを選択します。

```toml
[[resource_dependency]]
alias = "system-fonts"
package = "org.example.fonts"
developer = "org.example.publisher"
subject_key_id = "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"
provenance = "verified-package"
abi = "font-assets-1"
export = "font-data-v1"

[[binary]]
path = "/applications/Example.app/entry.elf"
kind = "application"
file = "entry"
resource_dependencies = ["system-fonts"]
# 自packageのexportも、このbinaryで明示的に選択できます。
resource_exports = ["shared-data"]
```

上記のfile IDとexportは各package自身で別途定義します。aliasやexportを未定義のまま
選択したmanifestは無効です。自packageの選択済みexportは`export-name/論理名`として
公開します。application.entryに一致するbinaryでは、application.resourcesとiconも
従来のbundle相対名で公開します。実行ファイルはデータとして公開しません。
`msign package bind-built-in`も、実際のentry配置に基づいて宣言済みassetを計測し、
file記録を追加します。旧版のcode-only manifestは起動を維持しますが、未計測assetへの
新しい読み取り権限を作りません。リソースを使うには再bindしたmanifestが必要です。
絶対論理名、空・dot・dotdot要素、逆斜線、制御文字、重複、file/directory衝突を拒否します。

起動時の認証済みcatalogからnative tokenを作り、準備済み実行イメージのSHA-256と
publisher identityへ結び付けます。一般IPCや環境変数からtokenを作るAPIはありません。
コードとデータで同じproviderを使う場合は同一の認証済みsnapshotを使い、データ専用の
依存からproviderのコード依存やCapabilityを取り込みません。署名付きstandalone実行から
インストール済みリソース権限を作ることもしません。

ファイルを開く際は全path要素でsymlinkを拒否し、regular fileのsizeと捕捉したbyte列の
SHA-256を起動時snapshotに照合します。更新で旧データが失われた場合は失敗し、新版へ
フォールバックしません。返す参照にWRITE/CONTROL権限はありません。

AppCoreでは次のAPIを使います。すべての公開関数にRustdocがあります。

```rust,no_run
let app = appcore::Bundle::main()?;
let icon = app.open("appicon.png")?;
let fonts = appcore::Bundle::dependency("system-fonts")?;
let font = fonts.open("sans/regular.ttf")?;
let directory = fonts.directory()?;
// directoryを使い終えるまで保持します。
let path = directory.path();
```

C/C++では`<mochi/bundle.h>`の`mochi_bundle_check`、`mochi_bundle_open`、
`mochi_bundle_directory_open/close`を使います。ファイルは通常のread-only/CLOEXEC FDです。
ディレクトリviewは通常のopen/stat/opendir/read-only mmapと同じfilesystem objectを使い、
realpathもview内の綴りを保ちます。viewはprocess内の所有tokenの寿命まで有効です。
破棄後のpathを再利用しません。fork子ではviewを無効にし、execをまたいで維持しません。
子へ渡す場合は明示的なread-only file参照か、子自身の正規の起動宣言を使います。

動的ELFのreplayed execでは、brokerが再構成した実行imageを検証した後、
子自身の署名済みresource宣言に対応する参照を返します。runtimeはFD更新と同じ
atomic image-context commitで新しいBundle参照を設置し、失敗時は受信参照を閉じます。
旧来の静的exec経路では以前のBundle参照を除去し、親の権限を流用しません。
既存のattachmentなし認可応答は維持し、新runtimeだけが新opcodeを使用します。
新SDKの動的execには対応する新brokerが必要です。

ホストpreviewにnative起動権限はないため、AppCore APIはUnsupportedを返します。
ホストの任意pathや環境変数を信頼済みbundleとして扱いません。

実装上限は、一つのcatalogで8192 file binding、256 package、128 MiB/file、
256 MiB/serialized tree、8192 files/tree、32768 nodes/treeです。filesystem全体で
metadata込み512 MiBを保守的に計上し、最後の参照で回収します。process内のviewは64個、
brokerのlive startup tokenは256個・合計65536 bindingまでです。超過時はエラーを返します。

このAPIの導入は既存リリース済みSDKの差し替えや公開を意味しません。新しいC関数を使う
nativeアプリには、更新済みsyscalls runtimeとheaderを含めて再ビルドしたSDKが必要です。
WebKitのhelper配置・権限宣言と実際の画面表示は別途接続・検証する必要があります。

## 6. payload path と配置先

`[[file]].path` には、明示的な絶対配置先または `$/` 形式を使用します。

### binary

```text
path = "$/tool"
container: payload/root/bin/tool
install:   /bin/tool
```

```text
path = "/system/services/example.service"
container: payload/root/system/services/example.service
install:   /system/services/example.service
```

binary package の配置先は次の prefix に限定します。

- `/bin/`
- `/libraries/`
- `/binary/services/`
- `/binary/resources/`
- `/system/services/`

### application

```text
[package]
name = "Example"
kind = "application"

[[file]]
path = "$/entry.elf"
```

この場合の container path は `payload/bundle/entry.elf`、配置先は
`/applications/Example.app/entry.elf` です。application package は
`/applications/` の外へ配置できません。生成後の絶対 path についても空 segment、
`.`、`..`、backslash を拒否します。

### Linux application

Linux applicationも`kind = "application"`として格納し、ABIを
`mboot-linux-1`に固定します。実行可能ファイルをmochiOSから直接起動せず、署名済み
payloadに含まれるread-only SquashFSを`linux.service`がmBootへ転送します。

```toml
[package]
id = "org.example.editor"
name = "Editor"
version = "1.0.0"
vendor = "Example Developer"
kind = "application"
architecture = "x86_64"
abi = "mboot-linux-1"

[linux]
entrypoint = "/usr/bin/editor"
rootfs_file = "linux-rootfs"
writable_paths = ["/usr/share/editor", "/var/lib/editor"]
portal_read_paths = ["/applications", "/home/$USER/Develop"]
portal_write_paths = ["/home/$USER/Develop"]

[[file]]
id = "linux-rootfs"
path = "$/rootfs.squashfs"
digest = "sha256:0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"
size = 12345678
mode = "0644"
```

`entrypoint`と`writable_paths`は正規化済み絶対pathだけを許可します。`/bin`、
`/sbin`、`/lib*`、`/usr/bin`、`/usr/lib`、`/dev`、`/proc`、`/sys`、`/run`、
`/tmp`、`/home`、`/mochios`は永続書き込み対象にできません。重複または親子関係に
ある`writable_paths`も拒否します。

mBootはrootfsを`/bin/mboot/<bundle-id>/rootfs.squashfs`へdigest付きで一度だけ
stageし、bundleごとのmount/PID/IPC/UTS/network namespaceと専用Xvfbで起動します。
processはUID/GID 65534へ降格し、rootfsとOverlayFSは`nosuid`でmountします。
`/home/user`と宣言済みpathだけがOverlayFSとなり、upper/work directoryは
`/libraries/users/<USER>/mboot/<bundle-id>/`に保存されます。その他のrootfsは
read-only、`/tmp`はprocess終了時に破棄されるtmpfsです。

package内に置かれた`/mochios`は信頼せず、空のread-only tmpfsで必ず隠してから、
許可済みdirectoryだけを同じ絶対pathの`/mochios`以下へ個別にmountします。
`portal_read_paths`と`portal_write_paths`は、`/mochios`以下へ公開するmochiOS側の
directoryを宣言します。`$USER`はログイン済みuser名にだけ置換されます。readは
`/applications`、`/libraries`、`/home/$USER`以下、writeは`/home/$USER`以下だけを
宣言できます。

service-managerによるsession/sender/path検証と、`secure-ui.service`の一回限りの
directory grant画面を通過したread-only directoryは、`linux.service`がsymlinkと
特殊fileを拒否しながらmBootのinstance専用stagingへ転送します。mBoot側でもgrant
rootから外れるentryを拒否し、転送完了後にそのdirectoryだけをread-only bind mount
します。未許可または同期未完了のhost filesystemをbind mountすることはありません。

write grantは`/home/$USER`の直下ではなく、その配下のdirectoryだけに限定します。
Linux process終了後、mBootはgrant directoryの完全なsnapshotを`linux.service`へ返し、
mochiOS側は同じ親directory内の一時treeへ全entryを復元します。一時treeが完成した後だけ
backup付きrenameで元directoryと置換するため、途中失敗時は元directoryを維持して
write-backを再試行します。fileの追加・更新だけでなく、削除とrenameもsnapshot差分として
反映されます。symlink、特殊file、grant外path、上限超過は両側で拒否します。

## 7. 署名

ダイジェストは SHA-256、署名は Ed25519 に固定します。
`manifest.sig` は次の byte 列に対する 64 bytes の署名です。

```text
"mochios-mpkg-manifest-v1\0"
|| SHA-256(manifest.toml の正確な byte 列)
```

`developer.cert` は `MCER` v1 の Developer Certificate です。検証順は次です。

1. MPKG header、ustar、Developer Certificate の構文を検証
2. 埋め込み Offline Root で同期済み Trust Snapshot を検証
3. Trust 内の active/retired Issuer で Developer Certificate を検証
4. Snapshot と Certificate の validity、key usage、Package ID scope、失効 serial を検証
5. Developer 公開鍵で `manifest.sig` を検証
6. manifest と全 payload の size、SHA-256 を照合

`package.service` は呼出元が添付した読み取り専用FileHandleから、root所有・0700の
`/var/lib/package-transactions`配下へMPKGを固定します。署名検証と展開はこの専用コピーを
使用し、呼出元のパスを開き直しません。保存先と親directoryのroot所有・mode・symlinkを
検査し、承認後にもMPKG全体のSHA-256を再照合します。既存packageの管理directoryと
manifest／verification recordにもroot所有・他ユーザーによる書込不可の検査を行います。

## 8. インストールと有効化

署名、manifest、全 payload、配置先、mode、既存 path との衝突を、書き込み開始前に
検証します。`/system/packages` は image に含まれる built-in package 専用で、Store
などから追加した package の管理情報は Data root の `/var/lib/packages` に置きます。
同じ Package ID の built-in package は追加・更新・削除できません。

AppStoreと`mpk install`／`mpk update`／`mpk remove`は、共通の
`mochios-package-client`から次の手順を使います。

1. 認証済みbrokerからpackage.serviceのSEND専用endpointを取得し、入力ファイルを明示的に添付します。
2. package.serviceがMPKGを固定・検証し、操作・Package ID・version・publisher・MPKGのhash・既存recordのhashを持つnative transaction objectを返します。
3. capability.serviceがそのobjectから内容を取得し、共通の管理者認証へ渡します。GUIはsecure-uiのウィンドウ、mshはTerminalの保護された入力欄を使います。AppStoreは選択したreleaseのID・version・SHA-256との一致も要求します。
4. 変更直前にpackage.serviceが同じobjectの承認をbrokerで一度だけ消費します。送信元Process/image・UID・ログインセッション・policy generation・期限を再検査します。
5. 既存recordとMPKGのhashを再照合してから、以下の配置・更新・削除を行います。

承認は別のpackageや別processへ使い回せません。旧式・versionedのパスだけを渡す変更RPCは
拒否し、UID 0や`package.install`等のCapabilityだけでは変更を許可しません。
取消・失敗後の自動再試行は行いません。transactionには件数・容量・期限の上限があり、
最終参照解放・送信元終了・期限切れで専用コピーを回収します。一覧取得には `package.inspect` が必要です。
Terminal での `sudo pkg list` は管理者の本人確認を経て実行します。

新規インストールは更新・削除と同じ保護領域を使います。記録形式は新規が
`MPKGIN01`、更新が `MPKGUP01`、削除が `MPKGRM01` です。

1. 配置先の重複、ファイル同士の親子関係、既存の配置先を検査します。
   親ディレクトリは順に作成し、各段階で所有者と権限を確認します。
2. 保護領域に `O_CREAT | O_EXCL` でファイルを作成し、同期後にノードとサイズ、
   SHA-256 を照合します。新規作成時の書き込み権限には標準の 0022 マスクを適用します。
3. 全件の記録と `pending` を同期してから、ハードリンクで payload、検証記録、
   manifest、該当する場合はアプリ内の manifest を順に配置します。既存名は上書きしません。
4. Linux バンドルの場合は linux.service に準備を依頼します。Capability の索引更新後に
   `committed` を作成して同期します。確定リンク作成後の同期に失敗した場合は、
   再照合と再同期を含む復旧が成功したときだけ成功を返します。

未確定なら配置先と保護領域のファイルの同一性を全件確認し、配置済みのリンクを逆順で
外します。確定後は全件が記録と一致することを確認して保護領域を清掃します。
空の親ディレクトリは残る場合があります。linux.service が別途展開する rootfs は
この記録の対象外です。

更新は既存 `verification.bin` の Package ID、Developer ID、subject key ID が新しい
package と一致する場合だけ許可します。更新先と同じ Data 上の
`/var/lib/package-transactions/update`（root 所有、0700）に新ファイルを置きます。
旧版と新版の対象ごとに配置先、ノード、モード、グループ、サイズ、SHA-256 を記録します。
所有者は root に限定し、グループや他ユーザーが書き込めるファイルは更新できません。
記録の上限は 4 MiB です。チェックサムは書き込み破損の検出に使い、記録の信頼性は
ディレクトリの所有権と権限で確保します。

1. 記録を同期し、同じ記録へのリンク `pending` を作成して同期します。
2. 旧ファイルへのハードリンクを全件確保して同期します。配置先を先に削除せず、
   置換元と置換先を検査する条件付き rename で順に置き換えます。
3. 変更を同期し、Capability の索引更新が成功したら `committed` を作成して同期します。
4. 復旧時は全件を照合し、確定前なら旧版に戻し、確定後なら新版を維持します。
   不一致があれば推測で上書きせずエラーにします。後片付けでは `pending` を先に消し、
   同期後に `committed` を消します。

準備途中の失敗では未公開ファイルを回収します。稼働中の巻き戻しでは、復元後に
Capability が索引の再読込を確認するまで記録を保持し、次の変更前に再試行します。
確定と同期が成功した後の清掃失敗はログに残し、更新自体は成功として返します。

起動時は Capability が Data を索引に加える前に package.service が復旧します。
電源断などで Data が読み取り専用なら書き込みを行いません。導入・更新・削除の記録が残っている間は
組み込みパッケージだけを索引に使います。標準のオフライン修復後、次の書き込み可能な
起動で復旧します。保護された Data を自動的に書き込み可能にする処理はありません。

現行 v1 では配置先一覧が変わる更新と Linux application の
更新を拒否します。

削除には有効なインストール記録が必要です。組み込みパッケージと Linux application は
削除できません。更新と同じ保護領域と同期順序を使い、削除専用の記録 `MPKGRM01` に
対象ファイルとインストール記録を列挙します。AppStore の自動更新設定がある場合は
同じパッケージの manifest と組にして記録します。

全件の退避リンクを同期した後、対象のノードが一致する場合に限りリンクを外します。
確定前の中断では欠けたファイルを退避リンクから戻し、確定後は削除状態を維持して
退避リンクを回収します。復旧時に内容や所有者が異なる場合は処理を中止します。
以前の方式で残った `.mochi-remove` ファイルは名前だけで復元・削除しません。

## 9. verification.bin

`verification.bin` は `mochios-signature-protocol` の `VERIFIED` message を
`request_id = 0` で encode したものです。次を保持します。

- developer ID
- certificate serial
- subject key ID
- verified package ID
- certificate が許可した Capability 一覧
- manifest digest
- package digest

これは package payload の代替署名ではなく、`signature.service` の検証結果を
`capability.service` へ引き渡す内部 record です。

## 10. 開発ツール

workspace に登録された `tools/devkit` の `msign` を使用します。

```text
msign key generate
msign certificate issue
msign certificate inspect
msign package sign
msign package verify
```

従来の Kome 用 `msign keygen`、`msign sign`、`msign verify` は互換性のため残して
あります。開発 fixture は `tools/devkit/fixtures/development/` にあり、製品用 Root
秘密鍵は repository や通常 build 環境へ置きません。

サンプルMPKG生成器は一時鍵を生成しません。署名前のコンテナだけを決定的に作り、
`msign package sign`が開発用Developer Certificateと対応する鍵で署名します。

Linux application用の未署名containerは`mpack linux`で生成できます。APT package、
単体Linux binary、既存rootfs directoryのいずれか一つをsourceにします。

```sh
mpack linux \
  --bundle-id org.example.editor \
  --name Editor \
  --version 1.0.0 \
  --vendor 'Example Developer' \
  --apt-package editor \
  --entrypoint /usr/bin/editor \
  --writable-path /usr/share/editor \
  --writable-path /var/lib/editor \
  --icon appicon.png \
  --output Editor.mpkg
```

APT形式ではhostの`apt-get`と`dpkg-deb`、全形式で`mksquashfs`が必要です。生成物は
通常のMPKGと同様にDeveloper Certificateで署名してからインストールします。

## 11. 未実装事項

- Zstandard 展開
- 配置先一覧を変更する upgrade と Linux application の upgrade、uninstall
- MPKG 内に埋め込む任意の証明書 chain
- OCSP
- Unicode normalization と case-fold collision 検査
- optional Capability request
- Linux applicationのnetwork、clipboard、device Capability portal

これらは現行 v1 の成功条件として扱いません。

## Signed executable exports

Executable declarations are separate from read-only resource bundles. They
permit selecting code; they do not grant filesystem directories, a provider's
capabilities, or permission to execute without the existing execution policy.

A provider exports an existing, signed native `application` binary:

```toml
[[executable_export]]
name = "worker"
binary = "/libraries/example/worker"
```

The binary must have an existing `file` binding with a SHA-256 digest and mode
`0555` or `0755`. Linux entry points, privileged capability profiles, writable
public executables, and unbound files cannot be exported. The installed root
must still be a regular, publicly executable/readable file; symlinks in any
component are rejected when code is captured.

Consumers pin external providers and select the alias per binary:

```toml
[[executable_dependency]]
alias = "engine-worker"
package = "org.example.engine"
developer = "org.example.publisher"
subject_key_id = "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"
provenance = "verified-package"
abi = "engine-1"
export = "worker"

[[binary]]
path = "/applications/Example.app/entry.elf"
kind = "application"
file = "entry"
requires = ["process.spawn", "ipc.client", "ipc.server", "system.random.read"]
executable_dependencies = ["engine-worker"]
# Own-package helpers also require explicit selection:
# executable_exports = ["indexer"]
```

AppCore provides the native-only, documented `appcore::process` module:

```rust,no_run
use appcore::process::{Command, Executable, Stdio};
use std::io::Read;
let executable = Executable::dependency("engine-worker")?;
// Executable::main("indexer") selects an explicitly enabled own export.
let mut child = Command::new(executable)
    .arg("--example")
    .stdout(Stdio::Piped)
    .spawn()?;
let mut text = String::new();
child.stdout.take().unwrap().read_to_string(&mut text)?;
let status = child.wait()?;
# Ok::<(), std::io::Error>(())
```

Selection uses launcher-installed authority bound to the measured caller and
its publisher, never argv, an environment variable, or a package pathname. The
broker authenticates the selected publisher/key/provenance/architecture/ABI,
then captures the executable and its explicitly declared library closure.
Neither library acquisition nor exec falls back to ambient filesystem reads.
Captured bytes remain unchanged; replacing an installed package may make a
later authorization fail rather than substituting another executable.

The caller must have `process.spawn`, the ordinary exec runtime's `system.random.read`, and every capability requested by the
child. Existing certificate constraints and user-consent checks remain in
force; obtaining a code reference never grants a new permission. Interactive
cross-package consent not supported by the existing exec controller fails
closed instead of treating the caller's permissions as the child's consent.

The C API is `<mochi/executable.h>`: `mochi_executable_open`,
`mochi_executable_execve`, `mochi_executable_spawn`, and
`mochi_executable_close`. References are owned native objects, not FDs or paths.
`spawn` uses existing POSIX file actions/attributes, FD/CLOEXEC handling, fork
registration, image authorization, and exec-status reporting. It reports
success only after native metadata confirms an image commit, and returns an
owned ProcessHandle for that exact child. AppCore exposes pipe ends as Files
and termination uses that handle. Call `wait` to reap a child; dropping its
wrapper neither waits nor terminates it automatically.

The broker admits at most 64 live code selections, 128 MiB per captured file,
256 MiB per selection, and 512 MiB of registry-owned captured code. Existing
package/library graph limits also apply. Fork children retaining the same
measured caller identity may use a reference; unrelated images cannot. The
kernel's last-reference notification retires selections. References, paths,
and broker tokens are not serializable configuration.

These APIs require an updated libc runtime, capability service, and SDK.
Published shared.9 does not contain the executable-reference C API. Host
previews return `Unsupported` and never execute a host replacement.
