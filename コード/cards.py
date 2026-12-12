#!/usr/bin/env python3
"""先生への質問カード（AIが作る）と、先生の答え（次から根拠として引ける）／保護者レポート（AIが作る・門番つき）。
カード：授業に無い質問・門番で全部落ちた質問が来たら作る。答えそのものは作らない（手がかりだけ）。雑談は作らず 種類:"雑談" を返す。
レポート：生徒1人×授業1回。一文ずつ根拠(場面/質問/カード)を付け、機械と門番で確かめる。根拠の無い褒め言葉・推測は書かない。"""
import json, os, re, time, uuid, threading
from flask import Blueprint, request, jsonify
from ai import ask
from pipeline import _json, scenes_text, prefix, SYS_COMMON, GATE_MODEL

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
CARDS_DIR = os.environ.get("ARE_CARDS") or os.path.join(ROOT, "データ", "cards")
os.makedirs(CARDS_DIR, exist_ok=True)
CARDS = os.path.join(CARDS_DIR, "cards.json"); ASKS = os.path.join(CARDS_DIR, "asks.jsonl")
LOCK = threading.Lock()
bp = Blueprint("cards", __name__)

def _load():
    try: return json.load(open(CARDS, encoding="utf-8"))
    except Exception: return []
def _save(cs):
    tmp = CARDS + ".tmp"; json.dump(cs, open(tmp, "w", encoding="utf-8"), ensure_ascii=False, indent=1); os.replace(tmp, CARDS)

# ---------- 止まった所（AIを使わない・授業中のiPad記録から） ----------
def stuck_place(data_dir, lesson_id, student_id, t):
    """その時刻(録音0秒からの秒)に、その子が見ていたページ・問題・書いていた線。無ければ None。"""
    if not lesson_id or t is None: return None
    try:
        sc = json.load(open(os.path.join(data_dir, lesson_id, "scenes.json"), encoding="utf-8"))
        bd = json.load(open(os.path.join(data_dir, lesson_id, "board.json"), encoding="utf-8"))
    except Exception: return None
    ev = sorted(bd.get("events", []), key=lambda e: e["t"]); page = prob = None
    for e in ev:
        if e["t"] > t: break
        if e["type"] == "page": page = {"material_id": e["material_id"], "page": e["page"]}
        elif e["type"] == "problem": prob = e["problem_id"]
    mine = [e for e in ev if e["type"] == "stroke" and e.get("by") == student_id and t - 120 <= e["t"] <= t]
    scene = next((s for s in sc if s["t_start"] <= t < s["t_end"]), None)
    return {"lesson_id": lesson_id, "t": t, "scene_id": scene and scene["scene_id"], "見出し": scene and scene.get("見出し"),
            "ページ": page, "問題": prob, "直前2分のその子の書き込み": [{"t": e["t"], "text": e.get("text"), "layer": e.get("layer")} for e in mine][-6:]}

def lesson_t(q, data_dir, lesson_id):
    """/ask の lesson_t(秒) か asked_at(ISO)＋記録の started_at から、録音0秒からの秒を出す。分からなければ None。"""
    v = q.get("lesson_t")
    if isinstance(v, (int, float)) and not isinstance(v, bool) and v >= 0: return float(v)
    try:
        import datetime
        st = json.load(open(os.path.join(data_dir, lesson_id, "board.json"), encoding="utf-8")).get("started_at")
        a = datetime.datetime.fromisoformat(str(q.get("asked_at")).replace("Z", "+00:00")); b = datetime.datetime.fromisoformat(str(st).replace("Z", "+00:00"))
        d = (a - b).total_seconds(); return d if d >= 0 else None
    except Exception: return None

# ---------- 質問の記録（レポートの材料） ----------
def log_ask(student_id, lesson_id, text, outcome, card_id=None, stuck=None, extra=None):
    rec = {"id": "A" + uuid.uuid4().hex[:6], "at": time.strftime("%Y-%m-%dT%H:%M:%S"), "student_id": student_id, "lesson_id": lesson_id,
           "text": text, "outcome": outcome, "card_id": card_id, "stuck": stuck}
    if extra: rec.update(extra)
    with LOCK, open(ASKS, "a", encoding="utf-8") as f: f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    return rec["id"]
