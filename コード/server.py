#!/usr/bin/env python3
"""あれピタ奥のローカルHTTP受け口（約束v0 (3)の形で返す）。127.0.0.1:8790 だけ。
POST /lesson  台本json(台本係チームの形)を渡す → 保存・場面に切る・教え帳を作る
POST /ask     {student_id,text,asked_at,lesson_hint} → {sentences,scenes,voice_url,card}
GET  /health  GET /voice/<id>.m4a
起動: python3 server.py   （AIは ai.py=claude -p。呼ぶたび 呼び出し記録.jsonl に残る）"""
import json, os, re, sys, time, subprocess, uuid, glob, shutil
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
import cards, seichou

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
    try:
        mp = os.path.join(ITA_MACHI, lid + ".ita.jsonl")
        if os.path.exists(mp):
            with open(mp, "rb") as a_, open(os.path.join(dirp, "ita.jsonl"), "ab") as b_: shutil.copyfileobj(a_, b_)
            os.replace(mp, mp + ".写し済み")
    except Exception: pass
    hy = None
    try:                                  # 先生の声を式で見せる「表示」を足す（取り込みの最後・失敗しても取り込みは成功のまま）
        import shiki_hyouki; shiki_hyouki.DATA = DATA; hy = shiki_hyouki.apply_lesson(lid, ai=False)
    except Exception as e: hy = {"error": type(e).__name__ + ": " + str(e)[:120]}
    try:
        import tsunagi; tsunagi.start(lid, DATA)          # カードの裏(一歩カード)・板書の線の読み取り・図を、裏で作る（失敗しても取り込みは成功のまま・結果は 取り込み記録.json）
    except Exception: pass
    return {"lesson_id": lid, "scenes": len(scenes), "notebook_items": len(nb), "sec": rec["sec"], "表示": ({"表示を足した行": len(hy)} if isinstance(hy, dict) and "error" not in hy else hy)}

@app.post("/lesson")
def lesson():
    d = request.get_json(force=True)
    if "lesson_id" not in d: d["lesson_id"] = "L-" + str(d["id"]).upper(); d.setdefault("teacher_id", d.get("先生"))
    return register(d)

def _koe_detail(e, key=""):
    """文字起こし失敗の中身：AmiVoiceのHTTP番号・理由・本文の頭（400字まで・鍵は伏せる）。"""
    import urllib.error
    parts = [type(e).__name__]
    if isinstance(e, urllib.error.HTTPError):
        parts.append(f"HTTP {e.code} {e.reason}")
        try: parts.append("本文: " + e.read().decode("utf-8", "replace")[:300])
        except Exception: pass
    else: parts.append(str(e))
    out = " ／ ".join(x for x in parts if x)
    if key: out = out.replace(key, "***")
    return out[:400]

SHASHIN_UKE = os.environ.get("ARE_SHASHIN_UKE") or os.path.join(ROOT, "..", "佐々木さんチームへ", "写真の受け口")
SHASHIN_MAX = 20 * 1024 * 1024

@app.post("/shashin")
def shashin():
    """板の写真を受ける。multipart: file(必須・jpg/png/heic・20MBまで)・name(先生 か 生徒)・lesson_id(任意)。
    lesson_id あり→ データ/写真/<lesson_id>/<ミリ秒>_<name>.<拡張子>（上書きしない）／なし→ 写真の受け口/<name>.<拡張子>（同名は .bak-日時 へ移す）。"""
    f = request.files.get("file"); name = request.form.get("name", "").strip(); lid = request.form.get("lesson_id", "").strip()
    if not f: return {"error": "file がありません"}, 400
    if name not in ("先生", "生徒"): return {"error": "name は 先生 か 生徒 だけ"}, 400
    if lid and not re.fullmatch(r"L-[A-Za-z0-9\-]{1,60}", lid): return {"error": "lesson_id は L- で始まる英数字とハイフンだけ"}, 400
    data = f.read(SHASHIN_MAX + 1)
    if len(data) > SHASHIN_MAX: return {"error": "20MBまでです"}, 413
    if data[:3] == b"\xff\xd8\xff": ext = "jpg"
    elif data[:8] == b"\x89PNG\r\n\x1a\n": ext = "png"
    elif data[4:8] == b"ftyp" and data[8:12] in (b"heic", b"heix", b"mif1", b"msf1", b"heim", b"heis", b"hevc"): ext = "heic"
    else: return {"error": "jpg / png / heic だけ受けます"}, 415
    ms = int(time.time() * 1000)
    if lid:
        d = os.path.join(DATA, "..", "写真", lid); os.makedirs(d, exist_ok=True)
        path = os.path.join(d, f"{ms}_{name}.{ext}"); k = 0
        while os.path.exists(path): k += 1; path = os.path.join(d, f"{ms}_{name}_{k}.{ext}")
    else:
        d = SHASHIN_UKE; os.makedirs(d, exist_ok=True); path = os.path.join(d, f"{name}.{ext}")
        if os.path.exists(path): shutil.move(path, path + ".bak-" + time.strftime("%Y%m%d_%H%M%S"))
    with open(path, "xb") as out: out.write(data)
    return {"ok": True, "path": os.path.normpath(path), "bytes": len(data)}

