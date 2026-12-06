# meeting-ai-demo

公開データだけで動く会議AIワークフローのデモ用リポジトリです。  
社内資料・画面・プロンプトは一切含めません。

## 現状（フェーズ2 コード）

- リポジトリ雛形、取得（`fetch`）、テキスト化（`preprocess`）
- 会議ごとの抽出（`extract`）: Dify Workflow API 呼び出し → スキーマ／evidence 検証 → JSON + SQLite 保存
- プロンプト `prompts/extract_v1.md`、改訂ログ `docs/prompt_changelog.md`
- Dify GUI で `meeting_extract` を作る手順: [`dify/dsl/README.md`](dify/dsl/README.md)（DSL は人がエクスポート。手書きしない）

**実 Dify への疎通はこの環境では未検証**（HTTP は pytest でモック）。gold set（`data/gold/wg01.json`）は人が作成。

フェーズ3以降（週次まとめ・対応表・評価）は未実装です。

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

## 会議ごとの抽出

```bash
# .env に DIFY_BASE_URL と DIFY_API_KEY_EXTRACT を設定してから
python -m meeting_demo.extract --meeting wg01 --model api
# 比較用（Ollama）:
python -m meeting_demo.extract --meeting wg01 --model local
```

出力: `outputs/extract/{meeting_id}__{api|local}.json` と `data/processed/demo.db`

## Dify / Ollama

- 起動・モデル登録: [`dify/docker/README.md`](dify/docker/README.md)
- Workflow 作成チェックリスト: [`dify/dsl/README.md`](dify/dsl/README.md)

GUI 操作は人が行います。

## テスト / lint

```bash
pytest
ruff check .
```

## 制約

- APIキーは `.env` のみ（`.gitignore` 済み）
- 発言者は役割で扱い、個人名で集計しない
- 社内情報をコード・コミットに含めない
