#!/usr/bin/env python3
"""成長する仕組み（開発者12/11 12:43の設計）の口。本番の /ask の根元は変えず、ここに足す。
①引く範囲＝その先生の全部の授業（年は印）　②お手本/使わない（授業・場面）　③説明の段（段1できる子用・段2ふつう・段3もっと下）
④全部の質問を先生へ（一覧・集計）　⑤教材のページ・問題番号で引く（教材の索引）
保存：データ/lessons/<授業>/marks.json（印と段）、データ/教材索引.json、データ/段案.json、質問の記録は cards の asks.jsonl。"""
import json, os, re, time, threading, collections
from flask import Blueprint, request
bp = Blueprint("seichou", __name__)
LOCK = threading.Lock()
_ctx = {}
def init(data_dir, load_all):
    _ctx["DATA"] = data_dir; _ctx["load_all"] = load_all
def DATA(): return _ctx["DATA"]
def _p(lid, fn): return os.path.join(DATA(), lid, fn)
def _okid(lid): return bool(re.fullmatch(r"[A-Za-z0-9_\-]{1,40}", lid or "")) and os.path.exists(_p(lid, "lesson.json"))
def _wr(path, obj):
    tmp = path + ".tmp"; json.dump(obj, open(tmp, "w", encoding="utf-8"), ensure_ascii=False, indent=1); os.replace(tmp, path)

MARKS = ("お手本", "使わない")
def load_marks(lid):
    try: m = json.load(open(_p(lid, "marks.json"), encoding="utf-8"))
    except Exception: m = {}
    m.setdefault("授業印", ""); m.setdefault("場面印", {}); m.setdefault("段", {}); return m
def scene_mark(m, sid): return m["場面印"].get(sid) or m["授業印"] or ""

# ---------- ② お手本／使わない ----------
@bp.route("/lesson/<lid>/mark", methods=["POST", "OPTIONS"])
def mark(lid):
    """{"印":"お手本|使わない|なし"} で授業ぜんたい、{"scene_id":"…","印":…} で場面。場面の印は授業の印より強い。"""
    if request.method == "OPTIONS": return "", 204
    if not _okid(lid): return {"error": "その授業はありません"}, 404
    q = request.get_json(force=True, silent=True) or {}; v = q.get("印")
    if v in ("なし", "", None): v = ""
    elif v not in MARKS: return {"error": "印は お手本 / 使わない / なし"}, 400
    with LOCK:
        m = load_marks(lid); sid = q.get("scene_id")
        if sid:
            if sid not in {s["scene_id"] for s in json.load(open(_p(lid, "scenes.json"), encoding="utf-8"))}: return {"error": "その場面はありません"}, 404
            if v: m["場面印"][sid] = v
            else: m["場面印"].pop(sid, None)
        else: m["授業印"] = v
        _wr(_p(lid, "marks.json"), m)
    return {"ok": True, "lesson_id": lid, "scene_id": sid, "印": v}

@bp.get("/lesson/<lid>/marks")
def marks_get(lid):
    if not _okid(lid): return {"error": "その授業はありません"}, 404
    m = load_marks(lid); sc = json.load(open(_p(lid, "scenes.json"), encoding="utf-8"))
    return {"lesson_id": lid, "授業印": m["授業印"], "場面": [{"scene_id": s["scene_id"], "見出し": s.get("見出し"), "t_start": s["t_start"], "t_end": s["t_end"], "印": m["場面印"].get(s["scene_id"], ""),
            "いまの印": scene_mark(m, s["scene_id"]) or "なし", "段": (m["段"].get(s["scene_id"]) or {}).get("段"), "同じ内容": (m["段"].get(s["scene_id"]) or {}).get("同じ内容")} for s in sc]}

# ---------- ③ 説明の段 ----------
@bp.route("/lesson/<lid>/dan", methods=["POST", "OPTIONS"])
def dan_set(lid):
    """先生が段を付ける。{"scene_id":"…","段":1,"同じ内容":"解の公式の導き方"} か {"items":[…]}。段=null で外す。
    同じ内容の名前が同じ場面どうし（授業をまたいでよい）が『同じ説明の段違い』。"""
    if request.method == "OPTIONS": return "", 204
    if not _okid(lid): return {"error": "その授業はありません"}, 404
    q = request.get_json(force=True, silent=True) or {}; items = q.get("items") or [q]
    ids = {s["scene_id"] for s in json.load(open(_p(lid, "scenes.json"), encoding="utf-8"))}; n = 0
    with LOCK:
        m = load_marks(lid)
        for it in items:
            sid = it.get("scene_id")
            if sid not in ids: return {"error": f"その場面はありません: {sid}"}, 404
            d = it.get("段")
            if d is None: m["段"].pop(sid, None); n += 1; continue
            if not isinstance(d, int) or isinstance(d, bool) or d < 1 or d > 9: return {"error": "段は1〜9の整数"}, 400
            g = str(it.get("同じ内容") or "").strip()
            if not g: return {"error": "同じ内容（同じ説明をまとめる名前）が要ります"}, 400
            m["段"][sid] = {"段": d, "同じ内容": g}; n += 1
        _wr(_p(lid, "marks.json"), m)
    return {"ok": True, "changed": n}

