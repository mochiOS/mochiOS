# アプリ開発の始め方

| やりたいこと | 作業する場所 | 最初の手順 |
| --- | --- | --- |
| C のプログラムを書いて実行する | mochiOS の Edit と Terminal | [開発者ツールの導入](../services/posix-native-development-tools.md) |
| ボタンのあるウィンドウを作る | Linux のデスクトップ | [Counter のプレビュー](../../tools/devkit/samples/counter/readme.md#run-the-example) |
| GUI アプリを mochiOS に入れる | Linux でビルド・署名し、ゲストで導入 | [Counter の MPKG 作成](../../tools/devkit/samples/counter/readme.md#build-a-native-mpkg) |
| 起動中のアプリを調べる | Linux の GDB と開発用 VM | [Calculator のデバッグ](mdp-and-mdev.md#debug-a-native-app-with-host-gdb) |
| Linux・Windows アプリの対応範囲を調べる | デスクトップと仮想マシン | [起動経路と設計案](application-compatibility.md) |

## mochiOS で C を書く

Terminal で `ls /libraries/mochios-sdk/bin` を実行します。`clang`、`ld`、
`ld.lld`、`msign` があれば、[最初の C プログラム](../services/posix-native-development-tools.md#ゲストで最初の-c-プログラムを作る)
から始められます。コンパイルから実行までゲスト内で完結します。

開発者ツールは別途導入します。既定の開発イメージではデータ領域が足りないため、
VM を作る前に[容量と初回設定の条件](../services/posix-native-development-tools.md#ゲストへの導入条件)を確認してください。
起動時に MPKG を転送する VM は、次回の新規起動で変更が消えます。
残したいソースをそのディスクだけに保存しないでください。

## Linux で GUI アプリを作る

[ワークスペース](../../contributing.md#ワークスペースを作る)を用意し、
[Counter](../../tools/devkit/samples/counter/readme.md) を作業用にコピーします。
サンプルを変更しながら `APP=counter mmake preview-app` で動作を確認できます。
この段階では署名鍵も OS イメージの組み立ても不要です。

次に、標準ビルドで生成した SDK を使って MDP でパッケージを作り、署名します。
ゲストの C 開発用 MPKG には Rust コンパイラと `mpack` は含まれません。
[署名済み MPKG を転送](mdp-and-mdev.md#transfer-a-package-at-boot)したら、
ゲストで導入を承認し、アプリを起動します。Counter ではボタンを2回クリックし、
Tab でボタンに移動して Space を押すと、表示が `Count: 3` になります。
