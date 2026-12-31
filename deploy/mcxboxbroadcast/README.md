# Switch のフレンド参加口 (MCXboxBroadcast)

## 目的と範囲

Switch から、Xbox のフレンド一覧経由で既存 BDS へ参加できるようにする。
サーバー本体、ワールド、アドオン、既存 nginx/監視、OCI の公開ポートは変えない。
**Microsoft/Nintendo の公式サービスではなく、クライアント機能を模倣する OSS である。**
利用規約上の制約やアカウント停止の可能性があるため、本人や子供が普段使う
Microsoft アカウントは使わず、専用アカウントを用いる。

```text
Switch の Minecraft
    | Xbox フレンド一覧から参加
    v
Xbox のセッション/シグナリングサービス (HTTPS/WSS)
    ^
    | 専用アカウントで通知・参加要求の中継
    |
MCXboxBroadcast [ARM64 コンテナ / Docker bridge / 新規ポート公開なし]
    | host.docker.internal:19132 (同一 OCI ホスト、NetherNet HTTP)
    v
既存 Bedrock Dedicated Server
    ^ ゲーム通信は既存の UDP 32000-32015
    |
Switch / iPad / PC
```

Build 167 は 26.70 対応版。GHCR の linux/arm64 manifest の SHA-256 を固定する。
コンテナは公式プロジェクトの非 root `app:app` を使い、ホストの BDS、Docker ソケット、
監視用認証情報等をマウントしない。ルート FS は読み取り専用で、書き込みは専用
state と一時領域のみ。Box64 を使用しない。Bridge からホストの既存ポートにのみ
中継先を指定し、新たなポート開放、ネットワーク制限の解除は行わない。

26.70 以降の直接サーバー接続の HTTPS 要件とこの方式は区別する。
Broadcaster 167 は Xbox のシグナリングを既存 BDS の HTTP シグナリングに中継する実装で、
既存 BDS のローカル `GET /v1/join` は HTTP 200 を返すことを確認した。
HTTPS は現行 BDS の同ポートで TLS handshake が成立しない。
既存の監視 HTTPS (443) はゲーム通信用ではなく流用しない。
TLS 検証の無効化、公開 HTTP への転送、証明書の追加はしない。
依存版と Switch 実機の組合せで接続できるかは導入時に検証する。