def load_asks():
    try: return [json.loads(l) for l in open(ASKS, encoding="utf-8") if l.strip()]
    except FileNotFoundError: return []

# ---------- カードを作る ----------
def make_card(question, scenes, notebook, student_id, lesson_id, stuck, why):
    """戻り: card dict（/ask の card 欄）。雑談はカードを保存せず 種類:"雑談"。"""
    user = (prefix(scenes, notebook) + f"\n\n生徒の質問: {question}\n\n"
        "この質問は、上の授業の材料では答えられない（または答えを配れなかった）。先生に渡す質問カードの下ごしらえをせよ。答えそのものは書かない。\n"
        "(1)種類：授業の内容ではない質問（天気・雑談・ゲーム等）は「雑談」。授業の内容についてだが材料に無いものは「授業に無い」。\n"
        "(2)近い場面：質問に関係する場面の scene_ids（無ければ空）。\n"
        "(3)手がかり：先生が答えるときに役立つ、材料にある事実（その生徒の授業で先生が言った近い話など）を最大3つ。各手がかりに根拠の scene_ids を必ず付ける。質問への答え・推測・褒め言葉は書かない。\n"
        "(4)要点：生徒が知りたいことを先生向けに一文で。\n出力: "
        '{"種類":"授業に無い","近い場面":["..."],"手がかり":[{"text":"...","scene_ids":["..."]}],"要点":"..."}')
    valid = {s["scene_id"] for s in scenes}; j = None
    for _ in range(2):
        out, rec = ask(SYS_COMMON, user, "質問カード", model=GATE_MODEL)
        j = _json(out)
        if j and j.get("種類") in ("雑談", "授業に無い"): break
        j = None
    if not j: raise RuntimeError("質問カードのJSONが読めない")
    if j["種類"] == "雑談":
        return {"種類": "雑談", "送った先": None, "質問": question}
    near = [x for x in (j.get("近い場面") or []) if x in valid]
    hints = [{"text": h["text"], "scene_ids": [x for x in h["scene_ids"] if x in valid]} for h in (j.get("手がかり") or [])
             if isinstance(h, dict) and isinstance(h.get("text"), str) and isinstance(h.get("scene_ids"), list)]
    hints = [h for h in hints if h["scene_ids"]][:3]          # 根拠の場面が実在しない手がかりは捨てる
    yoten = j.get("要点") if isinstance(j.get("要点"), str) else None
    items = [h["text"] for h in hints] + ([yoten] if yoten else [])
    if items:                                                  # 門番：手がかりは根拠の場面に実際に書かれた事だけ／要点は生徒が知りたい事の言い直しだけ（答え・推測を書かない）
        gu = (prefix(scenes, notebook) + "\n\nあなたは厳しい点検役になれ。質問カードの下書きを点検する。生徒の質問: " + question + "\n【文】\n" +
              json.dumps([{"i": i, "text": t, "根拠の場面": (hints[i]["scene_ids"] if i < len(hints) else "（要点：生徒が知りたい事の言い直し）")} for i, t in enumerate(items)], ensure_ascii=False) +
              "\n\n手がかりの文＝根拠の場面にその内容が実際に書かれているか。要点の文＝生徒が知りたい事の言い直しだけで、質問への答え・説明・推測を含んでいないか。だめな文の i だけ返せ。全部よければ空。理由は書くな。出力: {\"ng\":[1]}")
        for _ in range(2):
            out, _r = ask(SYS_COMMON, gu, "質問カード門番", model=GATE_MODEL); g = _json(out)
            if g and isinstance(g.get("ng"), list) and all(isinstance(x, int) and not isinstance(x, bool) and 0 <= x < len(items) for x in g["ng"]): break
        else: raise RuntimeError("質問カード門番のJSONが読めない")
        ng = set(g["ng"]); hints = [h for i, h in enumerate(hints) if i not in ng]
        if yoten and len(items) - 1 in ng: yoten = None
    c = {"id": "C" + uuid.uuid4().hex[:6], "種類": "授業に無い", "送った先": "先生", "質問": question, "student_id": student_id, "lesson_id": lesson_id,
         "作った時刻": time.strftime("%Y-%m-%dT%H:%M:%S"), "理由": why, "止まった所": stuck, "近い場面": near, "手がかり": hints,
         "要点": yoten or question, "状態": "未回答", "先生の答え": None}
    with LOCK:
        cs = _load(); cs.append(c); _save(cs)
    return c

