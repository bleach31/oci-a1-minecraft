# Minecraft Bedrock on OCI A1

OCI Ampere A1 (`aarch64`) で公式 Minecraft Bedrock Dedicated Server の
x86_64 バイナリをBox64経由で構築・運用するための構成管理リポジトリです。

## 方針

- Minecraft本体は公式BDSを使用し、Box64のARM64 DynaRecで実行する
- 初期構築用のBox64とBDSを `config/versions.env` で固定する
- 稼働後のBDSは日次timerで公式最新版へ安全に追従する
- systemd、監視、検証処理はARM64ネイティブで動かす

設計判断は [docs/architecture.md](docs/architecture.md) を参照してください。

## 構成

```text
config/                 公開可能な標準設定とnginxテンプレート
docs/                   設計資料
monitor/                監視APIとWeb UI
scripts/                導入、更新
systemd/                Minecraftサービス定義
tests/                  unit test、構文検査、実機smoke test
```

`config/server.properties`、`allowlist.json`、`permissions.json` は公開用の標準設定です。
現行BDSで必須の `transport=nethernet` は明示しています。公開IP、サーバー名、権限は
導入時の環境変数または外部ファイルで指定し、リポジトリへ個人設定を保存しません。

## コマンドの役割

| 目的 | コマンド |
| --- | --- |
| Box64、BDS、systemdの初期導入 | `scripts/install-box64.sh`、`install-bedrock.sh`、`install-service.sh` |
| 監視画面とHTTPSの導入 | `scripts/install-monitor.sh`、`enable-monitor-domain.sh` |
| BDSの安全な更新 | `scripts/update-bedrock.sh`（systemdから実行） |
| unit testと構文検査 | `tests/check.sh` |
| 稼働中BDSのsmoke test | `tests/smoke-test.sh` |

## セットアップ概要

以下はA1上で、このリポジトリのルートから実行します。

```bash
sudo ./scripts/install-box64.sh
sudo ACCEPT_MINECRAFT_EULA=TRUE PUBLIC_IP=203.0.113.10 \
	SERVER_NAME='Example Bedrock Server' ./scripts/install-bedrock.sh
sudo ./scripts/install-service.sh
sudo systemctl start minecraft.service
./tests/smoke-test.sh
```

個別のallowlistやoperator権限を初期導入へ渡す場合は、Git管理外のファイルを指定します。

```bash
sudo ACCEPT_MINECRAFT_EULA=TRUE PUBLIC_IP=203.0.113.10 \
	ALLOWLIST_FILE=/secure/allowlist.json PERMISSIONS_FILE=/secure/permissions.json \
	./scripts/install-bedrock.sh
```

`install-service.sh` はBDS更新用の `minecraft-update.timer` も有効化します。
手動で最新版を確認・適用する場合は次を実行します。

```bash
sudo /usr/local/sbin/update-minecraft-bedrock
```

OCIのVCN Security ListまたはNSGでsignaling用の `19132/TCP` とgameplay用の
`32000-32015/UDP` を許可する作業は別途必要です。OS側のファイアウォールも
利用している場合は同じポートを許可してください。

現行のBDSは `server-public-ip` に公開IPを設定し、`server-udp-ports` に
`32000-32015` のようなUDP範囲を設定します。`install-bedrock.sh` がこの形式を生成するため、
旧版のIP付き単一mapping形式は使用しません。

## 監視

監視画面はnginxから `https://example.duckdns.org/minecraft/` のようなURLで公開します。
OCIとOSファイアウォールで `80/TCP` と `443/TCP` を許可してください。80番は
Let's Encrypt認証とHTTPSへの転送、443番は監視画面に使います。Python監視プロセス
自体は `127.0.0.1:8080` だけで待ち受けます。

初回導入または更新は、Basic認証のパスワードを環境変数で渡して実行します。

```bash
sudo MONITOR_USER=dashboard-admin MONITOR_PASSWORD='temporary-password' \
  PUBLIC_IP=203.0.113.10 ./scripts/install-monitor.sh
```

ntfyトピックは初回導入時にランダム生成され、`/etc/minecraft-monitor.env` にroot専用で
保存されます。購読URLは次で確認できます。

```bash
sudo sed -n 's/^NTFY_URL=//p' /etc/minecraft-monitor.env
```

参加・退出だけを新規イベントとして通知します。監視サービス初回起動時の過去ログ再生は
通知しません。Basic認証ファイル、秘密鍵、ntfyトピックはGitに含めません。

DuckDNSをA1の公開IPへ向けた後、Let's Encrypt証明書へ切り替えます。

```bash
sudo ./scripts/enable-monitor-domain.sh example.duckdns.org
```

証明書はcertbot timerで自動更新され、更新成功時にnginxを再読込します。

## Nintendo Switch のフレンド参加口

既存 BDS に MCXboxBroadcast を追加する手順は [deploy/mcxboxbroadcast/README.md](deploy/mcxboxbroadcast/README.md) を参照してください。
別コンテナ・参加許可リスト必須・新規ポート公開なし。

## 開発時の検証

```bash
./tests/check.sh
```

実サーバーの設定、ワールド、バックアップ、秘密情報はGitに含めません。

## ライセンス

[MIT License](LICENSE)

## アドオン検証・運用

Simmerfield と Reelbrook の検証・運用手順は [docs/addons.md](docs/addons.md) を参照。
展開済みのパックは `python3 scripts/validate-addons.py /path/to/staging` で検査できる。
検査のみではサーバーやワールドは変更されない。

## ゲームルール

子供向けサーバーのゲームルール・適用・確認手順は [docs/game-rules.md](docs/game-rules.md) を参照。
