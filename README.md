# あれピタ学習の「奥」（質問 → 答え → 根拠の場面 → 門番）  再現キット

授業の記録（先生の声の文字・板書）から、生徒の質問に **先生の授業の言い方で** 答える仕組みの「奥」側です。
答えの一文ごとに「授業のどの場面に書いてあるか」を結び、結べない文は **機械の確認＋別のAIの門番** で落とします。
このフォルダの中身は **すべて架空のデータ**（架空の先生・架空の台本・合成音）だけです。実在の生徒・先生・鍵・住所は入っていません。

## 5分で動かす

必要なもの：Python 3.9以上、`ffmpeg`（声を使うとき・長い授業の区切りの試験に：Macは `brew install ffmpeg`、Ubuntuは `sudo apt install ffmpeg`。無ければその試験だけ飛ばします）。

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
python3 試験.py --質問数 5  # 30問のうち5問だけ
python3 試験_部品.py        # ③だけ（部品の試験・数秒）
```
出るもの（**鍵なしで最後まで通ります**）：
1. **30問の数字**：配る答えに残った根拠の無い文（0であるべき）／門番が落とした文／「まだ無い」と言えた数／探し落とし・去年今年の取り違え／当てはめ問題の正解。
2. **授業2分の比較**：合成音の先生の声を文字にして台本と比べた一致率（読み直しの層の前→後）。鍵があれば AmiVoice へ約120秒を **1回だけ** 送る。無ければ `見本データ/保存済みの返し/` を使う（送信なし）。
3. **部品の試験（③・30項目）**：下の表の部品を、架空データで1つずつ動かす（`✓` が並びます）。

> **試し口のとき①の数字はAIの質ではありません**（配線の確認です）。答えの質は、`ANTHROPIC_API_KEY` か `claude` で測ってください。AIの返しは毎回少し変わるので、数字は±数問ぶれます。

## 鍵なしで何が動き、鍵ありで何が動くか
| 部品 | 鍵なし（この試験で動く） | 鍵あり（`ANTHROPIC_API_KEY` か `claude`／`AMIVOICE_APPKEY`） |
|---|---|---|
| 式に戻す（`shiki_hyouki.py`・`shiki_jissei.py`・`yomi.py`） | 規則だけで「x マイナス 2 の二乗」→`(x−2)²`、AmiVoiceの実際の返り（`Xの事情`）→`x²`。`POST /shiki_kakunin` | 規則で直らない文だけAIで直す（`ai=True`） |
| クセ帳・聞き取り校正係（`kikichigai.py`・`kosei.py`） | 先生が直した聞き違いを覚えて次から直す（先生ごと） | 迷った語だけAIが「ここは『二乗』？」と聞く |
| カードの裏・一歩カード（`bunrui.py`・`cards.py`） | 機械で3段のカードと「計算の一歩」（前の式→後の式・操作）を作る | 種類が機械とAIで割れたものだけAIが決める |
| 質問の種類で探す（`bunrui.hiku`・`seichou.py`） | 式で引く・言葉で引く（先生の原文と声の区間を返す） | 答えを作るAI |
| 門番5段（`monban.py`・`pipeline.py`） | 機械の確認・計算（sympy）・先生の言葉との照合・一歩の飛ばしを先生の原文で補う | 門番AI・別会社AI（Codex 等・手元に入れた時だけ）、答えを作るAI |
| 板書を読む係（`ita_yomu.py`・`board.py`） | 線を時間で区切る・画像に描く・声と板書の突き合わせ・`type:point`（指す）の受け取り・AIが直した所の一覧と1タップで戻す（`/naoshi`） | 画像から式・図を読む（`claude` の画像読み）、食い違いの判断 |
| ちがうかも（`POST/GET /chigau_kamo`・`/chigau_kamo/torikeshi`） | 生徒の一押しを記録し、取り消せる（AIは何も直さない） | － |
| 長い授業（`jugyo_koe.py`・`koe.py`） | 無音の所で45秒以内に区切る・`code=o`（確かさ不足）の区間は飛ばす・円の止め・声を先に保存 | 実際にAmiVoiceへ送る |
| 声・画面のまわり（`server.py`・`tsunagi.py`） | 取り込みの最後のつなぎ（カードの裏→板書の読み取り→図）。`/shashin`・`/lesson_board` | － |

## 記事のどの山場がどのファイルか
| 記事 | 内容 | ファイル（`コード/`） |
|---|---|---|
| 山場① 同じ時計の授業索引 | 単語の時刻で場面・行を結ぶ | `jugyo_koe.py`・`kiru.py`・`pipeline.py` |
| 山場② 耳を鍛える | 先生ごとのクセ帳・聞き取り校正係 | `kikichigai.py`・`kosei.py` |
| 山場③ 目を足す（耳と目の突き合わせ） | 板書の線を読み、声と答え合わせ、AIが直して印、1タップで戻す | `ita_yomu.py`・`board.py`（`point`）・`tsunagi.py` |
| 山場④ 声を式に戻す | 話し言葉→式、AmiVoiceの返り方への対応 | `shiki_hyouki.py`・`shiki_jissei.py`・`yomi.py` |
| 山場⑤ カードの裏を持つ授業索引 | 3段のカード・種類・一歩カード | `bunrui.py`・`cards.py` |
| 山場⑥ 「なんでこの式？」を一歩に落とす検索 | 式で引く・質問の言い方で種類を変える | `bunrui.py`（`hiku`）・`seichou.py`・`server.py`（`/ask`） |
| 山場⑦ 一文ずつの根拠IDと二重の門番 | 計算・言葉・別会社AI・一歩の補い | `monban.py`・`pipeline.py` |
| そのほか | 長い授業45秒・円の止め・声を先に保存・ちがうかも・写真 | `jugyo_koe.py`・`koe.py`・`server.py` |

## 中身
- `コード/` … 上の表のとおり。`server.py`（受け口）／`ai.py`（AIの3つの口）／`kazoeru.py`（数え方）。
- `見本データ/` … 架空の台本（今年・去年）、質問30問、合成音、保存済みの返し。**実在の先生・生徒・声・板書は入っていません。**
- `試験.py`（全部）・`試験_部品.py`（部品だけ）
- 範囲：ローカルで動かす実験用。認証は無く、127.0.0.1にだけ待ち受けます（そのまま外に出さないでください）。

## 注意
- AmiVoice：記録を残さない入口（`/v1/nolog/recognize`）を使います。無料枠は月60分。送る前に、無料の3600秒を超えた分を1秒0.05円で数え、1万円の手前で止めます（`ARE_AMIVOICE_MAX`＝秒の上限は試験用の追加の止め）。
- 板書を読む係の「画像→式」は手元の `claude`（Claude Code）が要ります。無い環境では、読み取りを外から渡す形（試験）で動きます。
- 試験 `kazoeru.py` は `測定/` に結果を、サーバーは `データ/` に授業・クセ帳などを書きます（どちらも git には入りません）。