def public(c): return c

@bp.get("/cards")
def cards_list():
    st = request.args.get("状態") or request.args.get("status"); cs = _load()
    st = {"open": "未回答", "answered": "回答済み"}.get(st, st)
    if st in ("未回答", "回答済み"): cs = [c for c in cs if c["状態"] == st]
    for k in ("student_id", "lesson_id"):
        if request.args.get(k): cs = [c for c in cs if c.get(k) == request.args[k]]
    cs.sort(key=lambda c: c["作った時刻"], reverse=True)
    return {"cards": cs, "count": len(cs), "未回答": sum(1 for c in _load() if c["状態"] == "未回答")}

@bp.get("/cards/<cid>")
def card_get(cid):
    c = next((c for c in _load() if c["id"] == cid), None)
    return (c, 200) if c else ({"error": "そのカードはありません"}, 404)

def _teacher_of(cid):
    """カード→授業→先生ID（クセ帳は先生ごと）。分からなければ None＝帳を使わない。"""
    import kikichigai
    c = next((c for c in _load() if c["id"] == cid), None)
    return kikichigai.teacher_of_lesson(c["lesson_id"]) if c else None

@bp.post("/cards/<cid>/answer")
def card_answer(cid):
    """先生の答え。文字(JSON {text,by} か form の text)でも、声(multipart の audio)でもよい。声はAmiVoiceで文字にして保存する
    （聞き違いがあれば、同じ口に text を送って直せる）。AmiVoiceに送る秒数は 測定回数.json に積算し、上限を超える声は送らない。"""
    import tempfile, jugyo_koe, koe
    f = request.files.get("audio"); fd = request.form if request.mimetype == "multipart/form-data" else {}
    d = request.get_json(force=True, silent=True) if request.mimetype == "application/json" else {}
    d = d if isinstance(d, dict) else {}
    text = (d.get("text") or d.get("答え") or fd.get("text") or "").strip(); by = d.get("by") or d.get("先生") or fd.get("by")
    voice = None
    if not any(c["id"] == cid for c in _load()): return {"error": "そのカードはありません"}, 404     # 無いカードの声はAmiVoiceに送らない
    if not text and f:
        key = koe._appkey()
        if not key: return {"error": "AmiVoiceの鍵がまだ入っていません"}, 503
        tmp = os.path.join(tempfile.mkdtemp(), "in.bin"); f.save(tmp)
        try: utts, sent = jugyo_koe.transcribe(tmp, key, "", min(float(os.environ.get("ARE_AMIVOICE_MAX", "1e12")), float(os.environ.get("ARE_CARD_VOICE_MAX_SEC", "1e12"))), teacher=_teacher_of(cid), src={"kind": "card", "id": cid})
        except RuntimeError as e: return {"error": str(e)}, 502
        except Exception as e: return {"error": "文字起こしに失敗: " + type(e).__name__}, 502
        text = "".join(u["text"] for u in utts).strip(); voice = {"送った秒数": round(sent, 1), "元の文字": text}
        vd = os.path.join(CARDS_DIR, "声"); os.makedirs(vd, exist_ok=True); keep = os.path.join(vd, f"{cid}_{int(time.time())}.bin")   # 元の声も残す（先生の持ち物）
        import shutil; shutil.copy(tmp, keep); voice["元の声"] = os.path.relpath(keep, ROOT)
        if not text: return {"error": "声が文字になりませんでした"}, 422
    if not text or len(text) > 2000: return {"error": "text か audio(先生の答え・文字は2000字まで)が要ります"}, 400
    with LOCK:
        cs = _load(); c = next((c for c in cs if c["id"] == cid), None)
        if not c: return {"error": "そのカードはありません"}, 404
        prev = c.get("先生の答え"); hist = list((prev or {}).get("前の文字") or [])
        if prev and prev.get("text") != text: hist.append(prev["text"])               # 直す前の文字を残す（上書きで消さない）
        if voice is None and prev: voice = prev.get("声から")                           # 文字で直して送るときも、AmiVoiceの元の文字(声から.元の文字)を引き継ぐ
        c["先生の答え"] = {"text": text, "先生": by, "at": time.strftime("%Y-%m-%dT%H:%M:%S"), "声から": voice}
        if hist: c["先生の答え"]["前の文字"] = hist
        c["状態"] = "回答済み"
        moto = (voice or {}).get("元の文字")                                              # 聞き違い帳：AmiVoiceの元の文字と直した文の差を溜める
        if moto and moto != text:
            try:
                import kikichigai; c["聞き違い"] = kikichigai.learn(cid, moto, text, _teacher_of(cid))
            except Exception as e: c["聞き違い"] = [{"error": type(e).__name__}]
        _save(cs)
    if hist:                                         # 先生がカードの答えを直した → 門番の試験問題へ（直す前＝落とすべき／直した後＝通すべき）
        try:
            import monban; c["門番の試験帳"] = monban.add_from_card(c, hist[-1], text)
        except Exception as e: c["門番の試験帳"] = [{"error": type(e).__name__}]
    return c