@app.post("/lesson_audio")
def lesson_audio():
    """授業の音声(先生の声) → AmiVoice → 時刻つき文字 → 台本 → 場面 → 教え帳。
    multipart: audio(必須), lesson_id(必須・新しい名前), 年, 先生, profileWords。既にある lesson_id は上書きしない(409)。"""
    import tempfile, jugyo_koe
    f = request.files.get("audio"); lid = request.form.get("lesson_id", "").strip()
    if not lid or not (f or request.form.get("再開")): return {"error": "audio と lesson_id が要ります（保存済みの声を文字にし直すときは 再開=1 と lesson_id だけ）"}, 400
    if not re.fullmatch(r"[A-Za-z0-9_\-]{1,40}", lid): return {"error": "lesson_id は英数字と-_だけ(40字まで)"}, 400
    if os.path.exists(os.path.join(DATA, lid)): return {"error": "その lesson_id は既にあります(上書きしません)"}, 409
    machi = os.path.join(ROOT, "データ", "授業の声_待ち"); os.makedirs(machi, exist_ok=True)
    if f:       # 届いた声は、文字にする前に必ず消えない場所へ（上限超え・AmiVoice失敗でも残る）
        ext = os.path.splitext(f.filename or "")[1].lower()[:6] or ".bin"
        saved = os.path.join(machi, f"{lid}_{time.strftime('%Y%m%d_%H%M%S')}{ext}"); f.save(saved)
    else:
        cand = sorted(x for x in os.listdir(machi) if x.startswith(lid + "_"))
        if not cand: return {"error": "その lesson_id で保存された声がありません"}, 404
        saved = os.path.join(machi, cand[-1])
    key = koe._appkey()
    if not key: return {"error": "AmiVoiceの鍵がまだ入っていません", "mock": True, "保存した": saved}, 503
    tmp = saved
    diar = request.form.get("話者分離", request.form.get("speakers", "")).lower() in ("1", "true", "yes")
    try:
        if diar: utts, sent = jugyo_koe.transcribe_diarized(tmp, key, request.form.get("profileWords", ""), teacher=request.form.get("先生", ""))
        else: utts, sent = jugyo_koe.transcribe(tmp, key, request.form.get("profileWords", ""), float(os.environ.get("ARE_AMIVOICE_MAX", "1e12")), teacher=request.form.get("先生", ""))
    except RuntimeError as e: return {"error": str(e), "detail": _koe_detail(e, key), "保存した": saved, "文字にするのは": "秒数の上限を足してから。同じ口に 再開=1 と lesson_id を送ると、保存した声を文字にし直します"}, 502
    except Exception as e: return {"error": "文字起こしに失敗: " + type(e).__name__, "detail": _koe_detail(e, key), "保存した": saved, "文字にするのは": "直ってから。同じ口に 再開=1 と lesson_id を送ると文字にし直します"}, 502
    if not utts: return {"error": "声が文字になりませんでした", "保存した": saved}, 422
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
GAMEN_SENDERS = {x.strip() for x in os.environ.get("ARE_GAMEN_SENDERS", "100.120.49.63").split(",") if x.strip()}   # 送れるのは佐々木さんのMacだけ

