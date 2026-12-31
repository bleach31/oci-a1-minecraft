# ゲームルール（子供向けサーバー）

子供同士のトラブルと建築物・持ち物の消失を減らすための運用ルール。不必要にゲームの遊び方を制限しない。

## 設定一覧

| 設定 | 値 | 目的 |
| --- | --- | --- |
| `keepinventory` | `true` | 死亡時も所持品を保持する |
| `pvp` | `false` | プレイヤー同士の攻撃を防ぐ |
| `doweathercycle` | `false` | 天候の自然変化を止める |
| `tntexplodes` | `false` | TNTによる爆発を防ぐ |
| `showcoordinates` | `true` | 座標表示で迷子を防ぐ |
| `mobgriefing` | `false` | クリーパーなどモブによるブロック破壊を防ぐ |
| `playerssleepingpercentage` | `1` | 少人数サーバーで1人が寝れば夜を明けられるようにする |
| `dofiretick` | `false` | 火の延焼を防ぐ |

`mobgriefing false` はクリーパーの出現や攻撃そのものを無効化する設定ではない。
モブのブロック操作全体に関わるため、村人の農作業などにも影響する可能性がある。
天候を晴れにする `weather clear` は現在の天候を変更する一回限りの操作で、ゲームルールとは別。

## 適用

対象ワールドに管理者（operator）で接続し、ゲーム内チャットから一行ずつ実行する。
サーバーコンソールへ直接入力できる環境では、先頭の `/` を除く。
既存のワールドには設定値が保存されるため、ワールドをコピーして利用する場合はまず現状を確認する。

```text
/gamerule keepinventory true
/gamerule pvp false
/weather clear
/gamerule doweathercycle false
/gamerule tntexplodes false
/gamerule showcoordinates true
/gamerule mobgriefing false
/gamerule playerssleepingpercentage 1
/gamerule dofiretick false
```

## 確認

`/gamerule <ルール名>`（値なし）で現在値を照合する。新ワールドや復元後も同様に確認する。
本リポジトリの文書は運用目標であり、稼働中ワールドの実際の設定値を保証するものではない。
ゲームルールはワールドの設定であり、`server.properties` やアドオンの機能設定とは区別する。

参考：[Minecraft Bedrock /gamerule コマンド（Microsoft Learn）](https://learn.microsoft.com/ja-jp/minecraft/creator/commands/commands/gamerule?view=minecraft-bedrock-stable)

議論の履歴：[Issue #2](https://github.com/bleach31/oci-a1-minecraft/issues/2)。