def answered_materials():
    """先生が答えた質問カード → /ask が根拠として引ける『場面』と教え帳の項目（場面と同じ形）。"""
    scenes, nb = [], []
    for c in _load():
        a = c.get("先生の答え")
        if not a: continue
        sid = "C-" + c["id"]
        scenes.append({"scene_id": sid, "lesson_id": "L-CARDS", "見出し": "先生が答えた質問：" + c["質問"][:30], "t_start": 0, "t_end": 0,
                       "lines": [{"行ID": sid, "t": 0, "text": a["text"], "who": "先生", "指す": None, "印": []}], "board": [], "lesson_label": "先生が質問カードに答えた内容"})
        nb.append({"kind": "先生の答え", "text": f"質問「{c['質問']}」への先生の答え：{a['text']}", "scene_ids": [sid], "授業": "先生が質問カードに答えた内容"})
    return scenes, nb

# ---------- 保護者レポート ----------
SECTIONS = ["今日習ったこと", "止まった所と質問", "先生に回った質問"]   # 開発者12/11 14:29：家でやることは外す（宿題は先生が自分で出す。基本は授業を見返す復習）
BAN = re.compile(r"点数|偏差値|順位|平均|他の子|ほかの子|クラス(で|の中)|さすが|すばらしい|素晴らしい|えらい|よくできま|頑張|がんばっ|苦手|得意|才能|センス|理解が(早|深|足|進)|きっと|おそらく|でしょう|かもしれ|と思われ|だと思い|ようです|みたいです|成長")
def report_material(data_dir, lesson_id, student_id):
    dirp = os.path.join(data_dir, lesson_id)
    sc = json.load(open(os.path.join(dirp, "scenes.json"), encoding="utf-8"))
    for s in sc: s["lesson_label"] = "今日の授業"
    refs = {("scene", s["scene_id"]) for s in sc}
    lines = []
    try:
        sb = json.load(open(os.path.join(dirp, "scenes_board.json"), encoding="utf-8"))
        for sid, v in sb.items():
            n = v.get("notes_by_student", {}).get(student_id)
            if n: lines.append(f'その子のノートの書き込み: 場面{sid}で{n}本（ページ{v.get("pages")}・問題{v.get("problems")}）')
    except Exception: pass
    try:                                                  # 話者分離した授業：先生がこの子に割り当てた声の発言（生徒の名前は声から特定しない）
        sp = json.load(open(os.path.join(dirp, "lesson.json"), encoding="utf-8")).get("話者") or {}
        mine = [r for r, sid in (sp.get("students") or {}).items() if sid == student_id]
        for u in sp.get("発話", []):
            if u["who"] in mine:
                refs.add(("utt", f'U{u["i"]}')); lines.append(f'【授業中の発言 U{u["i"]}】({u["t_start"]}秒・先生がこの子の声と割り当てた) {u["text"]}')
    except Exception: pass
    asks = [a for a in load_asks() if a["student_id"] == student_id and a["lesson_id"] == lesson_id]
    cards = [c for c in _load() if c.get("student_id") == student_id and c.get("lesson_id") == lesson_id]
    for a in asks:
        refs.add(("ask", a["id"])); st = a.get("stuck") or {}
        where = f'（そのとき：場面{st.get("scene_id")}「{st.get("見出し")}」・ページ{st.get("ページ")}・問題{st.get("問題")}）' if st else ""
        lines.append(f'【質問 {a["id"]}】{a["text"]} → {"答えを返した" if a["outcome"]=="答えた" else "先生のカードに回した" if a["outcome"]=="カード" else a["outcome"]}{where}')
    for c in cards:
        refs.add(("card", c["id"]))
        lines.append(f'【カード {c["id"]}】質問「{c["質問"]}」状態:{c["状態"]}' + (f'／先生の答え:{c["先生の答え"]["text"]}' if c.get("先生の答え") else ""))
    return sc, "\n".join(lines) or "（その子の質問・ノートの記録はありません）", refs, asks, cards