@app.post("/gamen_zip")
def gamen_zip():
    """画面一式(zip)を受け取り /gamen/ で配る。送れるのは佐々木さんのMacだけ。中身は html/js/css/画像/json/音声だけ。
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

# ---- 授業中の教室：先生と生徒のiPadの間で線(出来事)を受け渡す（佐々木Macの gamen_server.py と同じ形を奥の根元へ）----
import threading
KYO_LOCK = threading.Condition(); KYO = {"seq": 0, "items": []}      # seq は減らない。出来事は {seq, type, ...}
KYO_MAX_ITEMS = 50000; KYO_MAX_ITEM_BYTES = 256 * 1024
KYOUZAI = os.environ.get("ARE_KYOUZAI") or os.path.join(ROOT, "データ", "教材")   # /gamen_zip で画面を入れ替えても消えない場所
KZ_OK = {".jpg": lambda d: d[:3] == b"\xff\xd8\xff", ".jpeg": lambda d: d[:3] == b"\xff\xd8\xff", ".png": lambda d: d[:4] == b"\x89PNG",
         ".pdf": lambda d: d[:4] == b"%PDF", ".webp": lambda d: d[:4] == b"RIFF" and d[8:12] == b"WEBP", ".heic": lambda d: d[4:8] == b"ftyp"}   # 拡張子と中身の頭の印が合う物だけ

ITA_MACHI = os.path.join(ROOT, "データ", "授業の線_待ち"); ITA_ACTIVE = os.path.join(ITA_MACHI, "_いまの授業.json")

def _ita_active():
    if "active" not in KYO:
        try: KYO["active"] = json.load(open(ITA_ACTIVE, encoding="utf-8"))
        except Exception: KYO["active"] = None
    return KYO["active"]

def ita_path(lid):
    """授業が登録済みなら その授業のフォルダの ita.jsonl、まだなら 授業の線_待ち/（登録するとき register が授業のフォルダへ写す）。"""
    d = os.path.join(DATA, lid)
    if os.path.isdir(d): return os.path.join(d, "ita.jsonl")
    os.makedirs(ITA_MACHI, exist_ok=True); return os.path.join(ITA_MACHI, lid + ".ita.jsonl")

def ita_log(e):
    """授業開始(kaishi)〜授業終わり(owari)の出来事を、声と同じ0秒からの秒 t を付けて1件1行で追記（消した出来事も残す）。lock 内で呼ぶ。"""
    now = time.time(); a = _ita_active()
    if e.get("type") == "kaishi" and re.fullmatch(r"[A-Za-z0-9_\-]{1,40}", str(e.get("lesson_id") or "")):
        a = KYO["active"] = {"lesson_id": e["lesson_id"], "t0": now}; os.makedirs(ITA_MACHI, exist_ok=True)
        json.dump(a, open(ITA_ACTIVE, "w", encoding="utf-8"))
    if not a: return
    line = dict(e, t=round(now - a["t0"], 2)) if "t" not in e or e.get("type") != "stroke" else dict(e, 受けた秒=round(now - a["t0"], 2))
    try:
        with open(ita_path(a["lesson_id"]), "a", encoding="utf-8") as f: f.write(json.dumps(line, ensure_ascii=False) + "\n")
    except Exception as ex: print("ita_log失敗", type(ex).__name__, file=sys.stderr)
    if e.get("type") == "owari":
        KYO["active"] = None
        try: os.remove(ITA_ACTIVE)
        except OSError: pass

@app.post("/kyoushitsu/ita")
def kyo_post():
    e = request.get_json(force=True, silent=True)
    if not isinstance(e, dict) or "type" not in e: return {"error": "type が要ります"}, 400
    if len(json.dumps(e, ensure_ascii=False)) > KYO_MAX_ITEM_BYTES: return {"error": "1件が大きすぎます(256KBまで)"}, 413
    with KYO_LOCK:
        if len(KYO["items"]) >= KYO_MAX_ITEMS: return {"error": "出来事が多すぎます(resetしてください)"}, 429
        # 奥でも止める（12/11 佐々木チーム）：①erase は、その線を書いた人（stroke の by）と同じ by のときだけ ②clear（全消し）は先生(by=先生)だけ
        if e.get("type") == "erase":
            author = KYO.setdefault("by", {}).get(e.get("target"))
            if author is not None and e.get("by") != author: return {"error": "その線は書いた人しか消せません"}, 403
        if e.get("type") == "clear" and e.get("by") != "先生": return {"error": "全消しは先生だけです"}, 403
        if e.get("type") == "stroke" and e.get("id") is not None: KYO.setdefault("by", {})[e["id"]] = e.get("by")
        KYO["seq"] += 1; e["seq"] = KYO["seq"]; KYO["items"].append(e); ita_log(e); KYO_LOCK.notify_all()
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
        KYO["seq"] += 1; KYO["items"] = [{"seq": KYO["seq"], "type": "reset"}]; KYO["by"] = {}; KYO_LOCK.notify_all()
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
        subprocess.run(["say", "-v", "Kyoko", "-o", aiff, yomikae(text)], check=True, timeout=30)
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
import mailer, kikichigai, kosei, monban
app.register_blueprint(kikichigai.bp); app.register_blueprint(kosei.bp); app.register_blueprint(monban.bp)
try:
    import bunrui; bunrui.DATA = DATA
except Exception: pass
mailer.init(DATA, cards.register_report.get_report, cards.register_report.get_teaching); app.register_blueprint(mailer.bp)
seichou.init(DATA, load_all); app.register_blueprint(seichou.bp)

_YOMI = {"mt": None, "rows": []}
def yomikae(text):
    """声で読む前の読み替え：データ/読み替え表.tsv（語<タブ>読み）。答えの声と場面の声の両方にかける。表を変えたら次の読み上げから効く（作り置きの声は文字が変われば作り直す）。"""
    path = os.path.join(DATA, "..", "読み替え表.tsv")
    try: mt = os.path.getmtime(path)
    except OSError: return text
    if _YOMI["mt"] != mt:
        rows = []
        for l in open(path, encoding="utf-8"):
            if l.startswith("#") or "\t" not in l: continue
            a, b = l.rstrip("\n").split("\t", 1)
            if a.strip(): rows.append((a.strip(), b.strip()))
        _YOMI["rows"] = sorted(rows, key=lambda r: -len(r[0])); _YOMI["mt"] = mt
    for a, b in _YOMI["rows"]: text = text.replace(a, b)
    return yomi_kimari(text)

# 表の1行では効かない形の「決まり」（say の前）。iPad実機で聞いた読み間違い：x²を読まない／x が「ウップス」／座標(2,1)が「ニジュウイチ」／{ } を飛ばす
_HIRA = {"0": "れい", "1": "いち", "2": "に", "3": "さん", "4": "よん", "5": "ご", "6": "ろく", "7": "なな", "8": "はち", "9": "きゅう"}
_LET = {"a": "エー", "b": "ビー", "c": "シー", "d": "ディー", "e": "イー", "f": "エフ", "g": "ジー", "h": "エイチ", "i": "アイ", "j": "ジェー", "k": "ケー",
        "l": "エル", "m": "エム", "n": "エヌ", "o": "オー", "p": "ピー", "q": "キュー", "r": "アール", "s": "エス", "t": "ティー", "u": "ユー",
        "v": "ブイ", "w": "ダブリュー", "x": "えっくす", "y": "ワイ", "z": "ゼット"}
_NUM = r"[-−－]?\d+(?:\.\d+)?"
def _coord_num(t, first=False):
    neg = t[0] in "-−－"; d = t.lstrip("-−－")
    r = _HIRA[d] if d in _HIRA else d
    if d == "2" and not neg: r = "にー"            # 「に、」が助詞に聞こえないよう伸ばす
    return ("マイナス" if neg else "") + r
def yomi_kimari(text):
    text = re.sub(r"[（(]\s*(" + _NUM + r")\s*[,，、]\s*(" + _NUM + r")\s*[）)]", lambda m: "、" + _coord_num(m.group(1)) + "、" + _coord_num(m.group(2)) + "、", text)  # 座標 (2, 1) → にー、いち
    text = re.sub(r"([A-Za-z0-9）)])\s*(?:²|\^2)", r"\1の二乗", text)           # x² → xの二乗
    text = re.sub(r"([A-Za-z0-9）)])\s*(?:³|\^3)", r"\1の三乗", text)
    text = re.sub(r"(?<![A-Za-z])[A-Za-z]{1,3}(?![A-Za-z])", lambda m: "".join(_LET[c.lower()] for c in m.group(0)), text)   # 式の文字 x・ax → エックス・エーエックス
    text = re.sub(r"\s*(?:→|⇒|⟹|⟶|->|=>)\s*", "、すると、", text)                              # 矢印 → ⇒
    text = text.replace("＝", "イコール").replace("=", "イコール")                                   # ＝を飛ばさない
    text = text.replace("{", "なみかっこ、").replace("｛", "なみかっこ、").replace("}", "、なみかっこ閉じ").replace("｝", "、なみかっこ閉じ")
    return text

def scene_audio(sc):
    """その場面の先生の声。本物の録音(授業の音声ファイル audio.*)があればその区間、無ければ先生の行を say(Kyoko) で読んだ機械の声。作った物は 声/ に残して使い回す。"""
    import hashlib
    lines = [l["text"] for l in sc["lines"] if l.get("who", "先生") == "先生"]
    if not lines: return None
    adir = os.path.join(DATA, sc["lesson_id"])
    for ext in (".m4a", ".wav", ".mp3"):
        src = os.path.join(adir, "audio" + ext)
        if os.path.exists(src):
            name = f'rec_{hashlib.sha1((sc["scene_id"] + str(os.path.getmtime(src))).encode()).hexdigest()[:12]}.m4a'; dst = os.path.join(VOICE, name)
            if not os.path.exists(dst):
                try: subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-ss", str(sc["t_start"]), "-to", str(sc["t_end"]), "-i", src, "-c:a", "aac", dst], check=True, timeout=60)
                except Exception: break
            return "/voice/" + name
    text = yomikae("。".join(lines)); name = "sc_" + hashlib.sha1(text.encode("utf-8")).hexdigest()[:14] + ".m4a"; dst = os.path.join(VOICE, name)
    if not os.path.exists(dst):
        aiff = dst + ".aiff"
        try:
            subprocess.run(["say", "-v", "Kyoko", "-o", aiff, text], check=True, timeout=120)
            subprocess.run(["afconvert", "-f", "m4af", "-d", "aac", aiff, dst + ".tmp.m4a"], check=True, timeout=120)
            os.replace(dst + ".tmp.m4a", dst); os.remove(aiff)
        except Exception: return None
    return "/voice/" + name

def _pregen():
    for _, d, dirp in load_all():
        try:
            for sc in json.load(open(os.path.join(dirp, "scenes.json"), encoding="utf-8")): scene_audio(sc)
        except Exception: pass

def scene_out(sc):
    """場面1件を /ask の scenes の1件と同じ形で（板書・先生の声つき）。/ask と GET /scene/<id> の共通の出口。"""
    return {"scene_id": sc["scene_id"], "lesson_id": sc["lesson_id"], "t_start": sc["t_start"],
            "t_end": sc["t_end"], "board_png": None, "audio_url": (au := scene_audio(sc)), "audio_kind": ("recording" if au and au.startswith("/voice/rec_") else ("ai" if au else None)),
            "見出し": sc.get("見出し"),
            "koe_moji": [{"t": l["t"], "text": l["text"], "hyoji": l.get("表示")} for l in sc["lines"] if l.get("who", "先生") == "先生"],   # 先生の声の文字（佐々木チームの頼み）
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

def _jsonl_add(name, rec):
    p = os.path.join(os.path.dirname(DATA), name); os.makedirs(os.path.dirname(p), exist_ok=True)
    rec = {"日時": time.strftime("%Y-%m-%dT%H:%M:%S"), **rec}
    with open(p, "a", encoding="utf-8") as f: f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    return p

@app.post("/shiki_kakunin")
def shiki_kakunin():
    """聞き取った文の話し言葉を、式に直して見せる（規則だけ・AIなし・速さ優先）。生徒が『この式でOK』を押したら /ask へ text=hyoji で送る。"""
    import shiki_hyouki
    d = request.get_json(force=True, silent=True) or {}; t = d.get("text")
    if not isinstance(t, str) or not t.strip(): return {"error": "text（聞き取った文）がありません"}, 400
    if len(t) > 2000: return {"error": "text が長すぎます"}, 400
    import shiki_jissei
    j = shiki_jissei.naoshi(t)                     # AmiVoiceの実際の返り（X・事情・のにじょう・イコール先頭）を先に。直せない物は元のまま
    h = j["hyoji"] if j else shiki_hyouki.hyouji(t, [], ai=False)["表示"]
    out = {"text": t, "hyoji": h, "kawatta": h != t}
    if j and j.get("範囲"): out["範囲"] = j["範囲"]       # 「Xは0以下3以上」などは式にせず『読めない』と知らせる
    return out

@app.post("/chigau_kamo")
def chigau_kamo_post():
    """生徒の『ちがうかも』一押しを記録するだけ（AIは何も直さない）。先生の画面は GET /chigau_kamo。"""
    d = request.get_json(force=True, silent=True)
    if not isinstance(d, dict): return {"error": "JSONの辞書で送ってください"}, 400
    need = [k for k in ("seito", "question") if not d.get(k)]
    if need: return {"error": "足りない項目: " + "・".join(need)}, 400
    rec = {"id": "CK-" + time.strftime("%Y%m%d%H%M%S") + "-" + uuid.uuid4().hex[:4]}
    for k in ("seito", "question", "answer_sentences", "scene_ids", "lesson_id", "memo"):
        if k in d: rec[k] = d[k]
    if len(json.dumps(rec, ensure_ascii=False)) > 20000: return {"error": "大きすぎます"}, 400
    _jsonl_add("ちがうかも.jsonl", rec); return {"ok": True, "id": rec["id"]}

def _ck_rows(name):
    p = os.path.join(os.path.dirname(DATA), name)
    return [json.loads(l) for l in open(p, encoding="utf-8") if l.strip()] if os.path.exists(p) else []

@app.post("/chigau_kamo/torikeshi")
def chigau_kamo_torikeshi():
    """生徒が自分の『ちがうかも』を取り消す。元の行は消さず書き換えず、別ファイルに足すだけ。2回目も ok（最初の時刻を返す）。"""
    d = request.get_json(force=True, silent=True)
    if not isinstance(d, dict) or not d.get("id") or not d.get("seito"): return {"error": "id と seito が要ります"}, 400
    orig = next((r for r in _ck_rows("ちがうかも.jsonl") if r.get("id") == d["id"]), None)
    if not orig: return {"error": "その id の『ちがうかも』はありません"}, 404
    if orig.get("seito") != d["seito"]: return {"error": "自分の『ちがうかも』だけ取り消せます"}, 403
    done = next((r for r in _ck_rows("ちがうかも_取り消し.jsonl") if r.get("id") == d["id"]), None)
    if done: return {"ok": True, "id": d["id"], "torikeshi_jikoku": done["jikoku"]}
    j = time.strftime("%Y-%m-%dT%H:%M:%S"); _jsonl_add("ちがうかも_取り消し.jsonl", {"id": d["id"], "seito": d["seito"], "jikoku": j})
    return {"ok": True, "id": d["id"], "torikeshi_jikoku": j}

@app.get("/chigau_kamo")
def chigau_kamo_list():
    rows = _ck_rows("ちがうかも.jsonl"); tk = {r["id"]: r["jikoku"] for r in _ck_rows("ちがうかも_取り消し.jsonl")}
    for r in rows:
        if r.get("id") in tk: r["torikeshi"] = True; r["torikeshi_jikoku"] = tk[r["id"]]
    rows.reverse(); return {"件数": len(rows), "一覧": rows[:int(request.args.get("limit", 200))]}

@app.post("/ask")
def ask_():
    q = request.get_json(force=True); hint = q.get("lesson_hint")
    q["text"] = q.get("text") or q.get("question") or q.get("質問")          # "question" でも "質問" でも受ける
    if not q["text"]: return {"error": "text（質問の文）がありません"}, 400
    lessons = load_all()
    if not lessons: return {"error": "授業がまだ登録されていません"}, 409
    # 成長する仕組み：その先生の全部の授業から引く（年は印）／お手本＞印なし／使わないは引かない／説明の段／教材のページ・問題番号
    teacher = q.get("teacher") or q.get("先生") or next(((d.get("teacher_id") or d.get("先生")) for _, d, _ in lessons if d["lesson_id"] == hint), None)
    try: dan0 = int(q.get("段") or 2)
    except (TypeError, ValueError): return {"error": "段は整数"}, 400
    wak = bool(q.get("わからない")); dan = dan0 + 1 if wak else dan0
    if q.get("kikitori"):            # 生徒が「この式でOK」を押した：元の聞き取りは記録に残すだけ（答えには使わない・text は直した式）
        try: _jsonl_add("聞き取り.jsonl", {"kikitori": q["kikitori"], "text": q["text"], "seito": q.get("student_id") or q.get("生徒")})
        except Exception: pass
    ref = seichou.lookup(q["text"]); pinned = {e["scene_id"] for e in ref["items"]} if ref else set()
    scenes, nb, chosen, groups = seichou.build_pool(hint, teacher, dan, pinned)
    if not scenes: return {"error": "引ける授業の場面がありません（全部『使わない』か授業なし）"}, 409
    if ref:                                      # 索引で当たっても「使わない」で外れた場面は、当たりから外す
        inpool = {x["scene_id"] for x in scenes}; ref["items"] = [e for e in ref["items"] if e["scene_id"] in inpool]
        if not ref["items"]: ref["当たり"] = "なし（索引の場面は使わない印）"
        if len({e["lesson_id"] for e in ref["items"]}) > 1:      # 同じ問題が複数の回に当たる：お手本の場面を先に・同じなら新しい回（台本係チームの決め）
            dates = {d["lesson_id"]: str(d.get("日付") or "") for _, d, _ in lessons}; byid = {x["scene_id"]: x for x in scenes}
            best = min(ref["items"], key=lambda e: (0 if byid[e["scene_id"]].get("印") == "お手本" else 1, tuple(-ord(c) for c in dates.get(e["lesson_id"], ""))))
            lose = {e["scene_id"] for e in ref["items"] if e["lesson_id"] != best["lesson_id"]}
            ref["items"] = [e for e in ref["items"] if e["lesson_id"] == best["lesson_id"]]; ref["選んだ回"] = best["lesson_id"]
            scenes = [x for x in scenes if x["scene_id"] not in lose]; nb = [i for i in nb if any(x not in lose for x in i.get("scene_ids", []))]
    qtext = q["text"]
    if ref and ref["items"]:
        qtext += f'\n（教材の索引：p.{ref["page"]}' + (f'の問{ref["問題"]}' if ref["問題"] else "") + "は場面 " + "・".join(e["scene_id"] for e in ref["items"]) + " で扱っている）"
    hiku_hits = []
    if os.environ.get("ARE_HIKU_OFF") != "1":        # 質問の言い方で引く種類を変える・式で一歩カードを引く・図で引く（bunrui.hiku / ita_yomu.hiku_zu）：今の検索と並べて、当たった場面を候補の先頭に入れる
        try:
            import bunrui, ita_yomu
            lids_ = [l for l in bunrui.all_lessons() if any(x.get("lesson_id") == l for x in scenes)]
            hh = bunrui.hiku(q["text"], lessons=lids_, limit=3) if lids_ else []
            zz = ita_yomu.hiku_zu(q["text"], lessons=lids_, limit=2) if lids_ else []
            ids_ = [h["場面"] for h in hh if str(h.get("出どころ", "")).startswith("式で引いた")]     # 候補の先頭に入れるのは、当たりが確かな「式で引いた」物と図だけ（言葉で引いた物は 30問の調整外で 1位9/25・3位15/25＝外れると答えを誤らせるので、先頭には入れず記録だけ残す）
            for z in zz:       # 図は、その時刻を含む場面へ
                for x in scenes:
                    if x.get("lesson_id") == z["授業"] and x["t_start"] <= z["時刻"]["始め"] <= x["t_end"] and x["scene_id"] not in ids_: ids_.append(x["scene_id"])
            first = [x for x in scenes if x["scene_id"] in ids_]
            if first:
                scenes = sorted(scenes, key=lambda x: (ids_.index(x["scene_id"]) if x["scene_id"] in ids_ else 99))
                qtext += "\n（先生の言葉で引いた候補の場面（外れることもある。根拠は場面の内容で確かめる）：" + "・".join(ids_) + "）"
            hiku_hits = [{"場面": h["場面"], "出どころ": h["出どころ"], "点": h["点"]} for h in hh] + [{"図": z["図"]} for z in zz]
        except Exception as e: hiku_hits = [{"error": type(e).__name__ + ": " + str(e)[:100]}]
    cs_, cn_ = cards.answered_materials(); scenes += cs_; nb += cn_      # 先生が質問カードに答えた内容も根拠として引ける
    t0 = time.time(); sid_ = str(q.get("student_id") or "")
    try:
        dates_ = {d["lesson_id"]: str(d.get("日付") or "") for _, d, _ in lessons}; cut_ = dates_.get(hint, "")
        mishuu = {x["scene_id"] for x in scenes if cut_ and dates_.get(x.get("lesson_id"), "") > cut_}       # この生徒の授業の日付より後の授業＝まだ習っていない
        res, recs = run(qtext, scenes, nb, mishuu)
        if res.get("割れた文"):             # 門番AI・計算とGPTで割れた文は、先生へのカードにする（答える側は止めない＝裏で作る）
            def _card(txt=res["割れた文"][0]["text"]):
                try: cards.make_card(q["text"], scenes, nb, sid_, hint or lessons[0][1]["lesson_id"], None, "門番の判定が割れた文：" + txt[:120])
                except Exception: pass
            threading.Thread(target=_card, daemon=True).start()
    except Exception as e:                       # AIの失敗で受け口を落とさない（測定は次の質問へ進める）
        return {"error": "AI呼び出しに失敗: " + str(e)[:200], "sentences": [], "scenes": [], "voice_url": None, "card": None}, 502
    by = {s["scene_id"]: s for s in scenes}
    used = []
    for s in res["sentences"]:
        for sid in s.get("scene_ids", []):
            if sid in by and sid not in used: used.append(sid)
    out_scenes = [dict(scene_out(by[sid]), 授業=by[sid].get("lesson_label"), 印=by[sid].get("印") or None, 段=by[sid].get("段"),
                       再生={"種類": "声＋板書", "lesson_id": by[sid]["lesson_id"], "t_start": by[sid]["t_start"], "t_end": by[sid]["t_end"]}) for sid in used]
    used_sc = [by[x] for x in used]
    for s in res["sentences"]:
        s0 = by.get((s.get("scene_ids") or [None])[0]) or (by.get(res["sentences"][s["from"]].get("scene_ids", [None])[0]) if isinstance(s.get("from"), int) and s["from"] < len(res["sentences"]) else None)
        s["授業"] = s0.get("lesson_label") if s0 else None
        if s.get("kind") == "当てはめ" and not s.get("scene_ids") and isinstance(s.get("from"), int) and s["from"] < len(res["sentences"]):
            s["scene_ids"] = list(res["sentences"][s["from"]].get("scene_ids") or [])      # 当てはめの文も、元のやり方の文の根拠の場面を持つ
        mt = re.match(r"(.+?)の授業", s["授業"] or "")
        if mt:                                   # 文頭の「○○の授業で先生は、」を、根拠にした授業の時期に機械で合わせる（AIが時期を取り違えても直る）
            s["text"] = re.sub(r"^(?:今年|去年|一昨年|[0-9０-９]+年前)の授業で先生は、", f"{mt.group(1)}の授業で先生は、", s["text"], count=1) if mt.group(1) != "今年" or "授業で先生は、" in s["text"][:12] else s["text"]
    import shiki_hyouki, monban
    for s in res["sentences"]:                 # 答えの文を「表示」（式）でも出す＝hyoji（話したままは text）。▶は場面の頭でなく、その文に一番近い先生の一言の時刻から
        try:
            sc_ = [by[x] for x in (s.get("scene_ids") or []) if x in by]
            cands = [b for sc in sc_ for b in monban.board_lines(sc)]
            s["hyoji"] = shiki_hyouki.hyouji(s["text"], cands)["表示"]
            if sc_:
                lid_ = sc_[0]["lesson_id"]
                if s.get("t") is not None: t_ = s["t"]
                else:
                    bl = monban.best_lines(sc_[0], s["text"], 1); t_ = bl[0]["t"] if bl else sc_[0]["t_start"]
                nxt = [l["t"] for l in sc_[0]["lines"] if l["t"] > t_ and l.get("who", "先生") == "先生"]
                s["再生"] = {"種類": "声＋板書", "lesson_id": lid_, "t_start": t_, "t_end": (nxt[0] if nxt else sc_[0]["t_end"])}
        except Exception: pass
    deeper = seichou.deeper_exists(used_sc, groups, chosen)
    no_lower = wak and not any((x.get("段") or 0) > dan0 for x in used_sc)
    if no_lower:                          # 一番下の段でもわからない＝同じ説明をもう一度返さず、先生へのカードにする
        res["sentences"] = []; res["card"] = None; out_scenes = []; used = []; used_sc = []
    card = res["card"]; hl = hint or (lessons[0][1]["lesson_id"])
    stuck = cards.stuck_place(DATA, hl, sid_, cards.lesson_t(q, DATA, hl))
    if not res["sentences"]:                 # 授業に無い／門番で全部落ちた → 先生への質問カード（雑談は作らない）
        try: card = cards.make_card(q["text"], scenes, nb, sid_, hl, stuck, "授業に無い" if res["card"] else ("一段下の説明が無い（わからない）" if no_lower else "門番で落ちた"))
        except Exception as e: card = {"種類": "授業に無い", "送った先": "先生", "質問": q["text"], "作れなかった理由": type(e).__name__}
    cards.log_ask(sid_, hl, q["text"], "答えた" if res["sentences"] else ("雑談" if (card or {}).get("種類") == "雑談" else "カード"), (card or {}).get("id"), stuck,
                  extra={"scenes": used, "段": dan, "わからない": wak, "一段下はない": bool(no_lower), "教材": ({"page": ref["page"], "問題": ref["問題"], "当たり": ref["当たり"]} if ref else None), "先生": teacher})
    voice_url = say("。".join(s["text"] for s in res["sentences"])) if res["sentences"] else None
    return {"sentences": [{k: v for k, v in s.items() if k != "gate"} for s in res["sentences"]],
            "scenes": out_scenes, "voice_url": voice_url, "card": card,
            "dropped": len(res["dropped"]), "stats": res["stats"], "引いた候補": hiku_hits, "sec": round(time.time() - t0, 1),
            "段": dan, "一段下がある": bool(deeper), "一段下はない": bool(no_lower),
            "いつの授業": list(dict.fromkeys(x.get("lesson_label") for x in used_sc if x.get("lesson_label"))),
            "教材": ({"page": ref["page"], "問題": ref["問題"], "当たり": ref["当たり"], "場面": [e["scene_id"] for e in ref["items"]]} if ref else None)}

@app.post("/monban/shiraberu")
def monban_shiraberu():
    """門番だけを試す口（試験帳・測定用）：{質問, sentences:[{text,kind,scene_ids,from}], lesson_hint, 先生, 段, mode:"old"|"new", codex:true|false}。答えるAIは呼ばない。"""
    import pipeline, monban
    q = request.get_json(force=True, silent=True) or {}; sents = q.get("sentences")
    if not isinstance(sents, list) or not sents or not all(isinstance(x, dict) and isinstance(x.get("text"), str) for x in sents): return {"error": "sentences（text と kind と scene_ids を持つ文の並び）が要ります"}, 400
    lessons = load_all(); hint = q.get("lesson_hint")
    teacher = q.get("先生") or q.get("teacher") or next(((d.get("teacher_id") or d.get("先生")) for _, d, _ in lessons if d["lesson_id"] == hint), None)
    scenes, nb, _c, _g = seichou.build_pool(hint, teacher, int(q.get("段") or 2), set())
    dates_ = {d["lesson_id"]: str(d.get("日付") or "") for _, d, _ in lessons}; cut_ = dates_.get(hint, "")
    mishuu = {x["scene_id"] for x in scenes if cut_ and dates_.get(x.get("lesson_id"), "") > cut_}
    old = q.get("mode") == "old"; t0 = time.time()
    ans = {"sentences": [dict(x, kind=x.get("kind") or "やり方") for x in sents]}
    try: r = pipeline.judged(ans, scenes, nb, q.get("質問") or "", mishuu, old, q.get("codex") is not False)["_result"]
    except Exception as e: return {"error": "門番が失敗: " + str(e)[:200]}, 502
    return {"通した": [x["text"] for x in r["sentences"]], "落とした": [{"text": d["text"], "by": d["dropped_by"], "reason": d.get("reason")} for d in r["dropped"]],
            "差し替え": [x["text"] for x in r["sentences"] if x.get("差し替え")], "stats": r["stats"], "sec": round(time.time() - t0, 1)}

@app.get("/naoshi")
def naoshi_list_all():
    """先生の画面に並べる「AIが直した所」（印つき・元と理由つき）。?lesson_id= で1つの授業だけ。"""
    import ita_yomu, bunrui; bunrui.DATA = DATA
    out = []
    for lid in ([request.args["lesson_id"]] if request.args.get("lesson_id") else sorted(os.listdir(DATA))):
        if not re.fullmatch(r"[A-Za-z0-9_\-]{1,40}", lid) or not os.path.exists(os.path.join(DATA, lid, "naoshi_ai.json")): continue
        try: out += ita_yomu.naoshi_list(lid)
        except Exception: pass
    return {"件数": len(out), "一覧": out}

@app.post("/naoshi/<path:nid>/modosu")
def naoshi_modosu(nid):
    """1タップで元に戻す（元の声・元の板書へ）。戻した判断は先生のクセ帳に入る。"""
    import ita_yomu, bunrui; bunrui.DATA = DATA
    lid = nid.split("/")[0]
    if not re.fullmatch(r"[A-Za-z0-9_\-]{1,40}", lid): return {"error": "idの形が違います"}, 400
    d = request.get_json(force=True, silent=True) or {}
    try: r = ita_yomu.modosu(lid, nid, d.get("by") or "先生")
    except Exception as e: return {"error": "戻せませんでした: " + type(e).__name__ + " " + str(e)[:120]}, 500
    return ({"ok": True, "戻した": r}, 200) if r else ({"error": "その直しは無いか、もう戻してあります"}, 404)

# ── 先生の確かめ（人の門番）：あとから回す道の結果のうち、機械が「怪しい」とした所だけ先生が1タップで決める ─────────────────
def _kk_dir(lid): return os.path.join(DATA, lid)
def _kk_res(lid):
    p = os.path.join(_kk_dir(lid), "あとから", "結果.json")
    return json.load(open(p, encoding="utf-8")) if os.path.exists(p) else None

@app.get("/kakunin")
def kakunin_list():
    """確かめがある授業の一覧（旗の数・確かめ済みの数）。"""
    import atokara
    out = []
    for lid in sorted(os.listdir(DATA)):
        if not re.fullmatch(r"[A-Za-z0-9_\-]{1,40}", lid): continue
        r = _kk_res(lid)
        if not r: continue
        kk = atokara.kakunin_load(_kk_dir(lid)); fl = r["内部"]["旗"]["かけら"]; hito = [n for n in r["内部"]["聞き違い"] if n["状態"] == "人へ回す"]
        done = {k for k in fl if k in kk["確かめた"] or k in kk["かけら"]}
        out.append({"lesson_id": lid, "旗のかけら": len(fl), "確かめ済み": len(done), "人へ回す聞き違い": len(hito), "決めた聞き違い": sum(1 for n in hito if f"{n['かけら']}:{n['元']}" in kk["聞き違い"]), "読みの旗": r["内部"]["旗"]["読み"]})
    return {"授業": out}

@app.get("/kakunin/<lid>")
def kakunin_get(lid):
    """活字に作り直した板書と、板書ごとの声のまとまり。旗の立った所に理由。聞き違いの案は ▶ で聞ける秒つき。"""
    import atokara
    if not re.fullmatch(r"[A-Za-z0-9_\-]{1,40}", lid): return {"error": "lesson_id の形が違います"}, 400
    r = _kk_res(lid)
    if not r: return {"error": "この授業は、あとから回す道の結果がまだありません"}, 404
    kk = atokara.kakunin_load(_kk_dir(lid)); I = r["内部"]; fin = atokara.saishuu(r, kk); fr = {f["id"]: f for f in I["枠"]}
    nao = {}
    for n in I["聞き違い"]: nao.setdefault(n["かけら"], []).append({**n, "key": f"{n['かけら']}:{n['元']}", "先生の決め": kk["聞き違い"].get(f"{n['かけら']}:{n['元']}")})
    groups = []; order = ["なし"] + [f["id"] for f in sorted((f for f in I["枠"] if f.get("t") is not None), key=lambda f: f["t"])]
    for b in order:
        ks = [dict(x, 聞き違い=nao.get(x["id"], []), 要確認=bool(x["旗"]) and not x["先生が決めた"]) for x in fin if x["板書"] == b]
        if ks or b == "なし": groups.append({"板書": b, "式": (fr[b]["text"] if b in fr else "（前置き・板書に結べなかった声）"), "種類": (fr[b]["種類"] if b in fr else None), "t": (fr[b].get("t") if b in fr else None), "かけら": ks})
    n_fl = sum(1 for x in fin if x["旗"]); n_ok = sum(1 for x in fin if x["旗"] and x["先生が決めた"])
    return {"lesson_id": lid, "板書": [{k: f.get(k) for k in ("id", "種類", "text", "t", "t_end", "本数")} for f in I["枠"]], "まとまり": groups,
            "旗": {"旗のかけら": n_fl, "確かめ済み": n_ok, "読み": I["旗"]["読み"], "人へ回す聞き違い": sum(1 for v in nao.values() for n in v if n["状態"] == "人へ回す")},
            "メモ": "旗の立った所は、先生が確かめるまで『時刻だけの決まり』の結果で生徒に出ています（止めていません）"}

@app.post("/kakunin/<lid>")
def kakunin_post(lid):
    """先生の決め。{"これでよい":[かけらID…], "かけら":{かけらID:"K4"|"なし"}, "聞き違い":{"かけらID:元の語句":{"決め":"採用|元のまま|直す","text":"打ち直した語句"}}}
    保存して、場面・カードを作り直す。聞き違いの決め（採用・直す）はその先生のクセ帳へ。次に読み直しても先生の決めが勝つ。"""
    import atokara, tsunagi, kikichigai
    if not re.fullmatch(r"[A-Za-z0-9_\-]{1,40}", lid): return {"error": "lesson_id の形が違います"}, 400
    r = _kk_res(lid)
    if not r: return {"error": "この授業は、あとから回す道の結果がまだありません"}, 404
    q = request.get_json(force=True, silent=True) or {}; kk = atokara.kakunin_load(_kk_dir(lid)); I = r["内部"]
    ids = {k["id"] for k in I["かけら"]}; frames = {f["id"] for f in I["枠"] if f.get("t") is not None} | {"なし"}
    for k in q.get("これでよい", []):
        if k in ids and k not in kk["確かめた"]: kk["確かめた"].append(k)
    for k, b in (q.get("かけら") or {}).items():
        if k in ids and b in frames: kk["かけら"][k] = {"板書": b, "日時": time.strftime("%Y-%m-%dT%H:%M:%S")}
    try: teacher = (json.load(open(os.path.join(_kk_dir(lid), "lesson.json"), encoding="utf-8")).get("teacher_id") or "")
    except Exception: teacher = ""
    nmap = {f"{n['かけら']}:{n['元']}": n for n in I["聞き違い"]}
    for key, d in (q.get("聞き違い") or {}).items():
        n = nmap.get(key)
        if not n or d.get("決め") not in ("採用", "元のまま", "直す"): continue
        kk["聞き違い"][key] = {"決め": d["決め"], "text": d.get("text"), "日時": time.strftime("%Y-%m-%dT%H:%M:%S")}
        final = {"採用": n["案"], "直す": d.get("text") or n["元"]}.get(d["決め"])
        if final and teacher and final != n["元"]:
            try: kikichigai.learn(f"{lid}:{n['かけら']}", n["元"], final, teacher)
            except Exception: pass
    atokara.kakunin_save(_kk_dir(lid), kk)
    try: rb = tsunagi.kakunin_hanei(lid, DATA)
    except Exception as e: return {"error": "保存はしたが作り直しに失敗: " + type(e).__name__ + " " + str(e)[:150], "保存した": True}, 500
    return {"ok": True, "作り直した": rb}

@app.get("/kakunin/<lid>/koe")
def kakunin_koe(lid):
    """▶ 先生の授業の声の t0〜t1 秒（元の録音を切って返す）。"""
    import hashlib
    if not re.fullmatch(r"[A-Za-z0-9_\-]{1,40}", lid): return {"error": "lesson_id の形が違います"}, 400
    try: t0 = max(0.0, float(request.args.get("t0", 0))); t1 = float(request.args.get("t1", t0 + 5))
    except ValueError: return {"error": "t0・t1 は秒の数字"}, 400
    machi = os.path.join(ROOT, "データ", "授業の声_待ち"); cand = sorted(x for x in os.listdir(machi) if x.startswith(lid + "_")) if os.path.isdir(machi) else []
    src = os.path.join(machi, cand[-1]) if cand else None
    for ext in (".m4a", ".wav", ".mp3"):
        if os.path.exists(os.path.join(DATA, lid, "audio" + ext)): src = os.path.join(DATA, lid, "audio" + ext)
    if not src: return {"error": "その授業の録音が見つかりません"}, 404
    name = "kk_" + hashlib.sha1(f"{lid}{t0:.2f}{t1:.2f}{os.path.getmtime(src)}".encode()).hexdigest()[:12] + ".m4a"; dst = os.path.join(VOICE, name)
    if not os.path.exists(dst):
        try: subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-ss", f"{max(0, t0 - 0.3):.2f}", "-to", f"{t1 + 0.3:.2f}", "-i", src, "-c:a", "aac", dst], check=True, timeout=60)
        except Exception as e: return {"error": "声を切れませんでした: " + type(e).__name__}, 500
    return send_from_directory(VOICE, name)

def tailscale_ip():
    try:
        for l in subprocess.run(["ifconfig"], capture_output=True, text=True).stdout.splitlines():
            l = l.strip()
            if l.startswith("inet 100."): return l.split()[1]
    except Exception: pass
    return None

if __name__ == "__main__":
    import threading
    threading.Thread(target=_pregen, daemon=True).start()   # 全場面の声を前もって作っておく（答えるときは作り置きを返すだけ）
    test_port = os.environ.get("ARE_PORT")   # 試験用の別サーバー（127.0.0.1だけ）
    if test_port:
        app.run(host="127.0.0.1", port=int(test_port), threaded=True); raise SystemExit
    ts = tailscale_ip()
    if ts:   # Tailscale側（許可リストの端末だけが通る）。LANや外のネットには出ない
        threading.Thread(target=lambda: app.run(host=ts, port=8790, threaded=True, use_reloader=False), daemon=True).start()
        print("Tailscale側で待ち受け:", ts, flush=True)
    app.run(host="127.0.0.1", port=8790, threaded=True)
