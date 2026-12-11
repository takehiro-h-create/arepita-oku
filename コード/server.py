#!/usr/bin/env python3
"""あれピタ奥のローカルHTTP受け口（約束v0 (3)の形で返す）。127.0.0.1:8741 だけ。
POST /lesson  台本json(授業の台本の形)を渡す → 保存・場面に切る・教え帳を作る
POST /ask     {student_id,text,asked_at,lesson_hint} → {sentences,scenes,voice_url,card}
GET  /health  GET /voice/<id>.m4a
起動: python3 server.py   （AIは ai.py=claude -p。呼ぶたび 呼び出し記録.jsonl に残る）"""
import json, os, re, sys, time, subprocess, uuid, glob
from flask import Flask, request, jsonify, send_from_directory
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from kiru import kiru
from pipeline import make_notebook, run
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
DATA = os.environ.get("ARE_DATA") or os.path.join(ROOT, "データ", "lessons"); VOICE = os.path.join(ROOT, "声")
os.makedirs(DATA, exist_ok=True); os.makedirs(VOICE, exist_ok=True)
app = Flask(__name__)
app.json.ensure_ascii = False
app.config["MAX_CONTENT_LENGTH"] = 32 * 1024 * 1024   # 音声(16MBまで)と板書記録のための上限
import koe
from koe import bp as koe_bp
app.register_blueprint(koe_bp)
import cards

def load_all():
    L = []
    for p in glob.glob(os.path.join(DATA, "*", "lesson.json")):
        d = json.load(open(p, encoding="utf-8")); L.append((os.path.getmtime(p), d, os.path.dirname(p)))
    return sorted(L, key=lambda x: -x[0])          # 新しく入れた授業が先

ALLOW_FILE = os.path.join(ROOT, "許可する端末.txt")
def allowed_ips():
    ips = {"127.0.0.1", "::1"}
    if os.path.exists(ALLOW_FILE):
        for l in open(ALLOW_FILE, encoding="utf-8"):
            l = l.split("#")[0].strip()
            if l: ips.add(l)
    return ips

def client_ip():
    """相手の住所。Tailscale serve(https)経由だと接続元が127.0.0.1に見えるので、その時だけ
    serveが付ける X-Forwarded-For の先頭(本当の相手)を使う。127.0.0.1自身からの素の呼び出しは従来どおり許可。"""
    ip = request.remote_addr
    if ip in ("127.0.0.1", "::1"):
        xff = request.headers.get("X-Forwarded-For", "").split(",")[0].strip()
        if xff: return xff
    return ip

@app.before_request
def guard():
    """許可リストに無い端末は403（拒否はサーバー.logに残す）。OPTIONSの下見も同じ扱い。"""
    ip = client_ip()
    if ip not in allowed_ips():
        print(f"拒否 {ip} {request.method} {request.path}", flush=True)
        return {"error": "この端末は許可されていません"}, 403

