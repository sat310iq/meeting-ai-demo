# Dify Workflow `meeting_extract` — 人間用チェックリスト

**エージェントは Dify GUI を操作しません。DSL YAML を手書きしません。**  
あなた（人間）が GUI で Workflow を作り、エクスポートした YAML だけをここに置きます。

目標ファイル: `dify/dsl/meeting_extract.yml`（GUI からのエクスポート結果）

---

## 0. 前提

- [ ] Dify セルフホストが起動し、ブラウザでログインできる（手順: [`dify/docker/README.md`](../docker/README.md)）
- [ ] モデルプロバイダに **OpenAI**（本番抽出）と **Ollama**（比較用）が登録済みで、それぞれ疎通確認済み
- [ ] 比較用 Ollama モデル（例: `llama3.2:3b`）がホストで `ollama pull` 済み

---

## 1. Workflow アプリの作成

- [ ] Dify スタジオで **Workflow** アプリを新規作成
- [ ] アプリ名: `meeting_extract`
- [ ] 説明: 公開会議資料からの意思決定／アクション／課題／リスク抽出（デモ用）

---

## 2. 開始ノード — 入力変数

開始ノードに次を定義する:

| 変数名 | 型 | 必須 | 説明 |
|---|---|---|---|
| `meeting_id` | 文字列 | 必須 | 会議 ID（例: `wg01`） |
| `meeting_date` | 文字列 | 必須 | 開催日（例: `2026-10-01`） |
| `minutes_text` | 段落 / 長文 | 必須 | 議事録テキスト |
| `material_text` | 段落 / 長文 | **任意** | 事務局資料など |
| `topics_yaml` | 段落 / 長文 | 任意 | `config/topics.yaml` の内容 |
| `model` | 文字列 | 必須 | 実行ラベル（例: `openai` / `ollama:llama3.2:3b`） |

- [ ] 上記変数をすべて追加した
- [ ] `material_text` が任意（未指定でもワークフローが進む）になっている

---

## 3. LLM ノード — 抽出

- [ ] LLM ノードを追加し、システム／ユーザプロンプトに [`prompts/extract_v1.md`](../../prompts/extract_v1.md) の内容を反映する
- [ ] プロンプト内で開始変数（`meeting_id`, `minutes_text` 等）を参照する
- [ ] 出力形式を **JSON / テキスト** にし、スキーマ外の説明文を出さないよう指示する
- [ ] temperature を低め（例: 0〜0.2）に固定する
- [ ] （任意）議事録が長い場合は Iteration でチャンク分割→抽出→統合。統合時に ID を振り直す

### モデル切替（OpenAI ↔ Ollama）

比較のため、次のいずれかで切替える:

**方法 A（推奨・運用が簡単）**: LLM ノードのモデルを GUI で切り替えて実行する  
- [ ] 本番: OpenAI のチャットモデルを選択  
- [ ] 比較: Ollama の小型モデルを選択  

**方法 B（API から分けたい場合）**: アプリを2つ（または公開 API キーを2本）用意する  
- [ ] OpenAI 用アプリ → `.env` の `DIFY_API_KEY_EXTRACT`  
- [ ] Ollama 用アプリ → `.env` の `DIFY_API_KEY_EXTRACT_LOCAL`  
- [ ] Python は `--model api|local` でキーを切り替える

---

## 4. 終了ノード — 出力

- [ ] End ノードの出力変数を1つ以上定義する（推奨名: `result`）
- [ ] 値は **抽出 JSON の文字列**（オブジェクトを文字列化したもの）
- [ ] コードフェンスや前置き説明を付けない

Python 側（`dify_client.extract_output_text`）は `result` / `text` / `json` / `output` の順で文字列出力を探す。

---

## 5. 公開と API キー

- [ ] ワークフローを **公開** する
- [ ] アプリの API アクセスから API キーを発行する
- [ ] リポジトリの `.env` に設定する（値はコミットしない）:

```bash
# クライアントは {DIFY_BASE_URL}/v1/workflows/run を呼ぶ
# 例: DIFY_BASE_URL=http://localhost → POST http://localhost/v1/workflows/run
DIFY_BASE_URL=http://localhost
DIFY_API_KEY_EXTRACT=
DIFY_API_KEY_EXTRACT_LOCAL=
DIFY_EXTRACT_MODEL_API=openai
DIFY_EXTRACT_MODEL_LOCAL=ollama:llama3.2:3b
```

- [ ] `.env` が `.gitignore` 対象であることを再確認した

---

## 6. DSL エクスポート（手書き禁止）

- [ ] Dify GUI のエクスポート機能で DSL（YAML）を書き出す
- [ ] ファイルを `dify/dsl/meeting_extract.yml` に保存する
- [ ] YAML をエディタでゼロから書いていないことを確認する
- [ ] 以降の変更も GUI → 再エクスポート → Git 差分、の順にする

---

## 7. 疎通（人が実行）

```bash
cp .env.example .env   # 未作成なら
# .env に DIFY_BASE_URL と API キーを記入
python -m meeting_demo.extract --meeting wg01 --model api
```

- [ ] `outputs/extract/wg01__api.json` ができた
- [ ] スキーマ検証に通る
- [ ] 必要なら `--model local` も実行した

---

## 注意

- このリポジトリの自動テストは **HTTP をモック**しており、**実 Dify では未検証**です。
- gold set（`data/gold/wg01.json`）は人が作ります。エージェントは触りません。