SYS = "あなたは塾の授業の記録を整理する。材料に無いことは足さない。出力は指定のJSONのみ。"
@bp.route("/dan_suggest", methods=["POST", "GET", "OPTIONS"])
def dan_suggest():
    """AIが段の案を出す（先生が決める＝この口は案を保存するだけで、段は付けない）。POSTで作る（AI1回）・GETで読む。"""
    if request.method == "OPTIONS": return "", 204
    path = os.path.join(DATA(), "..", "段案.json")
    if request.method == "GET":
        try: return json.load(open(path, encoding="utf-8"))
        except Exception: return {"案": [], "note": "まだ案がありません(POSTで作る)"}
    from ai import ask; from pipeline import _json
    lines = []
    for _, d, dirp in _ctx["load_all"]():
        if d["lesson_id"].startswith("L-TEST") and not request.args.get("試しも"): continue
        for s in json.load(open(os.path.join(dirp, "scenes.json"), encoding="utf-8")):
            t = " ".join(l["text"] for l in s["lines"] if l.get("who", "先生") == "先生")[:160]
            lines.append(f'{s["scene_id"]}｜{d.get("年","")}｜{s.get("見出し") or ""}｜{t}')
    user = "\n".join(lines) + ("\n\n上の場面のうち、同じ内容を別の深さで説明している場面どうしをまとめ、深さの段を付ける案を作れ。"
        "段1＝できる子用（簡潔・前提を知っている）／段2＝ふつう／段3＝もっと下（前提から丁寧）。同じ内容の説明が1つしか無い場面は入れない。"
        '出力: {"案":[{"同じ内容":"名前","場面":[{"scene_id":"…","段":1,"理由":"一言"}]}]}')
    for _ in range(2):
        out, rec = ask(SYS, user, "段の案")
        j = _json(out)
        if j and isinstance(j.get("案"), list):
            ids = set(l.split("｜")[0] for l in lines)
            for g in j["案"]: g["場面"] = [x for x in g.get("場面", []) if x.get("scene_id") in ids]
            j["決めるのは"] = "先生（POST /lesson/<授業>/dan で付ける）"; j["作った"] = time.strftime("%Y-%m-%d %H:%M"); _wr(path, j); return j
    return {"error": "案のJSONが読めない"}, 502

def dan_pool(scenes, dan, pinned=()):
    """同じ内容の説明の段違いから、指定の段(なければ一番近い・同じ近さなら下の段)を残す。段の無い場面はそのまま。"""
    groups = collections.defaultdict(list)
    for s in scenes:
        if s.get("同じ内容"): groups[s["同じ内容"]].append(s)
    drop = set(); deeper = False; chosen = {}
    for g, ss in groups.items():
        tiers = sorted({s["段"] for s in ss})
        pin = sorted({s["段"] for s in ss if s["scene_id"] in pinned})   # 教材の索引で指された場面があれば、その段の中から（指定の段に一番近い段を）選ぶ
        cand = pin or tiers; pick = min(cand, key=lambda t: (abs(t - dan), -t)); chosen[g] = pick
        for s in ss:
            if s["段"] != pick: drop.add(s["scene_id"])
    return [s for s in scenes if s["scene_id"] not in drop], chosen, groups

def deeper_exists(used, groups, chosen):
    """使った場面が属す『同じ内容』に、いまの段より下（数字が大きい）の説明があるか。"""
    gs = {s.get("同じ内容") for s in used if s.get("同じ内容")}
    return any(max(x["段"] for x in groups[g]) > chosen[g] for g in gs if g in groups)

# ---------- ① 全部の授業から引く材料 ----------
def label_of(d, mk, m=None):
    y = d.get("年", ""); u = d.get("単元") or ""; dt = d.get("日付") or d.get("date") or ""
    return f'{y}の授業「{u[:24]}」' + (f'（{dt}）' if dt else "") + ("（お手本）" if mk == "お手本" else "")