def make_report(data_dir, lesson_id, student_id):
    sc, extra, refs, asks, cards = report_material(data_dir, lesson_id, student_id)
    mat = scenes_text(sc) + "\n\n【この子の記録（生徒" + student_id + "）】\n" + extra
    user = (mat + "\n\n保護者向けの授業レポートを、この生徒1人×この授業1回について作れ。見出しは次の3つ：" + "／".join(SECTIONS) + "。\n"
        "【守ること】(1)材料に書かれていることだけを、短い文で。一文ごとに refs（根拠）を付ける：場面は {\"type\":\"scene\",\"id\":\"場面ID\"}、質問は {\"type\":\"ask\",\"id\":\"A…\"}、授業中の発言は {\"type\":\"utt\",\"id\":\"U…\"}、カードは {\"type\":\"card\",\"id\":\"C…\"}。"
        "(2)褒め言葉・励まし・性格や理解度の評価・推測・点数・他の子との比較は書かない。「止まった」と書けるのは、その子の質問・書き込み・授業中の発言の記録がある所だけ（発言は発言した事実だけ書き、間違いや理解度の評価はしない）。無ければ「記録はありません」の一文でよい（その文の根拠は不要＝refs 空）。"
        "\n出力: "
        '{"sentences":[{"section":"今日習ったこと","text":"...","refs":[{"type":"scene","id":"..."}]}]}')
    j = None
    for _ in range(2):
        out, rec = ask(SYS_COMMON, user, "保護者レポート", model=GATE_MODEL); j = _json(out)
        if j and isinstance(j.get("sentences"), list): break
        j = None
    if not j: raise RuntimeError("レポートのJSONが読めない")
    sents = [s for s in j["sentences"] if isinstance(s, dict) and isinstance(s.get("text"), str)]
    mech = []
    for s in sents:
        rs = s.get("refs") if isinstance(s.get("refs"), list) else []
        okref = bool(rs) and all(isinstance(r, dict) and (r.get("type"), r.get("id")) in refs for r in rs)
        if s.get("section") not in SECTIONS: mech.append("見出しが不明")
        elif BAN.search(s["text"]): mech.append("褒め・推測・比較の言葉")
        elif rs and not okref: mech.append("根拠が実在しない")
        elif not rs and "記録はありません" not in s["text"]: mech.append("根拠が無い")
        else: mech.append(None)
    ng = set()
    judge = [i for i, s in enumerate(sents) if mech[i] is None and s.get("refs")]
    if judge:
        gu = (mat + "\n\nあなたは厳しい点検役になれ。【レポートの文】\n" + json.dumps([{"i": i, "text": sents[i]["text"], "refs": sents[i]["refs"]} for i in judge], ensure_ascii=False) +
              "\n\n各文が、結んだ根拠の中に実際に書かれている内容だけか判定せよ。根拠に無い事実・褒め・励まし・理解度や性格の推測・他の子との比較・数字の誤りが一つでもあれば、だめな文。だめな文の i だけ返せ。全部よければ空。理由は書くな。出力: {\"ng\":[3]}")
        for _ in range(2):
            out, _r = ask(SYS_COMMON, gu, "レポート門番", model=GATE_MODEL); g = _json(out)
            if g and isinstance(g.get("ng"), list) and all(isinstance(x, int) and not isinstance(x, bool) and x in judge for x in g["ng"]): ng = set(g["ng"]); break
        else: raise RuntimeError("レポート門番のJSONが読めない")
    keep, drop = [], []
    for i, s in enumerate(sents):
        if mech[i]: drop.append({**s, "dropped_by": "機械", "reason": mech[i]})
        elif i in ng: drop.append({**s, "dropped_by": "門番AI"})
        else: keep.append(s)
    secs = [{"見出し": h, "文": [{"text": s["text"], "refs": s.get("refs", [])} for s in keep if s["section"] == h]} for h in SECTIONS]
    return {"lesson_id": lesson_id, "student_id": student_id, "sections": secs, "dropped": drop,
            "stats": {"made": len(sents), "機械で落とした": sum(1 for m in mech if m), "門番で落とした": len(ng), "kept": len(keep), "根拠の無い文(配る分)": 0},
            "材料": {"質問の数": len(asks), "カードの数": len(cards)}, "作った時刻": time.strftime("%Y-%m-%dT%H:%M:%S")}

