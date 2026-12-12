"""声→文字の中継（約束v0 (4)）。POST /koe
送る：音声ファイル本体（multipartの audio ／または body そのまま）＋ profileWords, mode（フォーム欄 か URLの ?profileWords=..&mode=..）
返る：{"text": "...", "words": [{"w","t_start","t_end"}...], "mock": true|false}
鍵：環境変数 AMIVOICE_APPKEY だけ。値は画面・記録・応答に出さない。
鍵が無いあいだは試し口（mock）として偽の答えを返す。鍵を入れた瞬間から本物に切り替わる（再起動不要）。
"""
import json, os, subprocess, uuid, urllib.parse, urllib.request, urllib.error
from flask import Blueprint, request, jsonify

bp = Blueprint("koe", __name__)
URL = os.environ.get("ARE_AMIVOICE_URL") or "https://acp-api.amivoice.com/v1/nolog/recognize"   # 記録を残さない入口（同期）
MAX_BYTES = 16 * 1024 * 1024

def _appkey():
    """環境変数 AMIVOICE_APPKEY から鍵を読む。無ければ None（→試し口）。値はこの関数の外に出さない（記録・表示しない）。"""
    return os.environ.get("AMIVOICE_APPKEY", "").strip() or None

def _multipart(fields, fname, data):
    b = uuid.uuid4().hex; out = b""
    for k, v in fields.items():
        out += (f'--{b}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n').encode()
    out += (f'--{b}\r\nContent-Disposition: form-data; name="a"; filename="{fname}"\r\n'
            f'Content-Type: application/octet-stream\r\n\r\n').encode() + data + f"\r\n--{b}--\r\n".encode()
    return out, f"multipart/form-data; boundary={b}"

def _post(key, audio, words, diarize=False, teacher=""):
    """AmiVoiceへ送って生の返事(JSON)を返す。"""
    try:
        import kikichigai; words = kikichigai.merge_words(words, teacher)      # その先生のクセ帳の「正しい語」を足す（先生が分かる口だけ）
    except Exception: pass
    d = "grammarFileNames=-a-general"
    if words: d += " profileWords=" + urllib.parse.quote(words, safe="")   # 公式の例どおり、値は%エンコード（空白=%20・|=%7C・日本語はUTF-8）
    if diarize: d += " segmenterProperties=useDiarizer=1"      # 話者分離（同期HTTP）。公式: speaker-diarization
    body, ctype = _multipart({"u": key, "d": d}, "voice", audio)
    req = urllib.request.Request(URL, body, {"Content-Type": ctype})
    return json.loads(urllib.request.urlopen(req, timeout=60).read().decode("utf-8"))

def error_of(j):
    """AmiVoiceの失敗ならメッセージ、成功なら None（失敗を「聞き取れなかった」に見せない）。"""
    code = str(j.get("code") or "").strip(); msg = str(j.get("message") or "").strip()
    if code or (not j.get("text") and msg): return msg or ("AmiVoiceのエラー code=" + code)
    return None

def _real(key, audio, words, teacher=""):
    j = _post(key, audio, words, teacher=teacher)
    e = error_of(j)
    if e: return {"error": e, "mock": False}
    ws = []
    for res in j.get("results", []):
        for t in res.get("tokens", []):
            ws.append({"w": t.get("written"), "r": t.get("spoken"), "t_start": t.get("starttime", 0) / 1000, "t_end": t.get("endtime", 0) / 1000})
    out = {"text": j.get("text", ""), "words": ws, "mock": False}
    if os.environ.get("ARE_YOMI", "1") == "1":              # 読み直しの層（式の記号に直す）。元の文字も残す
        import yomi
        y = yomi.fix(out["text"], ws); out.update({"text": y["text"], "text_raw": y["text_raw"], "読み直し": y["applied"], "記号化": y["記号化"]})
        import kikichigai; t2, kk = kikichigai.fix(out["text"], teacher)
        if kk: out.update({"text": t2, "聞き違い帳": kk})
    return out

@bp.route("/koe", methods=["POST"])
@bp.route("/koe", methods=["OPTIONS"])
def koe():
    if request.method == "OPTIONS": return "", 204
    if request.mimetype == "multipart/form-data":
        f = request.files.get("audio"); audio = f.read() if f else b""
        words = request.form.get("profileWords", request.args.get("profileWords", ""))
        mode = request.form.get("mode", request.args.get("mode", "質問")); teacher = request.form.get("teacher", request.args.get("teacher", ""))
    else:   # 本体がそのまま音声（フォームとして読まない）
        audio = request.get_data()
        words = request.args.get("profileWords", ""); mode = request.args.get("mode", "質問"); teacher = request.args.get("teacher", "")
    if not audio: return jsonify({"error": "音声が空です"}), 400
    if len(audio) > MAX_BYTES: return jsonify({"error": "音声が大きすぎます(16MBまで)"}), 413
    key = _appkey()
    if not key:   # 試し口：偽の答え。画面のつなぎ確認用
        return jsonify({"text": "（試し口の偽の答え）平方完成のやり方を教えて" if mode == "質問" else "（試し口の偽の答え）頂点は(1, 2)です",
                        "words": [], "mock": True, "bytes": len(audio), "mode": mode})
    try:
        import tempfile, jugyo_koe   # 送る前に、月の無料枠(3600秒)の手前で止める（授業口の試験上限300秒とは別）
        tf = tempfile.NamedTemporaryFile(suffix=".bin"); tf.write(audio); tf.flush()
        try: dur = jugyo_koe.duration(tf.name)
        except Exception: dur = 0.0
        try: jugyo_koe.check_cap(dur)
        except RuntimeError as ce: return jsonify({"error": str(ce), "mock": False}), 429
        r = _real(key, audio, words, teacher)
        jugyo_koe.ledger_add(dur)
        return (jsonify(r), 502) if "error" in r else jsonify(r)
    except Exception as e:
        return jsonify({"error": "AmiVoiceに届かない: " + type(e).__name__}), 502   # 詳細に鍵が混ざらないよう型名だけ
