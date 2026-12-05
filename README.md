# meeting-ai-demo

公開データだけで動く会議AIワークフローのデモ用リポジトリです。  
社内資料・画面・プロンプトは一切含めません。

## 現状（フェーズ1）

- リポジトリ雛形
- 公開資料の取得（`fetch`）とテキスト化（`preprocess`）
- Dify / Ollama の起動・GUI登録手順（人が操作）

フェーズ2以降（抽出・週次まとめ・対応表・評価）は未実装です。

## セットアップ

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
cp .env.example .env
```

## データ取得と前処理

```bash
python -m meeting_demo.fetch
python -m meeting_demo.preprocess
```

`config/sources.yaml` の URL 一覧だけを管理します。原本（PDF/HTML）は `data/raw/` に保存し、Git には入れません。

## Dify / Ollama

手順は [`dify/docker/README.md`](dify/docker/README.md) を参照してください。GUI 操作は人が行います。

## テスト / lint

```bash
pytest
ruff check .
```

## 制約

- APIキーは `.env` のみ（`.gitignore` 済み）
- 発言者は役割で扱い、個人名で集計しない
- 社内情報をコード・コミットに含めない