def build_pool(hint, teacher, dan, pinned=()):
    """先生の全部の授業の場面と教え帳。使わないは除く。お手本＞印なし(新しい順)。段で絞る。"""
    scenes, nb = [], []; ls = _ctx["load_all"]()
    if teacher: ls = [x for x in ls if (x[1].get("teacher_id") or x[1].get("先生")) in (teacher, None, "")]
    ls.sort(key=lambda x: -x[0])                                                                   # 新しく入れた順
    ls.sort(key=lambda x: str(x[1].get("日付") or x[1].get("date") or ""), reverse=True)           # 台本に日付があれば新しい日付が先
    ls.sort(key=lambda x: (0 if load_marks(x[1]["lesson_id"])["授業印"] == "お手本" else 1, 0 if x[1]["lesson_id"] == hint else 1))   # お手本＞今日の授業
    for mt, d, dirp in ls:
        lid = d["lesson_id"]; m = load_marks(lid)
        sc = json.load(open(os.path.join(dirp, "scenes.json"), encoding="utf-8")); n = json.load(open(os.path.join(dirp, "notebook.json"), encoding="utf-8"))
        keep = []
        for s in sc:
            mk = scene_mark(m, s["scene_id"])
            if mk == "使わない": continue            # 索引で当たっても使わないは引かない
            g = m["段"].get(s["scene_id"]) or {}
            s["印"] = mk; s["lesson_label"] = label_of(d, mk) + ("（今日・先に使う）" if lid == hint else "")
            if g: s["段"] = g["段"]; s["同じ内容"] = g["同じ内容"]
            keep.append(s)
        ok = {s["scene_id"] for s in keep}
        scenes += keep
        # お手本の場面を先頭側へ（同じ授業の中でも）
        nb += [{**i, "授業": label_of(d, "")} for i in n if any(x in ok for x in i.get("scene_ids", []))]
    scenes.sort(key=lambda s: (0 if s["scene_id"] in pinned else 1, 0 if s["印"] == "お手本" else 1))   # 教材の索引で当たった場面を先頭に   # 安定ソート＝お手本が先・あとは授業の新しい順のまま
    pool, chosen, groups = dan_pool(scenes, dan, pinned)
    ok = {s["scene_id"] for s in pool}
    nb = [i for i in nb if any(x in ok for x in i.get("scene_ids", []))]
    return pool, nb, chosen, groups

# ---------- ⑤ 教材のページ・問題番号 ----------
IDX = lambda: os.path.join(DATA(), "..", "教材索引.json")
def load_idx():
    try: return json.load(open(IDX(), encoding="utf-8"))
    except Exception: return []
@bp.route("/kyouzai/index", methods=["POST", "GET", "OPTIONS"])
def kyouzai_index():
    """教材の索引（ページ・問題番号 ⇄ 授業の場面・時刻）。POST {"items":[{"教材":"名前","page":35,"問題":"3","lesson_id":…,"scene_id":…,"t":秒}…],"置き換え":true}。
    教材の画像(/kyoushitsu/kyouzai で取り込んだ url)は "url" に入れて結べる。"""
    if request.method == "OPTIONS": return "", 204
    if request.method == "GET":
        r = [e for e in load_idx() if str(e.get("page")) == request.args.get("page", str(e.get("page"))) and (not request.args.get("教材") or e.get("教材") == request.args["教材"])]
        return {"items": r, "count": len(r)}
    q = request.get_json(force=True, silent=True) or {}; its = q.get("items") or [q]; out = []
    for e in its:
        if not isinstance(e.get("page"), int) or isinstance(e.get("page"), bool): return {"error": "page は整数"}, 400
        if not e.get("scene_id") or not _okid(str(e["scene_id"]).split("#")[0]): return {"error": f'場面が無い: {e.get("scene_id")}'}, 404
        out.append({"教材": e.get("教材") or "", "page": e["page"], "問題": str(e.get("問題") or ""), "lesson_id": str(e["scene_id"]).split("#")[0], "scene_id": e["scene_id"], "t": e.get("t"), "url": e.get("url")})
    with LOCK:
        cur = [] if q.get("置き換え") else load_idx()
        for e in out:
            cur = [c for c in cur if not (c["教材"] == e["教材"] and c["page"] == e["page"] and c["問題"] == e["問題"] and c["scene_id"] == e["scene_id"] and c.get("t") == e.get("t"))] + [e]
        _wr(IDX(), cur)
    return {"ok": True, "count": len(cur)}

