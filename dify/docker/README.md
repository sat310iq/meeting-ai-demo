# Dify（セルフホスト）起動メモと GUI チェックリスト

このディレクトリには公式 compose 本体は置きません。Dify 公式リポジトリを別途 clone し、その `docker/` から起動します。  
**GUI 操作は人が行います。エージェントは操作しません。**

推奨比較用 Ollama モデル（24GB RAM 想定）: **`llama3.2:3b`**  
（Dify + 小型モデル同時起動向け。厳しければ `gemma2:2b` に落とす。）

---

## 1. 前提

- Docker Desktop（Apple Silicon）が起動していること
- ホスト側に [Ollama](https://ollama.com/) がインストール済みであること
- メモリ 24GB。Dify と Ollama を同時に動かしたら必ずメモリを確認する（下記「メモリ確認」）

---

## 2. Dify 公式リポジトリの準備

リポジトリ直下（`meeting-ai-demo/`）の **外** に clone する例:

```bash
cd ..
git clone https://github.com/langgenius/dify.git
cd dify/docker
cp .env.example .env
```

`.env` のシークレットは自分で設定する。値をこのリポジトリにコミットしない。

---

## 3. 起動・停止・アップデート・ポート

### 起動

```bash
cd dify/docker
docker compose up -d
docker compose ps
```

ブラウザで `http://localhost/install`（初回）または `http://localhost` を開き、初期管理者を作成してログインできることを確認する。

### 停止

```bash
cd dify/docker
docker compose down
```

データボリュームも消す場合のみ（破壊的）:

```bash
docker compose down -v
```

### アップデート

```bash
cd dify   # 公式リポジトリのルート
git pull
cd docker
docker compose pull
docker compose up -d
docker compose ps
```

### 主なポート（公式 docker compose の一般的な割当）

| 用途 | ホスト側 | 備考 |
|---|---|---|
| Web UI / API 入口 | `80`（Nginx） | ブラウザは `http://localhost` |
| 必要に応じて HTTPS | `443` | 証明書設定時 |
| 内部サービス | compose 内のみ | Postgres / Redis / Weaviate 等はホスト公開しない想定 |

実際の公開ポートは clone した版の `docker-compose.yaml` を確認すること。

---

## 4. ホスト側 Ollama

### 起動とモデル取得

```bash
ollama serve
# 別ターミナル
ollama pull llama3.2:3b
ollama list
```

Docker コンテナからホストの Ollama へは次の URL を使う:

```text
http://host.docker.internal:11434
```

疎通確認（Docker 内から）:

```bash
docker run --rm curlimages/curl:8.5.0 \
  curl -sS http://host.docker.internal:11434/api/tags
```

---

## 5. GUI チェックリスト：Ollama を Dify に登録

人が Dify 画面で実施する。

1. [ ] Dify にログインする
2. [ ] **設定 → モデルプロバイダ** を開く
3. [ ] **Ollama** を選び、ベース URL に `http://host.docker.internal:11434` を入れる
4. [ ] モデル名に `llama3.2:3b`（または採用した小型モデル）を追加する
5. [ ] 「接続テスト」または簡単なチャット／ワークフローで疎通する
6. [ ] 失敗したらホストで `ollama list` と `curl http://127.0.0.1:11434/api/tags` を確認する

---

## 6. GUI チェックリスト：API モデルプロバイダ（Claude または OpenAI）

本番抽出用。キーは Dify の画面（または Dify の `.env`）にだけ置き、このデモリポジトリのコードやログに出さない。

1. [ ] Dify **設定 → モデルプロバイダ** を開く
2. [ ] **Anthropic（Claude）** または **OpenAI** のどちらかを選ぶ
3. [ ] API キーを貼り付け、モデル（例: 利用可能な Claude / GPT）を有効化する
4. [ ] 接続テストで疎通する
5. [ ] チャットまたは空の Workflow の LLM ノードで、当該モデルを選択して短いプロンプトを流し、応答が返ることを確認する

---

## 7. メモリ確認手順（必須）

Dify 起動後、比較用に Ollama モデルも載せた状態で確認する。

### docker stats

```bash
docker stats --no-stream
```

各コンテナの `MEM USAGE` と合計を見る。ホスト全体でスワップ多発・UI カクつきがあれば危険信号。

### Activity Monitor（macOS）

1. [ ] 「アクティビティモニタ」を開く
2. [ ] メモリタブで **メモリ圧力** を確認（黄色・赤が続くなら縮小）
3. [ ] `Docker` / `ollama` の実メモリを確認する

### 逼迫時の対処

1. Ollama モデルを止める／評価時だけ起動する: `ollama stop llama3.2:3b`
2. より小さいモデルへ変更（例: `gemma2:2b`）し、Dify 側のモデル設定も差し替える
3. それでも厳しい場合は、抽出デモ中は API モデルのみ使い、Ollama 比較は別セッションで行う

---

## 8. フェーズ1でエージェントがやらないこと

- Dify へのログイン・初期設定のクリック操作
- モデルプロバイダへの API キー入力
- Workflow の GUI 作成（フェーズ2で人が作り、DSL をエクスポート）