def make_teaching(data_dir, lesson_id):
    """詳細版の見出し「先生の教え方」：今日の場面ごとに、先生がどの順番で・どんな言い方で教えたか（家で親が同じ言い方で手伝えるように）。
    一文ごとに場面を付け、機械と門番を通す（根拠の無い文は配らない）。生徒に依らない＝授業ごとに1回作って使い回す。"""
    sc = json.load(open(os.path.join(data_dir, lesson_id, "scenes.json"), encoding="utf-8"))
    for x in sc: x["lesson_label"] = "今日の授業"
    ids = {x["scene_id"] for x in sc}; mat = scenes_text(sc)
    user = (mat + "\n\n保護者向けに、先生がこの授業をどの順番で、どんな言い方で教えたかを書け（家で保護者が、先生と同じ言い方で子どもを手伝えるように）。"
        "場面ごとに1〜2文、場面の順に。先生の言い方は、授業の言葉のまま使う（先生が実際に言った言い回しは「」で引用してよい）。\n"
        "【守ること】(1)材料に書かれていることだけ。足さない。(2)一文ごとに根拠の場面を refs に付ける（{\"type\":\"scene\",\"id\":\"場面ID\"}）。(3)褒め・励まし・評価・推測・他の子との比較は書かない。生徒の発言は先生の教えではない。出力: "
        '{"sentences":[{"text":"先生は、まず…と言いました。","refs":[{"type":"scene","id":"..."}]}]}')
    j = None
    for _ in range(2):
        out, rec = ask(SYS_COMMON, user, "先生の教え方", model=GATE_MODEL); j = _json(out)
        if j and isinstance(j.get("sentences"), list): break
        j = None
    if not j: raise RuntimeError("先生の教え方のJSONが読めない")
    sents = [x for x in j["sentences"] if isinstance(x, dict) and isinstance(x.get("text"), str)]
    mech = []
    for x in sents:
        rs = x.get("refs") if isinstance(x.get("refs"), list) else []
        if not rs or not all(isinstance(r, dict) and r.get("type") == "scene" and r.get("id") in ids for r in rs): mech.append("根拠の場面が無い・実在しない")
        elif BAN.search(x["text"]): mech.append("褒め・推測・比較の言葉")
        else: mech.append(None)
    ng = set(); judge = [i for i in range(len(sents)) if mech[i] is None]
    if judge:
        gu = (mat + "\n\nあなたは厳しい点検役になれ。【先生の教え方の文】\n" + json.dumps([{"i": i, "text": sents[i]["text"], "refs": sents[i]["refs"]} for i in judge], ensure_ascii=False) +
              "\n\n各文が、結んだ場面の中に実際に書かれている内容（先生が言った順番・言い方）だけか判定せよ。場面に無い事実・先生が言っていない言い回しの引用・褒め・推測・数字の誤りが一つでもあれば、だめな文。だめな文の i だけ返せ。全部よければ空。理由は書くな。出力: {\"ng\":[3]}")
        for _ in range(2):
            out, _r = ask(SYS_COMMON, gu, "教え方の門番", model=GATE_MODEL); g = _json(out)
            if g and isinstance(g.get("ng"), list) and all(isinstance(x, int) and not isinstance(x, bool) and x in judge for x in g["ng"]): ng = set(g["ng"]); break
        else: raise RuntimeError("教え方の門番のJSONが読めない")
    keep = [{"text": x["text"], "refs": x["refs"]} for i, x in enumerate(sents) if not mech[i] and i not in ng]
    return {"見出し": "先生の教え方", "文": keep, "stats": {"made": len(sents), "機械で落とした": sum(1 for m in mech if m), "門番で落とした": len(ng), "kept": len(keep)}, "作った時刻": time.strftime("%Y-%m-%dT%H:%M:%S")}

