# mochiOS の構成とデスクトップ設定

コントロールセンターを例に、変更を置く場所と実行時の境界を示す。

![起動、シェル、アプリ、サービスと設定の関係](desktop-architecture.svg)

## どこを変更するか

| 目的 | 正本 | 反映先・責務 |
| --- | --- | --- |
| 初期配置を変える | [resources/system/control-center.conf](../../resources/system/control-center.conf) | イメージ内の `/system/control-center.conf`。Linuxプレビューは同じソースをビルド時に取り込む |
| 標準項目を宣言する | [Settingsのmanifest.toml](../../applications/settings/manifest.toml) の `application.system_controls` | システム領域のSettingsからAppCoreが読む。標準項目の種類を増やす場合はAppCoreにも定義が必要 |
| アプリの操作を追加する | 各アプリの `manifest.toml` の `[[application.control_center_items]]` | [登録とカード発行](../application-control-center.md)。新規項目は候補に入る。既存の配置は変えない |
| 自分の配置を変更する | Binderの編集モード | AppCoreの `ApplicationData` がアカウントとアプリに分けて管理する `control-center.conf`。物理パスをアプリに埋め込まない |
| Linuxプレビューを調べる | `$MOCHIOS_PREVIEW_CONFIG_ROOT/binder/control-center.conf` | 環境変数がない単体起動では `/tmp/mochios-binder/control-center.conf`。通常のプレビューセッションとOSの保存先は別 |
| 操作や配置を変える | [Binder](../../applications/binder/src/ui/control_center.rs) と [layout.rs](../../applications/binder/src/ui/control_center/layout.rs) | 描画・入力・フォーカス・編集。画面の現在位置やドラッグ状態はセッション内だけに置く |
| 複数アプリで使う部品や動きを変える | [ViewKit](../../libraries/viewkit/src) | テーマ、色、角丸、フォーカス、スライダー、モーション軽減。シェル固有の配置はBinderが決める |
| アプリ共通の契約を変える | [AppCore](../../tools/devkit/crates/appcore/src/control_center.rs) | 公開型、入力検査、カード発行、操作要求。呼び出したアプリの権限で動く |
| プロセス間の操作を変える | [workspace-protocol](../../user/crates/workspace-protocol/src/lib.rs)、[クライアント](../../user/crates/platform/src/workspace.rs)、[Workspaceサービス](../../services/workspace/src/main.rs) | 要求形式、通信相手の検証、送信元権限、起動、スナップショット |

## プロフィール写真

「設定 → アカウント → 写真を選択」で、ログイン中の本人の写真を変更する。
設定の左メニューには、別のユーザーを管理している間も本人の写真を表示する。
写真を削除すると表示名の頭文字に戻る。

[Settings](../../applications/settings/src/photo.rs) は AppCore のファイル選択画面から受け取った
ファイルを読み、撮影時の向きを補正して中央を正方形に切り出す。入力は 16 MiB 以下の
PNG、JPEG、WebP。元写真はコピーせず、ユーザーごとの
`/libraries/users/<ログイン名>/profile/avatar/` に次の画像を保存する。

- PNG は `64.png`、`128.png`、`256.png`、`512.png`、`1024.png`。数字は一辺の画素数。
- BMP は `512.bmp`。透過情報を持たない RGB 形式。

保存中の画像は `.incoming` にまとめる。差し替えの途中で `avatar` が存在しない場合だけ
退避先の `.previous` を読む。表示には同じディレクトリの小さい PNG から順に試し、
最後に BMP を使う。編集中の画像や別のユーザーの画像は使わない。
この復旧処理はアプリの中断を想定しており、ストレージ故障時の復元を保証しない。

### プロフィール写真の保存と復旧を確認する

1. 試験用アカウントの「ピクチャ」に画像を用意する。システム領域の画像を使う場合は
   「ファイル」でホームにコピーする。ファイルの一覧表示と選択した画像の読み取り許可は別に扱う。
2. 「設定 → アカウント → 写真を選択」で画像を選ぶ。保存完了後、左メニューと本人の欄の
   両方に反映され、上記の6ファイルが揃うことを確認する。
3. 設定を閉じて Dock から開き直す。これだけでは常駐中の状態が残り得るため、さらに
   すべてのウィンドウを閉じ、システムメニューから終了し、同じ試験ディスクで起動する。
   起動ごとに変更を破棄する既定の一時ディスクでは、別の起動に保存内容を引き継げない。
4. 写真が表示され、再保存できることを確認する。「写真を削除」で両方の表示が頭文字に戻ることを確認する。
5. 電源断試験は別の使い捨てディスクで行う。保存完了後に電源を切り、次回起動時にデータ領域が
   読み取り専用になった場合は、保存済みの写真が表示され、選択と削除が無効になることを確認する。

#### KVM での保存・再起動・削除の確認記録

Settings `37ee956` を含む標準の `mmake image` 出力を使用。メモリ 1 GiB のゲストで、
試験用コピーの `/home/testuser/Pictures/sample.png` に `applications/settings/appicon.png`
（512 × 512）を置き、設定のファイル選択画面から保存した。

- 正常終了後、停止したゲストの Data 領域を読み、上記6ファイルの署名バイト、幅、高さ、
  所有者（UID 1000）を確認した。PNG は IHDR、BMP は DIB ヘッダーを参照した。
