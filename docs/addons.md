# Bedrock アドオン導入（Simmerfield / Reelbrook）

## 状態

導入準備段階。**本番ワールドへの適用は未実施**。配布アーカイブのライセンス、SHA-256、manifest.json の UUID / version、BDS の互換性を検証するまで導入しない。

## 導入前の確認

1. Simmerfield と Reelbrook の配布元・最新版・互換条件を確認する。Reelbrook 1.0.1 以上の相互連携を想定するが、実ファイルの検査が必要。
2. 配布物を Git にコミットしない。出典 URL、バージョン、SHA-256、ライセンスを別途記録する。
3. BDS を停止して /opt/minecraft/server/worlds を含むサーバーディレクトリのバックアップを取る。復元試験も実施する。
4. **コピーしたテストワールド**で、behavior_packs/ と resource_packs/ に manifest.json を含む各パックを展開する。world_behavior_packs.json / world_resource_packs.json には各 header.uuid と header.version を登録する。
5. Android で接続し、作物・餌やり・産卵・釣り・水槽・連携料理・再起動後の永続化を確認する。
6. 本番反映は別途承認を得て実施する。異常時は停止してバックアップを復元する。

## 自動更新との関係

BDS 更新はサーバーディレクトリを入れ替える。behavior_packs と resource_packs を保持しないとアドオンが消えるため、更新処理に保持対象を追加した。**これだけで BDS とアドオンの API 互換性は保証されない**。互換性検査・自動更新保留の仕組みは未実装であり、本番導入前の追加課題。
