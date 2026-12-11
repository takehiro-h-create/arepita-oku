# あれピタ学習の「奥」（質問 → 答え → 根拠の場面 → 門番）  再現キット

授業の記録（先生の声の文字・板書）から、生徒の質問に **先生の授業の言い方で** 答える仕組みの「奥」側です。
答えの一文ごとに「授業のどの場面に書いてあるか」を結び、結べない文は **機械の確認＋別のAIの門番** で落とします。
このフォルダの中身は **すべて架空のデータ**（架空の先生・架空の台本・合成音）だけです。実在の生徒・先生・鍵・住所は入っていません。

## 5分で動かす

必要なもの：Python 3.9以上、`ffmpeg`（声を使うときだけ：Macは `brew install ffmpeg`、Ubuntuは `sudo apt install ffmpeg`）。

```bash
python3 -m venv .venv && source .venv/bin/activate     # Windowsは .venv\Scripts\activate
pip install -r requirements.txt
```

### 鍵は2つ。どちらも **任意**（無くても動く）
| 環境変数 | あると | 無いと |
|---|---|---|
| `ANTHROPIC_API_KEY` | AI（答える役・門番）を Anthropic API で呼ぶ | 手元に `claude`（Claude Code）があればそれを `claude -p` で呼ぶ。それも無ければ **試し口**（AIではなく、授業の文面を機械で拾う見本の答え） |
| `AMIVOICE_APPKEY` | 声→文字を AmiVoice（日本語の音声認識）に送る | `/koe` は偽の答え（`"mock": true`）を返す |

```bash
export ANTHROPIC_API_KEY=...     # 任意
export AMIVOICE_APPKEY=...       # 任意（AmiVoiceの無料枠は月60分）
```
どの口を使っているかは `python3 コード/ai.py` で確かめられます（`使う口: api / claude / sample`）。`ARE_AI=sample` のように固定もできます。

### サーバーを起こす（自分のPCの中だけ・127.0.0.1）
```bash
python3 コード/server.py        # → http://127.0.0.1:8741
```
別の画面で、授業を登録して質問します（台本は `見本データ/` にあります）。
```bash
curl -s -X POST 127.0.0.1:8741/lesson -H 'Content-Type: application/json' --data-binary @見本データ/daihon_kotoshi.json
curl -s -X POST 127.0.0.1:8741/lesson -H 'Content-Type: application/json' --data-binary @見本データ/daihon_kyonen.json

# 質問 → 答え（一文ごとに根拠の場面つき）。授業に無い質問は sentences が空で、card（先生へ回す）が付く
curl -s -X POST 127.0.0.1:8741/ask -H 'Content-Type: application/json' \
  -d '{"student_id":"S-01","text":"平方完成のやり方を教えて","lesson_hint":"L-KOTOSHI"}'

# 声 → 文字（鍵が無ければ mock:true の偽の答え）
curl -s -X POST --data-binary @見本データ/合成音/先生の答え.wav "127.0.0.1:8741/koe?mode=質問"

# 授業の声 → 場面と教え帳（AmiVoiceの鍵が要る。鍵が無ければ 503 で断る）
curl -s -X POST 127.0.0.1:8741/lesson_audio -F lesson_id=L-MY-0001 -F 年=今年 -F 先生=森川先生 \
  -F audio=@見本データ/合成音/授業2分.wav -F "profileWords=二次関数 にじかんすう|頂点 ちょうてん"
```

### 試験を1本で回す
```bash
python3 試験.py            # または  make test
python3 試験.py --質問数 5  # 5問だけ
```
出るもの：
1. **30問の数字**：配る答えに残った根拠の無い文（0であるべき）／門番が落とした文／「まだ無い」と言えた数／探し落とし・去年今年の取り違え／当てはめ問題の正解。
2. **授業2分の比較**：合成音の先生の声を文字にして台本と比べた一致率（読み直しの層の前→後）。鍵があれば AmiVoice へ約120秒を **1回だけ** 送る。無ければ `見本データ/保存済みの返し/` を使う（送信なし）。

> **試し口のとき①の数字はAIの質ではありません**（配線の確認です）。答えの質は、`ANTHROPIC_API_KEY` か `claude` で測ってください。AIの返しは毎回少し変わるので、数字は±数問ぶれます。

## 中身
- `コード/` … `server.py`（受け口）／`kiru.py`（場面に切る・機械）／`pipeline.py`（教え帳・答える・門番）／`ai.py`（AIの3つの口）／`koe.py`・`jugyo_koe.py`（AmiVoice）／`yomi.py`（読み直しの層：声で「イコール」と聞こえた所を式の記号に直す、規則は `読み直し規則.csv`）／`kazoeru.py`（数え方）／`cards.py`（質問カードと保護者レポート）
- `見本データ/` … 架空の台本（今年・去年）、質問30問、合成音、保存済みの返し
- 範囲：ローカルで動かす実験用。認証は無く、127.0.0.1にだけ待ち受けます（そのまま外に出さないでください）。

## 注意
- AmiVoice：記録を残さない入口（`/v1/nolog/recognize`）を使います。無料枠は月60分。上限は環境変数 `ARE_AMIVOICE_MAX`（秒・既定2400）。
- 試験 `kazoeru.py` は `測定/` に結果を書きます。
