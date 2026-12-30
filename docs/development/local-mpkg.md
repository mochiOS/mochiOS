# Terminal から署名済みのアプリを試す

ここでは開発用の mochiOS で、手元の MPKG を導入し、同じアプリを更新してから削除します。ストアへの公開は行いません。

## 最初のパッケージを用意する

Linux で [Counter をビルドして署名](../../tools/devkit/samples/counter/readme.md#build-a-native-mpkg)するか、対象の OS が信頼する署名済み MPKG を用意します。ゲストでは管理者による本人確認が必要です。

開発用 VM へ1ファイルだけ渡す場合は、[起動時にパッケージを転送](mdp-and-mdev.md#transfer-a-package-at-boot)してください。ゲストの `/tmp/install.mpkg` にコピーされます。この方法で起動し直すと前のディスクが置き換わります。更新も試す場合は、同じゲストに新旧両方のファイルを用意してから始めます。

## 導入して開く

ゲストで Terminal を開きます。次の例は起動時に転送した場合です。別の場所にある場合はファイルのパスを置き換えてください。

```sh
sudo /system/bin/mpk install /tmp/install.mpkg
```

1. 管理者として実行するコマンドとファイルの場所を確認し、本人確認を行います。
2. 次の画面でアプリ名、パッケージ ID、バージョン、発行者を確認します。想定と違う場合は Esc で中止してください。
3. 管理者のアカウント名を入力して Enter を押し、パスワードで承認します。キーを離すよう案内された場合は、すべてのキーを離してからもう一度 Enter を押します。
4. Terminal に `Installation complete.` と表示されたら、導入したアプリを開きます。コマンドライン用のアプリなら、そのアプリが提供するコマンドを実行します。

## 同じアプリを更新する

次の例では更新用のファイルを `/tmp/v2.mpkg` に用意しています。自動的に作成されるファイルではありません。

```sh
sudo /system/bin/mpk update /tmp/v2.mpkg
```

承認画面で ID と発行者が導入時と同じで、バージョンが新しくなっていることを確認します。`Update complete.` が表示されたら、アプリを開き直してください。

## 削除する

削除には導入時に確認したパッケージ ID を使います。次は配布試験用の hello の例です。Counter など別のアプリにはそのアプリの ID を指定してください。

```sh
sudo /system/bin/mpk remove org.mochios.hello
```

削除対象の名前とバージョンを確認して承認します。完了すると `Removal complete.` と表示されます。

## 導入状態を確認する

導入・更新後に `sudo pkg list` を実行し、管理者の本人確認を行います。
たとえば hello の初版なら `hello 1.0.0 org.mochios.hello (binary)` と表示されます。
更新後は同じ ID のバージョンが変わったこと、削除後はその ID が一覧から消えたことを確認します。
JSON 形式で確認する場合は `sudo pkg list --json` を使います。

## 操作に失敗したら

| 表示 | 次にすること |
| --- | --- |
| `package contents do not match the signed manifest` | ファイルの内容が署名済みの記録と一致しません。使用を中止し、配布元から取得し直してください。管理者の承認を繰り返しても解決しません。 |
| `Permission denied` | 操作を取り消した場合や権限がない場合に表示されます。導入・更新・削除には `sudo mpk`、一覧には `sudo pkg list` を使います。 |
| `retry to request fresh authorization` | `sudo pkg list` で現在の状態を確認し、まだ操作が必要ならコマンドを再実行して対象とバージョンを確認してください。 |

更新が拒否された場合は、一覧のバージョンと以前のアプリが引き続き開けることを確認します。

[試験に使用したパッケージと実測結果](../testing/package-distribution.md#別ゲストでの手動確認)