- [MCXboxBroadcast Build 167](https://github.com/MCXboxBroadcast/Broadcaster/releases/tag/167)
- [GHCR の配布イメージ](https://github.com/MCXboxBroadcast/Broadcaster/pkgs/container/standalone)
- [167版の Dockerfile](https://github.com/MCXboxBroadcast/Broadcaster/blob/167/bootstrap/standalone/Dockerfile)
- [167版の中継処理](https://github.com/MCXboxBroadcast/Broadcaster/blob/167/core/src/main/java/com/rtm516/mcxboxbroadcast/core/nethernet/HttpRelaySignaling.java)
- [167版の設定項目](https://github.com/MCXboxBroadcast/Broadcaster/blob/167/core/src/main/java/com/rtm516/mcxboxbroadcast/core/configs/CoreConfig.java)
- [Mojang NetherNet の説明](https://mojang.github.io/bedrock-protocol-docs/guides/nether-net-onboarding-guide/)

## 1. プレイヤーの参加許可を先に設定する

まず親と子供を含むすべての正規利用者の Xbox ゲーマータグを本人から確認する。
専用アカウントは実際のゲームプレイヤーではないので、通常は BDS の登録不要。
タグの曖昧な確認や XUID の推測は禁止。タグ一覧や実際の `allowlist.json` は Git に保存しない。

導入前は BDS の `online-mode=true` と `allow-list=true` が両方必要。
**許可リストが空のまま有効にすると既存プレイヤーが締め出される。**
可能なら管理権限のある既存プレイヤーで `/allowlist add <ゲーマータグ>` を全員分
実行し、`/allowlist list` で全員が登録されていることを確認する。
[公式 BDS 設定手順](https://learn.microsoft.com/ja-jp/minecraft/creator/documents/bedrockserver/getting-started?view=minecraft-bedrock-stable)
に従い、無人の保守時間に `server.properties` の `allow-list=true` を永続化する。

既存リストが空、かつ許可設定が OFF の初回に限り、下記手順を使える。
既存リストが非空なら上書きせず管理コマンド等で追加・照合する。

```bash
umask 077
STAGE=$(mktemp -d "$HOME/minecraft-access.XXXXXX")
nano "$STAGE/approved-tags.txt"
# 正確なゲーマータグを1名1行。全既存利用者を確認。空行のみ無視、XUIDは推測しない。
sudo python3 scripts/enable-private-access.py --tags "$STAGE/approved-tags.txt"
```

この確認は読み取り専用。空・重複・不正入力や既存設定の不一致は拒否する。
管理者が全員のタグを確認し、全員が退出済みで、予定されたBDS更新と重ならない
保守時間の場合のみ、以下を明示実行する。Broadcaster は先に停止しておく。
停止直前にもBDSのcapabilityからplayers=0を実測し、0人でない場合や取得不能は停止しない。

```bash
sudo python3 scripts/enable-private-access.py --tags "$STAGE/approved-tags.txt" --apply --confirmed-idle
```

初回のみの手順。BDS 停止前と停止後に同じ設定・タグを確認し、停止後の原本2ファイルと
事前のSHA-256/バイト内容/権限が一致しなければ書き込まない。完全なバックアップ
（`/opt/minecraft/allowlist-before.*`、root専用）の2ファイルと `manifest.json` を
確認後、まず非空許可リストを、次に許可設定の1行だけを同一ファイルシステムの
原子的置換で反映して再起動する。ワールド名など他のバイトは変更しない。
バックアップ前の異常では復元せず元のサービスを戻す。書込後の異常では完全な
バックアップの両ファイルを復元してから再起動を試みる。復元不成立の場合や
並行更新が検出された場合は強制実行せず、バックアップとサービス状態を確認する。
電源断・強制終了時は自動復元は保証しない。完全な `manifest.json` の before SHA と
原本2ファイルを照合してから、BDS と Broadcaster を停止した状態で管理者が復元する。
旧設定が allow-list=false の場合は以前の公開状態に戻るため、Broadcaster は停止したままにする。

起動後は `systemctl is-active minecraft.service`、既存監視、
正規利用者の直接接続、管理下の未登録テストアカウントの拒否を確認する。
タグとバックアップは Git に含めない。初回の切替でのみ使用し、日常の招待は
`/allowlist add <ゲーマータグ>` 等の管理操作で行う。

## 2. コンテナの準備 (Microsoft にログインする前)

Docker/Compose は導入済みであること。リポジトリのルートから作業する。
`compose.yaml` と `config.example.yml` は標準 JSON 表記の YAML（パーサーの追加依存なしで CI 検査するため）。
設定は現在の v9 スキーマに対応し、**初回起動前**に固定テンプレートを state
へ設置する。設定を自動生成してから変更する方法は使用しない。
既定で ON の自動フレンド承認、招待、期限切れ解除を全て OFF にしている。
通知・debug も無効。自動承認が OFF のとき、保留のフレンド申請は取得・承認・拒否しない。

```bash
IMAGE=$(python3 -c 'import json; print(json.load(open("deploy/mcxboxbroadcast/compose.yaml"))["services"]["broadcaster"]["image"])')
sudo docker pull --platform linux/arm64 "$IMAGE"
sudo docker image inspect --format '{{.Architecture}} {{.Config.User}} {{.Config.WorkingDir}}' "$IMAGE"
APP_UID=$(sudo docker run --rm --network none --entrypoint id "$IMAGE" -u)
APP_GID=$(sudo docker run --rm --network none --entrypoint id "$IMAGE" -g)
printf 'Image user UID/GID: %s/%s\n' "$APP_UID" "$APP_GID"
```

アーキテクチャ arm64、ユーザー app:app、作業ディレクトリ /opt/app/config を確認する。
固定 Build 167 の app UID/GID は実測で 1001/1001。
SQLite JDBC 3.50.2.0 は初期処理でネイティブライブラリを一時領域へ展開する。
通常の /tmp は noexec のままとし、SQLite の `org.sqlite.tmpdir` のみ
専用メモリ領域 /run/mcxboxbroadcast-native へ設定する。専用領域だけ exec とし、
nosuid/nodev、0700、app 所有、64MiB 制限を維持する。ホストへの新規 bind mount、
root 実行、privileged 化はしない。
イメージ取得後の ARM64 実機では、次で未認証の SQLite 合成回帰を行える。
本番 state/BDS はマウントせず、ネットワークも使用しない。
古い noexec 環境で同じ native loader 失敗、新設定で実 player history DB 作成と
専用領域からのライブラリマッピングに成功することを確認する。

```bash
sudo python3 tests/probe_mcxboxbroadcast_sqlite.py
```

[SQLite JDBC の一時領域指定実装 (3.50.2.0)](https://github.com/xerial/sqlite-jdbc/blob/3.50.2.0/src/main/java/org/sqlite/SQLiteJDBCLoader.java)

UID/GID は 0 ではないこと。準備用コンテナは id だけを起動する。

```bash
STATE=/var/lib/mcxboxbroadcast
# 初回のみ。既存 state の再初期化・上書きは禁止。
sudo test ! -e "$STATE" && sudo test ! -L "$STATE" &&
  test "$APP_UID" -gt 0 && test "$APP_GID" -gt 0 &&
  sudo install -d -m 0700 -o "$APP_UID" -g "$APP_GID" "$STATE" &&
  sudo install -m 0600 -o "$APP_UID" -g "$APP_GID" \
    deploy/mcxboxbroadcast/config.example.yml "$STATE/config.yml"
sudo docker compose -p mcxboxbroadcast -f deploy/mcxboxbroadcast/compose.yaml config --quiet
```

準備済みの場合は既存 state をそのまま使う。cache/`cache.json` 等の認証情報は
このディレクトリに永続化される。ファイルや生ログを Git、Issue、チャットに載せない。
Docker 管理権限のある利用者以外にアクセスを許可しない。

## 3. 認証・起動・停止

**通常運用は管理者が1の全既存利用者の参加・未登録拒否を確認した場合だけ**次に進む。
本人限定の試験だけは、BDSの許可設定・非空リストと本人の直接接続が確認済みで、
専用Xboxアカウントのフレンドが本人だけの場合に限り、login/startの
`--confirmed-private-access` の代わりに `--confirmed-private-pilot` を明示指定できる。
残りの利用者・未登録拒否については未検証の扱いのままとし、全件確認まで友達を招待しない。
まず `check` で、BDS の稼働、on-disk 設定と許可リストの非空、HTTP capability、
初回から安全な設定が固定されていることを確認する。さらに、本サービスと同じ
Compose bridge/host-gateway・固定イメージの認証不要な一時 probe で既存BDSの GET
/v1/join のHTTP 200と7項目のJSON、host側とprotocol/versionの一致を照合する。
probeはstateもワールドもマウントせず、応答内容は公開しない。固定Build 167の
実測protocol=2259と異なる場合は起動を拒否する（version文字列の前方一致で判断しない）。
ファイルの検査は「稼働中の BDS が実際にそのリストを適用したこと」までは証明しない。

```bash
sudo python3 scripts/mcxboxbroadcast.py check
```

専用 Microsoft アカウントで初回認証する（**手元の SSH 端末で本人が実行**）。
端末に表示された Microsoft 公式認証ページと短時間有効のコードを使う。
専用アカウントのプロフィール作成、Xbox のオンライン表示をフレンドに許可しておく。
パスワード、デバイスコード、キャッシュを他者と共有しない。

```bash
sudo python3 scripts/mcxboxbroadcast.py login --confirmed-private-access
```

認証と Xbox セッションの作成が成功したら Ctrl+C で停止する。CLI終了後も残留を
防ぐため、ラッパーは当該サービスの停止と稼働なしを再確認する。停止失敗時は
エラーとして扱い、状況を確認してから次に進む。
この操作では BDS は停止しない。次に同じ state、同じ Compose サービスを起動する。

```bash
sudo python3 scripts/mcxboxbroadcast.py start --confirmed-private-access
sudo python3 scripts/mcxboxbroadcast.py status
```

`start` は認証キャッシュを要求するが、有効性は保証しない。
再認証が必要なら stop してから手元の端末で login を行う。
初期検証中は自動再起動を行わない (restart=no)、固定イメージを事前取得して pull_policy=never とする。
同一 Compose プロジェクト/サービスを使い、別の one-off Broadcaster を立てない。稼働中の login は拒否する。
変更操作は専用ロックで排他する。前面 login 中の終了はその端末で Ctrl+C。
停止は次の一手で、state は削除しない。BDS・ワールドは変更しない。

```bash
sudo python3 scripts/mcxboxbroadcast.py stop
```

## 4. Switch の参加と合格条件

友達に必要なのは統合版 Minecraft、ゲーム内の Microsoft アカウント連携、
Nintendo Switch Online、保護者が許可したマルチプレイ設定。
専用アカウントの正確な Xbox ゲーマータグを伝え、友達申請してもらう。
親が公式 Xbox のフレンド申請一覧で本人のタグを照合する。
BDS で正規利用者として登録・確認してから専用アカウントで申請を手動承認。
フレンド承認だけでは BDS への許可にならない。

1. Switch の「プレイ」→「フレンド」に専用アカウントの参加先が出る。
2. DNS 変更・別の中継アプリを使わず既存のワールドに参加し、操作・保存が可能。
3. 切断後再参加、Broadcaster の stop/start 後の再参加も成功。
4. 既存の iPad や PC からの直接接続およびアドオンが維持される。
5. 手動未承認の申請が勝手に承認されず、BDS 未登録アカウントは拒否される。

[公式 Minecraft マルチプレイ要件](https://help.minecraft.net/hc/en-us/articles/35930809028749-Minecraft-Requirements-to-Play-Minecraft-Multiplayer-Games)
に加えて本 OSS 固有の確認である。実機未確認なら成功扱いにしない。

### 家族内パイロットの実機確認記録（2026-12-31、運用者申告）

| 参加者 | クライアント | 参加経路 | 結果 |
| --- | --- | --- | --- |
| 管理者本人 | PC 統合版 | Xbox フレンド一覧経由で既存 BDS へ参加 | 成功 |
| 子供 | Android 統合版 | Xbox フレンド経由で既存 BDS へ参加 | 成功 |

これは異なる2クライアントからのフレンド参加実績であり、Nintendo Switch 実機での参加成功を意味しない。
Switch 実機、未登録アカウントの参加拒否、全員の再接続・stop/start 後の再参加など、未確認の受入項目は完了扱いにしない。
初回の「本人1名限定パイロット」から家族内2名の実運用に拡張済みであり、
現行の `--confirmed-private-pilot` の「フレンドは本人だけ」という前提と一致しない。
この記録は当該ガードの変更・通常運用への移行を承認するものではない。
運用条件を整理し、未登録拒否を実測するまで、追加フレンドへの拡大と全件確認済み扱いは保留する。
ゲーマータグ、XUID、認証情報は記録しない。

bridge→BDS の疎通が失敗した場合は、勝手にファイアウォールを開放したり host
ネットワークへ切り替えたりせず、そのまま停止して原因を調査する。

## 5. 更新・障害時

BDS、Broadcaster、クライアントの互換性は将来変わり得る。
BDS 更新・アクセス設定を変える前に Broadcaster を停止する。
BDS 更新は既存の updater を使用し、再起動後の通常プレイ・未登録拒否を再確認して
から Broadcaster を起動する。Broadcaster 更新は別途イメージ digest、設定スキーマ、
ARM64、同じ合格条件を確認する。固定 digest は勝手に latest へ置換しない。

Broadcaster だけが失敗した場合は stop して従来の直接接続に戻る。
このために許可リスト、アドオン、ワールド、BDS のネットワーク、証明書を変更しない。
アカウント利用を終了する場合は stop した上で本人が Microsoft のセッションを失効させる。
認証ファイルの削除やアカウント変更は別途管理者の操作とする。