- 同じディスクで起動し、設定の左メニューと本人欄に写真が復元された。
- 写真を削除すると両方が頭文字に戻った。再度正常終了した後、`profile/` は空で、
  `sample.png` は元の画像とバイト単位で一致した。

#### 差し替え中の電源断（QEMU/KVM、1 GiB）

同じ標準イメージの試験用コピーを使い、Settings のアイコンを保存して正常終了した。
次回起動時に Viewer のアイコンを選び、仮想ディスクの差分に幅・高さ 256 の PNG ヘッダーが
現れた時点で QMP から CPU を停止し、ゲストの終了処理を通さず VM を終了した。
ホストのストレージ自体の電源断は模擬していない。

- Data の `.incoming` に 64、128、256 の PNG があり、256 は 8,192 バイトで途切れていた。
  `avatar` の6ファイルはそれぞれ差し替え前と SHA-256 が一致した。
- 同じディスクを修復せずに起動すると、データ領域を読み取り専用で開いた旨が表示された。
  設定の本人欄と左メニューには以前の画像が表示され、写真の選択・削除は無効だった。
- 書き込み可能な状態での再保存は Linux プレビューの
  `interrupted_photo_write_never_publishes_partial_sizes_and_allows_retry` で確認する。
  読み取り専用のゲストで書き込みが復旧したことは示さない。

別の初回保存試行では `.incoming/512.png` が 8,192 バイトの時点で画面とシリアル出力が
停止した。QMP は running を返した。再試行では保存が完了したが、停止原因は未特定。

## Dock の表示

「設定 → 外観 → デスクトップ → Dockを常に表示」で切り替える。
既定はオン。画面の左右と下端に接し、角丸は付けない。最大化したウインドウは Dock の上まで広がる。
オフにすると従来の余白と角丸に戻り、ウインドウと重なったときに隠れる。画面下端にポインタを移すと再表示する。

Settings は外観設定の `dock_always_visible` を保存する。OS では `/var/config/appearance/settings.conf`、
Linux プレビューでは `$MOCHIOS_PREVIEW_CONFIG_ROOT/appearance/settings.conf` を使用する。
項目のない既存環境でもオンになる。アプリのピン留めや並び順はこの設定から独立している。

## 配置ファイルの読み方

```ini
grid=1
cell=builtin.network 2 0 2 1
cell=app.org.mochios.settings:volume 1 0 1 2
```

各行は永続ID、左からの列、上からの行、幅、高さの順。座標は0始まりで、4列、最大64行。
形は1×1、2×1、1×2、2×2、4×1。音量は1×2、2×1、4×1を使う。
同じIDの重複、範囲外、衝突、不正な形を含むグリッドは部分適用しない。
登録が消えても他の項目を前に詰めない。

ユーザー設定の `grid=1` が優先される。セルが0件なら空の配置を維持する。
上書きがなければ標準配置を読む。「標準に戻す」は配置の上書きだけを外す。
同じファイルの `pinned`、`menu`、`hidden`、`status-area` は従来の表示設定。
移行時はアカウント別の保存値が存在しないときだけ旧相対パス
`.config/mochios/control-center.conf` を読む。読み取り拒否や破損を未設定とみなして上書きしない。

## 起動と権限

1. MBOOTからカーネルへ制御が移る。カーネルはプロセス、アドレス空間、IPC、Capabilityを扱う。個別のタイルやアプリの識別子を扱う層はユーザーランドに置く。
2. ユーザーランドのサービスがプロセス起動、認証、ファイル、表示と入力を仲介する。Binderはインストール済みの宣言から項目を構成する。アプリのコードをシェルへロードしない。
3. バックグラウンド更新ではWorkspaceが送信元のBinder、`process.spawn`、`control-center.read`、対象のインストール情報と宣言を検査する。起動引数はサービスが項目IDから組み立てる。
4. プロバイダーはウィンドウ作成前に要求を読み、最大4行のカードを発行する。Workspaceは `control-center.register` と送信元のパッケージを照合する。別プロセスからの再発行には同じ発行主体が必要。ブラウザーやアプリから渡されたIDだけでは操作を許可しない。
5. Linuxプレビューはセッション内のカタログとUnixソケットを使用する。接続元プロセスと登録を照合するが、mochiOSカーネル上の権限検査は実行しない。

## 作業と検証

各アプリ、ViewKit、devkit、user、servicesは個別のGitリポジトリ。子で変更をコミットしてから、親で参照と必要な設定を記録する。
MDPは成果物と依存関係、MWSはワークスペースの記録を扱う。
[標準のビルドと出力先](mdp-and-mdev.md)に従う。生成済みの `out/` を直接変更して配布物を作らない。

| 確認する範囲 | ルートからの操作 |
| --- | --- |
| 通信形式とWorkspaceの単体試験 | `mmake workspace-test` |
| ViewKitとアプリのホスト試験 | `mmake ui-test` |
| Linuxデスクトップでの操作 | `mmake ui` |
| OS向けBinder | `mdp workspace build --select app-binder` |
| OSイメージとQEMU | `mmake image` の後に `mmake run` |

実機相当の確認では、別アカウントでの配置分離、再ログイン、権限拒否、プロバイダー終了後の再更新、狭い画面でのスクロール、ライト・ダーク、タッチ、キーボード、モーション軽減を個別に記録する。
音量の表示値と音声出力の実測は別の判定にする。現行のネイティブ音量処理はシェルの状態更新に限られる。