def get_teaching(data_dir, lesson_id, refresh=False):
    cp = os.path.join(CARDS_DIR, f"teaching_{lesson_id}.json")
    if os.path.exists(cp) and not refresh: return json.load(open(cp, encoding="utf-8"))
    t = make_teaching(data_dir, lesson_id); json.dump(t, open(cp, "w", encoding="utf-8"), ensure_ascii=False, indent=1); return t

def register_report(data_dir):
    @bp.get("/report/<lesson_id>/<student_id>")
    def report(lesson_id, student_id):
        if not re.fullmatch(r"[A-Za-z0-9_\-]{1,40}", lesson_id) or not re.fullmatch(r"[A-Za-z0-9_\-]{1,40}", student_id): return {"error": "id は英数字と-_だけ"}, 400
        if not os.path.exists(os.path.join(data_dir, lesson_id, "scenes.json")): return {"error": "その授業はありません"}, 404
        cp = os.path.join(CARDS_DIR, f"report_{lesson_id}__{student_id}.json")
        if os.path.exists(cp) and request.args.get("refresh") != "1": return json.load(open(cp, encoding="utf-8"))
        try: r = make_report(data_dir, lesson_id, student_id)
        except Exception as e: return {"error": "レポートを作れませんでした: " + str(e)[:200]}, 502
        json.dump(r, open(cp, "w", encoding="utf-8"), ensure_ascii=False, indent=1); return r
    def get_report(lesson_id, student_id):                       # メール用：作り置きがあればそれ、無ければ作る
        cp = os.path.join(CARDS_DIR, f"report_{lesson_id}__{student_id}.json")
        if os.path.exists(cp): return json.load(open(cp, encoding="utf-8"))
        r = make_report(data_dir, lesson_id, student_id); json.dump(r, open(cp, "w", encoding="utf-8"), ensure_ascii=False, indent=1); return r
    register_report.get_report = get_report
    register_report.get_teaching = lambda lesson_id, refresh=False: get_teaching(data_dir, lesson_id, refresh)
