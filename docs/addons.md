# Bedrock アドオン導入（Simmerfield / Reelbrook）

## 状態

Simmerfield 1.3.2 と Reelbrook 1.0.1 は、配布アーカイブのSHA-256、manifest.json の UUID / version、
およびBDS実機での起動を確認済みです。PR1は既存ワールドをバックアップしたうえで本番へ適用済みです。
本番ワールドや展開済みパックはGitには含めず、再適用・更新時も本書の検証手順を先に実施します。

## 導入前の確認

1. Simmerfield と Reelbrook の配布元・最新版・互換条件を確認する。Reelbrook 1.0.1 以上の相互連携を想定するが、実ファイルの検査が必要。
2. 配布物を Git にコミットしない。出典 URL、バージョン、SHA-256、ライセンスを別途記録する。
3. BDS を停止して /opt/minecraft/server/worlds を含むサーバーディレクトリのバックアップを取る。復元試験も実施する。
4. **コピーしたテストワールド**で、behavior_packs/ と resource_packs/ に manifest.json を含む各パックを展開する。world_behavior_packs.json / world_resource_packs.json には各 header.uuid と header.version を登録する。
5. Android で接続し、作物・餌やり・産卵・釣り・水槽・連携料理・再起動後の永続化を確認する。
6. 本番反映は別途承認を得て実施する。PR1はこの手順に従って適用済みで、異常時は停止してバックアップを復元する。

## 自動更新との関係

BDS 更新はサーバーディレクトリを入れ替える。公式アーカイブ同梱のバニラパック（vanilla 等）は新版のものを使うため保持せず、バニラ同梱以外の追加パック（名前付き・リンク・直下ファイル含む）だけを保持する。**これだけで BDS とアドオンの API 互換性は保証されない**。互換性の自動判定は未実装で、追加パックがある場合は更新を保留する（次節）。

## 2026-12-26 配布元確認

- Simmerfield 1.3.2（CurseForge project 1763044、2026-12-24公開）
- Reelbrook 1.0.1（CurseForge project 1777977、2026-11-27公開）
- 作者の注意: Simmerfield 1.3で開いたワールドを1.2へ戻すと、新しいアイテムが失われる可能性がある。
- 上記は配布ページ上の情報であり、**アーカイブの取得、SHA-256、UUID、BDS実機互換性は未検証**。

## BDS 自動更新の保留

バニラ同梱パック（既知の正確な名前のみ。将来の新バニラ名は追加パック扱いで保留になる安全側）以外の追加パックが behavior_packs / resource_packs（名前付き含む）またはワールド内 behavior_packs / resource_packs に存在する場合、BDS更新を終了コード3で保留する。保持対象も同じ追加パックのみで、バニラは新版のものを使う。これはBDSとScript APIの互換性を未検証のまま更新しないための暫定措置。バックアップと互換性検証後に限り、保守作業時に `ALLOW_ADDON_BDS_UPDATE=1` を指定して明示解除する。アドオンの互換性を自動判定する機能ではない。

## オフライン展開（実ファイルを入手した後）

作者配布の `.mcaddon` をローカルで入手し、各アーカイブのSHA-256を計算する。

```bash
sha256sum Simmerfield.mcaddon Reelbrook.mcaddon
python3 scripts/stage-addons.py \
  --archive Simmerfield.mcaddon --sha256 '<Simmerfield SHA-256>' \
  --archive Reelbrook.mcaddon --sha256 '<Reelbrook SHA-256>' \
  --lock config/addons.lock.json \
  --output ./addon-staging
python3 scripts/validate-addons.py ./addon-staging
```

ロックを verified にする際は sha256 と両UUIDに加え、manifest versionがアドオンversionと異なる場合は behavior_pack_version / resource_pack_version に実パックの版を記録する。

出力先は**新規ディレクトリ限定**。既存ディレクトリを上書きしない。SHA-256が合わない場合やZipの危険なパス、重複UUID、不正manifestを検出した場合は中止する。これらはファイル構造の検査であり、ゲーム内の互換性確認ではない。

[Minecraft公式の協調アドオン指針](https://learn.microsoft.com/en-us/minecraft/creator/documents/practices/guidelinesforbuildingcooperativeaddons)
に従い、BP/RP各1個が互いだけを正しいUUID・versionで要求する場合は一組として許容する。
Script APIモジュールの依存はパック間依存に含めない。自己参照、欠落、version不一致、同種パック間の循環、
3個以上の循環、相互ペアから別パックへの追加依存も引き続き拒否する。配布物のmanifestは変更しない。

**重要**: 本スクリプトは本番ワールドへの反映、サーバー停止、バックアップ、復元を実施しない。既存ワールドへの直接コピーは禁止。展開後はコピーしたテストワールドで手動検証する。

## オフライン・テストサーバーの作成

**稼働中のサーバーを直接指定しないこと。** まず停止済みサーバーの独立したバックアップを用意し、アドオンを `stage-addons.py` で検証・展開する。次のコマンドはコピーから新規のテストサーバーディレクトリを作る。元のサーバーディレクトリには書き込まない。

```bash
python3 scripts/prepare-addon-test.py \
  --server ./offline-server-backup \
  --staged ./addon-staging \
  --world 'MyWorld' \
  --output ./isolated-addon-test-server
```

作成後は `isolated-addon-test-server/worlds/MyWorld/world_behavior_packs.json` と `world_resource_packs.json` を確認する。**テストサーバーは本番とは別ポート・別プロセスで起動する。** 本スクリプトはBDSを起動しない。停止・バックアップ・復元試験、ゲーム内検証は別工程。既存のパック登録があるワールドは安全のため拒否する。導入に失敗した場合は新規出力先を削除し、元のバックアップは保持する。