PAGE = re.compile(r"(?:[pPｐＰ][.．。]?\s*([0-9０-９]+))|(?:([0-9０-９]+)\s*(?:ページ|頁|ぺーじ))")
PROB = re.compile(r"(?:問\s*([0-9０-９]+(?:\s*[-ー−の]\s*[0-9０-９]+)?))|(?:([0-9０-９]+)\s*番)|(?:(?:問題|もんだい)\s*([0-9０-９]+))")
def _n(s): return s.translate(str.maketrans("０１２３４５６７８９", "0123456789")).replace(" ", "") if s else s
def parse_ref(text):
    """『p.35の問3』『35ページの3番』→ (35, "3")。ページが読めなければ (None, 問題)。"""
    m = PAGE.search(text or ""); pg = _n(m.group(1) or m.group(2)) if m else None
    pm = PROB.search(PAGE.sub(" ", text or "")); pr = _n(next((g for g in pm.groups() if g), None)) if pm else None
    return (int(pg) if pg else None), pr
def lookup(text, teacher_lessons=None):
    pg, pr = parse_ref(text)
    if pg is None: return None
    hit = [e for e in load_idx() if e["page"] == pg]
    exact = [e for e in hit if pr and e["問題"] == pr]
    use = exact or (hit if not pr or not exact else [])
    return {"page": pg, "問題": pr, "当たり": "ページと問題" if exact else ("ページだけ" if hit else "なし"), "items": use}

# ---------- ④ 全部の質問を先生へ ----------
HIDE = ("S-HAYASHI", "S-声試験", "S-V3", "S-t", "S-TEST")      # 試験・測定に使った生徒。先生用の一覧と集計には出さない（?全部=1 で出る・記録は消さない）
def _asks():
    import cards; a = cards.load_asks()
    return a if (request.args.get("全部") or request.args.get("all")) else [x for x in a if not str(x.get("student_id") or "").startswith(HIDE)]
@bp.get("/teacher/asks")
def teacher_asks():
    """先生用：届いた質問ぜんぶ（答えた物も）。?student_id= &scene_id= &lesson_id= &outcome= &limit="""
    a = _asks(); f = request.args
    for k, fld in (("student_id", "student_id"), ("lesson_id", "lesson_id"), ("outcome", "outcome")):
        if f.get(k): a = [x for x in a if x.get(fld) == f[k]]
    if f.get("scene_id"): a = [x for x in a if f["scene_id"] in (x.get("scenes") or [])]
    if f.get("わからないだけ"): a = [x for x in a if x.get("わからない")]
    lim = int(f.get("limit", 200) or 200)
    return {"asks": list(reversed(a))[:lim], "count": len(a)}

@bp.get("/teacher/asks/summary")
def teacher_summary():
    """生徒ごと・場面ごと・質問ごとの回数。止まった所（わからない・カードになった・授業に無い）が分かる。"""
    a = _asks(); by_s = {}; by_c = {}; by_q = collections.Counter()
    for x in a:
        sid = x.get("student_id") or "?"; s = by_s.setdefault(sid, {"質問の数": 0, "答えた": 0, "カードにした": 0, "わからない": 0, "場面ごと": collections.Counter(), "質問ごと": collections.Counter()})
        s["質問の数"] += 1; s["答えた"] += x.get("outcome") == "答えた"; s["カードにした"] += x.get("outcome") == "カード"; s["わからない"] += bool(x.get("わからない"))
        s["質問ごと"][x.get("text", "")[:40]] += 1; by_q[x.get("text", "")[:40]] += 1
        for sc in x.get("scenes") or []:
            s["場面ごと"][sc] += 1; c = by_c.setdefault(sc, {"聞かれた回数": 0, "わからない": 0, "生徒": collections.Counter()})
            c["聞かれた回数"] += 1; c["わからない"] += bool(x.get("わからない")); c["生徒"][sid] += 1
    fix = lambda d: {k: (dict(v.most_common()) if isinstance(v, collections.Counter) else v) for k, v in d.items()}
    return {"件数": len(a), "生徒ごと": {k: fix(v) for k, v in by_s.items()}, "場面ごと": dict(sorted(((k, fix(v)) for k, v in by_c.items()), key=lambda kv: -kv[1]["聞かれた回数"])),
            "よく聞かれた質問": by_q.most_common(10)}