@app.after_request
def cors(resp):
    """iPadのSafariから呼べるように。許可リストを通った端末だけがここまで来る。"""
    resp.headers["Access-Control-Allow-Origin"] = "*"
    resp.headers["Access-Control-Allow-Headers"] = "Content-Type"
    resp.headers["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS"
    resp.headers["Access-Control-Max-Age"] = "600"
    return resp

@app.route("/ask", methods=["OPTIONS"])
@app.route("/lessons", methods=["OPTIONS"])
@app.route("/lesson/<lid>/speakers", methods=["OPTIONS"])
@app.route("/scene/<path:x>", methods=["OPTIONS"])
@app.route("/cards", methods=["OPTIONS"])
@app.route("/cards/<path:x>", methods=["OPTIONS"])
@app.route("/report/<a>/<b>", methods=["OPTIONS"])
@app.route("/lesson", methods=["OPTIONS"])
@app.route("/lesson_audio", methods=["OPTIONS"])
@app.route("/lesson_board", methods=["OPTIONS"])
@app.route("/gamen_zip", methods=["OPTIONS"])
@app.route("/kyoushitsu/kyouzai", methods=["OPTIONS"])
@app.route("/kyoushitsu/reset", methods=["OPTIONS"])
@app.route("/kyoushitsu/ita", methods=["OPTIONS"])
def preflight(**kw): return "", 204

@app.get("/health")
def health(): return {"ok": True, "lessons": [d["lesson_id"] for _, d, _ in load_all()]}

def register(d):
    """台本(JSON) → 場面 → 教え帳 → 保存。/lesson と /lesson_audio の共通の出口。"""
    lid = d["lesson_id"]; dirp = os.path.join(DATA, lid); os.makedirs(dirp, exist_ok=True)
    scenes = kiru(d)
    nb, rec = make_notebook(scenes)
    json.dump(scenes, open(os.path.join(dirp, "scenes.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    json.dump(nb, open(os.path.join(dirp, "notebook.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    json.dump(d, open(os.path.join(dirp, "lesson.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)  # 最後に書く＝登録完了の印
    return {"lesson_id": lid, "scenes": len(scenes), "notebook_items": len(nb), "sec": rec["sec"]}

@app.post("/lesson")
def lesson():
    d = request.get_json(force=True)
    if "lesson_id" not in d: d["lesson_id"] = "L-" + str(d["id"]).upper(); d.setdefault("teacher_id", d.get("先生"))
    return register(d)

@app.post("/lesson_audio")
def lesson_audio():
    """授業の音声(先生の声) → AmiVoice → 時刻つき文字 → 台本 → 場面 → 教え帳。
    multipart: audio(必須), lesson_id(必須・新しい名前), 年, 先生, profileWords。既にある lesson_id は上書きしない(409)。"""
    import tempfile, jugyo_koe
    f = request.files.get("audio"); lid = request.form.get("lesson_id", "").strip()
    if not f or not lid: return {"error": "audio と lesson_id が要ります"}, 400
    if not re.fullmatch(r"[A-Za-z0-9_\-]{1,40}", lid): return {"error": "lesson_id は英数字と-_だけ(40字まで)"}, 400
    if os.path.exists(os.path.join(DATA, lid)): return {"error": "その lesson_id は既にあります(上書きしません)"}, 409
    key = koe._appkey()
    if not key: return {"error": "AmiVoiceの鍵がまだ入っていません", "mock": True}, 503
    tmp = os.path.join(tempfile.mkdtemp(), "in.bin"); f.save(tmp)
    diar = request.form.get("話者分離", request.form.get("speakers", "")).lower() in ("1", "true", "yes")
    try:
        if diar: utts, sent = jugyo_koe.transcribe_diarized(tmp, key, request.form.get("profileWords", ""))
        else: utts, sent = jugyo_koe.transcribe(tmp, key, request.form.get("profileWords", ""), float(os.environ.get("ARE_AMIVOICE_MAX", "2400")))
    except RuntimeError as e: return {"error": str(e)}, 502
    except Exception as e: return {"error": "文字起こしに失敗: " + type(e).__name__}, 502
    if not utts: return {"error": "声が文字になりませんでした"}, 422
    roles = {}
    if diar:                                                      # 話者分離：先生=一番長く話した人(仮)・ほかは生徒1,2,…（名前は声から特定しない）
        roles = jugyo_koe.assign_roles(utts)
        for u in utts: u["who"] = roles.get(u.get("label") or "?", "生徒?")
    script = jugyo_koe.to_script(utts, lid, request.form.get("年", "今年"), request.form.get("先生", ""), end_t=utts[-1]["t_end"])
    script["teacher_id"] = request.form.get("先生", "")
    if diar: script["話者"] = {"決め方": "一番長く話したラベル=先生(仮)・先生が直せる(POST /lesson/<id>/speakers)", "roles": roles, "students": {}, "names": {},
                              "発話": [{"i": i, "t_start": round(u["t_start"], 2), "t_end": round(u["t_end"], 2), "label": u.get("label"), "who": u["who"], "text": u["text"]} for i, u in enumerate(utts)]}
    out = register(script); out.update({"sent_sec": round(sent, 1), "lines": len(script["行"]), "board": "音声からは板書は取れません(空)"})
    if diar: out["話者"] = {"roles": roles, "生徒の発話の数": sum(1 for u in utts if u["who"] != "先生"), "先生の発話の数": sum(1 for u in utts if u["who"] == "先生")}
    return out

def lesson_kind(lid):
    """授業の印：L-TEST…=試し／L-HAYASHI・L-ASR・L-REF…=測る箱／それ以外=本番。"""
    if lid.startswith("L-TEST"): return "試し"
    if lid.startswith(("L-HAYASHI", "L-ASR", "L-REF", "L-MEASURE", "L-SOKU")): return "測る箱"
    return "本番"

@app.get("/lessons")
def lessons_list():
    """登録済みの授業の一覧（新しい順）。画面で授業IDを打たずに選ぶ用。種類=本番/試し/測る箱。"""
    out = []
    for mt, d, dirp in load_all():
        try: n = len(json.load(open(os.path.join(dirp, "scenes.json"), encoding="utf-8")))
        except Exception: n = None
        sp = d.get("話者")
        out.append({"lesson_id": d["lesson_id"], "年": d.get("年"), "先生": d.get("teacher_id") or d.get("先生"), "種類": lesson_kind(d["lesson_id"]),
                    "場面数": n, "話者分離": bool(sp), "生徒の声の数": len({r for r in (sp or {}).get("roles", {}).values() if r != "先生"}) if sp else 0,
                    "板書記録": os.path.exists(os.path.join(dirp, "board.json")), "登録": time.strftime("%Y-%m-%d %H:%M", time.localtime(mt))})
    return {"lessons": out, "count": len(out)}

@app.route("/lesson/<lid>/speakers", methods=["GET", "POST"])
def lesson_speakers(lid):
    """話者分離した授業の、誰が先生か・生徒1,2,…がどの子か(student_id)を先生が直す。
    POST {teacher_label?:"speaker1", students?:{"生徒1":"S-01"}, names?:{"生徒1":"はると"}}。先生を替えると行と場面・教え帳を作り直す(AI1回)。"""
    if not re.fullmatch(r"[A-Za-z0-9_\-]{1,40}", lid): return {"error": "lesson_id の形が違います"}, 400
    lp = os.path.join(DATA, lid, "lesson.json")
    if not os.path.exists(lp): return {"error": "その授業はありません"}, 404
    d = json.load(open(lp, encoding="utf-8")); sp = d.get("話者")
    if not sp: return {"error": "この授業は話者分離つきで登録されていません"}, 409
    if request.method == "GET": return sp
    q = request.get_json(force=True, silent=True) or {}
    if not isinstance(q, dict): return {"error": "JSONの辞書で送ってください"}, 400
    redo = False
    tl = q.get("teacher_label")
    if tl:
        labels = {u["label"] for u in sp["発話"]}
        if tl not in labels: return {"error": "そのラベルはありません", "ラベル": sorted(x for x in labels if x)}, 400
        if sp["roles"].get(tl) != "先生":
            first = {}
            for u in sp["発話"]: first.setdefault(u["label"], u["t_start"])
            sp["roles"] = {tl: "先生", **{lb: f"生徒{i}" for i, lb in enumerate(sorted((l for l in labels if l != tl), key=lambda l: first[l]), 1)}}
            sp["students"] = {}; redo = True
    for k, v in (q.get("students") or {}).items():
        if k not in set(sp["roles"].values()) or k == "先生": continue
        if v is None or (isinstance(v, str) and v.strip() == ""): sp["students"].pop(k, None)      # ""/null＝割り当てを外す（わからないに戻す）
        elif isinstance(v, str) and re.fullmatch(r"[A-Za-z0-9_\-]{1,40}", v): sp["students"][k] = v
    for k, v in (q.get("names") or {}).items():
        if k in set(sp["roles"].values()) and isinstance(v, str) and len(v) <= 20: sp["names"][k] = v
    if redo:
        for u in sp["発話"]: u["who"] = sp["roles"].get(u["label"] or "?", "生徒?")
        for line, u in zip(d["行"], sp["発話"]): line["話す人"] = u["who"]
        d["話者"] = sp; dirp = os.path.join(DATA, lid)
        import shutil; shutil.copy(lp, lp + ".bak-" + time.strftime("%Y%m%d_%H%M%S"))
        scenes = kiru(d); nb, _ = make_notebook(scenes)
        json.dump(scenes, open(os.path.join(dirp, "scenes.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
        json.dump(nb, open(os.path.join(dirp, "notebook.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    d["話者"] = sp; json.dump(d, open(lp, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    return {"roles": sp["roles"], "students": sp["students"], "names": sp["names"], "作り直した": redo}

@app.post("/lesson_board")
def lesson_board():
    """授業中のiPad記録(JSON・形は 授業記録の形v0.md)を、その授業の場面と時刻で結んで保存する。
    lesson_id の授業(場面)が先に登録されている必要がある。既に記録があるときは ?replace=1 の時だけ置き換える(古い物は控えに残す)。"""
    import board, shutil
    d = request.get_json(force=True, silent=True)
    errs = board.validate(d)
    if errs: return {"error": "記録の形が違います", "details": errs}, 400
    lid = d["lesson_id"]
    if not re.fullmatch(r"[A-Za-z0-9_\-]{1,40}", str(lid)): return {"error": "lesson_id は英数字と-_だけ"}, 400
    dirp = os.path.join(DATA, lid); sp = os.path.join(dirp, "scenes.json")
    if not os.path.exists(os.path.join(dirp, "lesson.json")): return {"error": "その授業はまだ登録されていません(先に /lesson か /lesson_audio)"}, 404
    bp = os.path.join(dirp, "board.json")
    if os.path.exists(bp):
        if request.args.get("replace") != "1": return {"error": "この授業には記録が既にあります(置き換えるなら ?replace=1)"}, 409
        shutil.copy(bp, bp + ".bak-" + time.strftime("%Y%m%d_%H%M%S"))
    scenes = json.load(open(sp, encoding="utf-8"))
    bound, outside = board.bind(scenes, d)
    json.dump(d, open(bp, "w", encoding="utf-8"), ensure_ascii=False)
    json.dump(bound, open(os.path.join(dirp, "scenes_board.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    return {"lesson_id": lid, "scenes": len(scenes), "events": len(d["events"]), "bound_events": len(d["events"]) - outside, "outside_events": outside,
            "scenes_with_board": sum(1 for v in bound.values() if v["board"]["strokes"])}

GAMEN = os.environ.get("ARE_GAMEN") or os.path.join(ROOT, "画面公開")          # /gamen/ で配る画面一式の置き場
GAMEN_OK = {".html", ".js", ".css", ".png", ".jpg", ".jpeg", ".gif", ".svg", ".webp", ".ico", ".json", ".txt", ".m4a", ".mp3", ".wav", ".woff", ".woff2"}
GAMEN_SENDERS = {x.strip() for x in os.environ.get("ARE_GAMEN_SENDERS", "").split(",") if x.strip()}   # 送れるのは ARE_GAMEN_SENDERS に書いた住所だけ

@app.post("/gamen_zip")
def gamen_zip():
    """画面一式(zip)を受け取り /gamen/ で配る。送れるのは ARE_GAMEN_SENDERS に書いた住所だけ。中身は html/js/css/画像/json/音声だけ。
    送るたびに前の版は 画面公開.bak-日時/ に残す。zip(multipart の file か、本体そのまま)・100MBまで・200ファイルまで。"""
    import zipfile, io, shutil, tempfile
    if client_ip() not in GAMEN_SENDERS: return {"error": "この端末は画面を送れません"}, 403
    data = request.files["file"].read() if (request.mimetype == "multipart/form-data" and "file" in request.files) else request.get_data()   # Content-Typeが何でも本体を読む
    try: z = zipfile.ZipFile(io.BytesIO(data))
    except Exception: return {"error": "zipとして読めません"}, 400
    infos = [i for i in z.infolist() if not i.is_dir()]
    if not infos or len(infos) > 200: return {"error": "ファイル数が0または200超"}, 400
    if sum(i.file_size for i in infos) > 100 * 1024 * 1024: return {"error": "展開後が100MBを超えます"}, 400
    bad = []; names = []
    for i in infos:
        n = i.filename.replace("\\", "/")
        base = n.split("/")[-1]
        if n.startswith("/") or ".." in n.split("/") or base.startswith(".") or n.startswith("__MACOSX/"):
            if n.startswith("__MACOSX/") or base.startswith("."): continue   # Macのzipの付録(._xxx, .DS_Store)は黙って捨てる
            bad.append(n); continue
        if os.path.splitext(base)[1].lower() not in GAMEN_OK: bad.append(n); continue
        names.append((i, n))
    if bad: return {"error": "許可されない種類・場所のファイルがあります", "files": bad[:20]}, 400
    if not names: return {"error": "使えるファイルがありません"}, 400
    tops = {n.split("/")[0] for _, n in names}
    if len(tops) == 1 and all("/" in n for _, n in names):   # 全部が1つのフォルダの中なら、そのフォルダ名は外す(住所を /gamen/seito.html にするため)
        names = [(i, n.split("/", 1)[1]) for i, n in names]
    tmp = tempfile.mkdtemp(); 
    for i, n in names:
        dst = os.path.join(tmp, n); os.makedirs(os.path.dirname(dst), exist_ok=True)
        with z.open(i) as f, open(dst, "wb") as g: shutil.copyfileobj(f, g)
    if os.path.exists(GAMEN): shutil.move(GAMEN, GAMEN + ".bak-" + time.strftime("%Y%m%d_%H%M%S"))
    shutil.move(tmp, GAMEN)
    return {"files": len(names), "url_example": "/gamen/" + (next((n for _, n in names if n.endswith("seito.html")), names[0][1]))}

@app.get("/gamen/")
@app.get("/gamen/<path:f>")
def gamen(f="index.html"):
    if not os.path.isdir(GAMEN): return {"error": "画面がまだ送られていません"}, 404
    return send_from_directory(GAMEN, f)

# ---- 授業中の教室：先生と生徒のiPadの間で線(出来事)を受け渡す（画面側のサーバーと同じ形を奥の根元へ）----
import threading
KYO_LOCK = threading.Condition(); KYO = {"seq": 0, "items": []}      # seq は減らない。出来事は {seq, type, ...}
KYO_MAX_ITEMS = 50000; KYO_MAX_ITEM_BYTES = 256 * 1024
KYOUZAI = os.environ.get("ARE_KYOUZAI") or os.path.join(ROOT, "データ", "教材")   # /gamen_zip で画面を入れ替えても消えない場所
KZ_OK = {".jpg": lambda d: d[:3] == b"\xff\xd8\xff", ".jpeg": lambda d: d[:3] == b"\xff\xd8\xff", ".png": lambda d: d[:4] == b"\x89PNG",
         ".pdf": lambda d: d[:4] == b"%PDF", ".webp": lambda d: d[:4] == b"RIFF" and d[8:12] == b"WEBP", ".heic": lambda d: d[4:8] == b"ftyp"}   # 拡張子と中身の頭の印が合う物だけ

@app.post("/kyoushitsu/ita")
def kyo_post():
    e = request.get_json(force=True, silent=True)
    if not isinstance(e, dict) or "type" not in e: return {"error": "type が要ります"}, 400
    if len(json.dumps(e, ensure_ascii=False)) > KYO_MAX_ITEM_BYTES: return {"error": "1件が大きすぎます(256KBまで)"}, 413
    with KYO_LOCK:
        if len(KYO["items"]) >= KYO_MAX_ITEMS: return {"error": "出来事が多すぎます(resetしてください)"}, 429
        KYO["seq"] += 1; e["seq"] = KYO["seq"]; KYO["items"].append(e); KYO_LOCK.notify_all()
        return {"seq": KYO["seq"]}

@app.get("/kyoushitsu/ita")
def kyo_get():
    try: since = int(request.args.get("since", 0) or 0)
    except ValueError: return {"error": "since は整数"}, 400
    with KYO_LOCK:
        if not [1 for e in KYO["items"] if e["seq"] > since]: KYO_LOCK.wait(timeout=8)     # 新しい物が来るまで最大8秒待つ（待つのはこの1本だけ。他の口は別スレッドで動く）
        r = {"items": [e for e in KYO["items"] if e["seq"] > since], "seq": KYO["seq"]}
    resp = jsonify(r); resp.headers["Cache-Control"] = "no-store"; return resp

@app.post("/kyoushitsu/reset")
def kyo_reset():
    with KYO_LOCK:
        KYO["seq"] += 1; KYO["items"] = [{"seq": KYO["seq"], "type": "reset"}]; KYO_LOCK.notify_all()
        return {"seq": KYO["seq"]}

@app.post("/kyoushitsu/kyouzai")
def kyo_zai():
    """教材（画像・PDF）の本体を受け取り、画面から相対 kyouzai/<名前> で開ける形で返す（/gamen/kyouzai/ で配る）。15MBまで。"""
    name = request.args.get("name", "kyouzai.jpg")
    ext = os.path.splitext(name)[1].lower()
    if ext not in KZ_OK: return {"error": "画像かPDFだけです(jpg/jpeg/png/pdf/heic/webp)"}, 400
    data = request.get_data()
    if not data or len(data) > 15 * 1024 * 1024: return {"error": "空か15MB超です"}, 400
    if not KZ_OK[ext](data): return {"error": "拡張子と中身が合いません"}, 400
    fn = time.strftime("%Y%m%d_%H%M%S") + "_" + uuid.uuid4().hex[:4] + ext
    os.makedirs(KYOUZAI, exist_ok=True)
    with open(os.path.join(KYOUZAI, fn), "wb") as f: f.write(data)
    return {"url": "kyouzai/" + fn}

@app.get("/gamen/kyouzai/<path:fn>")
def kyo_zai_get(fn):
    if os.path.splitext(fn)[1].lower() not in KZ_OK: return {"error": "教材ではありません"}, 404
    r = send_from_directory(KYOUZAI, fn); r.headers["X-Content-Type-Options"] = "nosniff"; return r

def ipad_info(lid, sid):
    """授業中のiPad記録を結んである授業なら、その場面のページ・問題・板書の線の情報（無ければ None）。"""
    try: return json.load(open(os.path.join(DATA, lid, "scenes_board.json"), encoding="utf-8")).get(sid)
    except Exception: return None

def say(text):
    vid = uuid.uuid4().hex[:10]; aiff = os.path.join(VOICE, vid + ".aiff"); m4a = os.path.join(VOICE, vid + ".m4a")
    try:
        subprocess.run(["say", "-v", "Kyoko", "-o", aiff, text], check=True, timeout=30)
        subprocess.run(["afconvert", "-f", "m4af", "-d", "aac", aiff, m4a], check=True, timeout=30)
        os.remove(aiff); return f"/voice/{vid}.m4a"
    except Exception:
        return None

@app.get("/voice/<f>")
def voice(f): return send_from_directory(VOICE, f)

def final_board(board):
    """板書の最終の姿：「直す」は、直す前の書き込みを直した後に置き換える（間違いを見せない）。"""
    out = []
    for b in board:
        if b.get("種類") == "直す":
            out = [b["後"] if x == b.get("前") else x for x in out]
            if b.get("後") not in out: out.append(b["後"])
        elif b.get("内容"): out.append(b["内容"])
    return out

cards.register_report(DATA); app.register_blueprint(cards.bp)

def scene_out(sc):
    """場面1件を /ask の scenes の1件と同じ形で（板書・先生の声つき）。/ask と GET /scene/<id> の共通の出口。"""
    return {"scene_id": sc["scene_id"], "lesson_id": sc["lesson_id"], "t_start": sc["t_start"],
            "t_end": sc["t_end"], "board_png": None, "audio_url": None,
            "見出し": sc.get("見出し"),
            "koe_moji": [{"t": l["t"], "text": l["text"]} for l in sc["lines"] if l.get("who", "先生") == "先生"],   # 先生の声の文字（画面側チームの頼み）
            "board_text": final_board(sc["board"]),
            "ipad": ipad_info(sc["lesson_id"], sc["scene_id"])}

@app.get("/scene/<path:scene_id>")
def scene_get(scene_id):
    """場面IDから場面を返す（例: /scene/L-KOTOSHI%23S04 ← # は %23 で送る）。保護者レポートの根拠から場面を開く用。"""
    lid = scene_id.split("#")[0]
    if not re.fullmatch(r"[A-Za-z0-9_\-]{1,40}", lid): return {"error": "scene_id の形が違います"}, 400
    try: sc = json.load(open(os.path.join(DATA, lid, "scenes.json"), encoding="utf-8"))
    except Exception: return {"error": "その授業はありません"}, 404
    s = next((x for x in sc if x["scene_id"] == scene_id), None)
    return scene_out(s) if s else ({"error": "その場面はありません"}, 404)

@app.post("/ask")
def ask_():
    q = request.get_json(force=True); hint = q.get("lesson_hint")
    q["text"] = q.get("text") or q.get("question") or q.get("質問")          # "question" でも "質問" でも受ける
    if not q["text"]: return {"error": "text（質問の文）がありません"}, 400
    lessons = load_all()
    if not lessons: return {"error": "授業がまだ登録されていません"}, 409
    lessons.sort(key=lambda x: (x[1]["lesson_id"] != hint,))     # 今日(hint)を先頭、あとは新しい順（安定ソート）
    scenes, nb, tag = [], [], {}
    for rank, (_, d, dirp) in enumerate(lessons):
        sc = json.load(open(os.path.join(dirp, "scenes.json"), encoding="utf-8"))
        n = json.load(open(os.path.join(dirp, "notebook.json"), encoding="utf-8"))
        label = f'{d.get("年", "")}の授業' + ("（今日・先に使う）" if rank == 0 and hint else "")
        for s in sc: s["lesson_label"] = label
        scenes += sc; nb += [{**i, "授業": label} for i in n]
    cs_, cn_ = cards.answered_materials(); scenes += cs_; nb += cn_      # 先生が質問カードに答えた内容も根拠として引ける
    t0 = time.time(); sid_ = str(q.get("student_id") or "")
    try:
        res, recs = run(q["text"], scenes, nb)
    except Exception as e:                       # AIの失敗で受け口を落とさない（測定は次の質問へ進める）
        return {"error": "AI呼び出しに失敗: " + str(e)[:200], "sentences": [], "scenes": [], "voice_url": None, "card": None}, 502
    by = {s["scene_id"]: s for s in scenes}
    used = []
    for s in res["sentences"]:
        for sid in s.get("scene_ids", []):
            if sid in by and sid not in used: used.append(sid)
    out_scenes = [scene_out(by[sid]) for sid in used]
    card = res["card"]; hl = hint or (lessons[0][1]["lesson_id"])
    stuck = cards.stuck_place(DATA, hl, sid_, cards.lesson_t(q, DATA, hl))
    if not res["sentences"]:                 # 授業に無い／門番で全部落ちた → 先生への質問カード（雑談は作らない）
        try: card = cards.make_card(q["text"], scenes, nb, sid_, hl, stuck, "授業に無い" if res["card"] else "門番で落ちた")
        except Exception as e: card = {"種類": "授業に無い", "送った先": "先生", "質問": q["text"], "作れなかった理由": type(e).__name__}
    cards.log_ask(sid_, hl, q["text"], "答えた" if res["sentences"] else ("雑談" if (card or {}).get("種類") == "雑談" else "カード"), (card or {}).get("id"), stuck)
    voice_url = say("。".join(s["text"] for s in res["sentences"])) if res["sentences"] else None
    return {"sentences": [{k: v for k, v in s.items() if k != "gate"} for s in res["sentences"]],
            "scenes": out_scenes, "voice_url": voice_url, "card": card,
            "dropped": len(res["dropped"]), "stats": res["stats"], "sec": round(time.time() - t0, 1)}

if __name__ == "__main__":
    import threading
    test_port = os.environ.get("ARE_PORT")   # 試験用の別サーバー（127.0.0.1だけ）
    if test_port:
        app.run(host="127.0.0.1", port=int(test_port), threaded=True); raise SystemExit
    app.run(host="127.0.0.1", port=8741, threaded=True)
