#!/usr/bin/env python3
"""板書を読む係と、声と板書の突き合わせ。

① 線 → 板書の写真   kugiru（ペンが止まった時・ページ/問題が変わった時で区切る）→ shashin（線をPNGに描き直す。新しい線は濃く・前からある線は薄く）
② 板書を読む係       yomu（AI・画像：claude -p に画像を Read させる）→ 式（色つき）・図（グラフ・頂点・軸・切片…）・言葉を JSON に。どの線から読んだか（線ID）を残す
③ 声と板書の突き合わせ tsukiawase（同じ時計の前後 数秒）。声の式と板書の式を sympy で比べる
     一致            → 両方に「確か」の印
     声だけ崩れている → 声の聞き違い：板書の式で直す（式表記の③）
     板書だけ崩れている → 字の読み違い：声の式で直す
     両方はっきり違う  → 先生の書き間違い／言い間違い：直さず「先生への1タップ確認」へ
   zu_to_koe：声の「頂点は 2、1」と図の頂点 (2,1) を照らす
④ カードの裏へ       to_events（読み取り結果 → bunrui.build_cards の board_events。出どころは「板書（読み取り）」）／zu_ura（図の記述を引けるように）／hiku_zu（「グラフの頂点ってどこ」）
本物の線は {type:stroke, id, by, layer, color, w, pts:[[x,y]…0〜1]}（iPadから）と、時刻の記録 {t, t_end, id, by, layer}（記録の側）に分かれて届く。merge_strokes で id でつなぐ。"""
import tempfile, json, os, re, sys, subprocess, time, datetime, difflib, glob
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import bunrui, shiki_hyouki as S
from PIL import Image, ImageDraw
SCRATCH = os.environ.get("ARE_SCRATCH") or os.path.join(tempfile.gettempdir(), "arepita_scratch")
LOG = os.path.join(HERE, "..", "呼び出し記録.jsonl")

# ── ① 線 → 写真 ──────────────────────────────────────────
def merge_strokes(live_items, record):
    """live_items＝ /kyoushitsu/ita の出来事（pts・color・w・by・layer・id と erase）、record＝時刻の記録（t・t_end・id）。id でつなぎ、消された線は除く。"""
    tm = {r["id"]: r for r in record if r.get("type") == "stroke"}
    erased = {e.get("target") for e in live_items if e.get("type") == "erase"}
    out = []
    for e in live_items:
        if e.get("type") != "stroke" or e.get("id") in erased or e.get("layer", "board") != "board": continue
        r = tm.get(e["id"], {})
        out.append({**e, "t": r.get("t", e.get("t")), "t_end": r.get("t_end", e.get("t_end"))})
    return sorted([s for s in out if s.get("t") is not None], key=lambda s: s["t"])

def kugiru(strokes, page_events=(), gap=3.0):
    """線の時刻で区切る。①ペンが gap 秒以上止まった ②ページ・問題が切り替わった。戻り：[[線…], …]"""
    marks = sorted(e["t"] for e in page_events if e.get("type") in ("page", "problem") and e.get("t") is not None)
    segs = []; cur = []
    for s in sorted(strokes, key=lambda s: s["t"]):
        if cur:
            prev_end = max((x.get("t_end") or x["t"]) for x in cur)
            if s["t"] - prev_end >= gap or any(prev_end < m <= s["t"] for m in marks): segs.append(cur); cur = []
        cur.append(s)
    if cur: segs.append(cur)
    return segs

def shashin(strokes, new_ids=None, size=(1600, 1200), path=None, bg="white"):
    """線を PNG に描き直す。new_ids があれば、それ以外の線は薄いグレー（前からある線）。新しい線だけを読ませるため。"""
    W, H = size; im = Image.new("RGB", size, bg); d = ImageDraw.Draw(im)
    for s in strokes:
        col = s.get("color") or "#222222"
        if new_ids is not None and s["id"] not in new_ids: col = "#c8c8c8"
        pts = [(x * W, y * H) for x, y in s["pts"]]; w = max(2, int((s.get("w") or 3) * W / 800))
        if len(pts) == 1: pts = [pts[0], (pts[0][0] + 1, pts[0][1])]
        d.line(pts, fill=col, width=w, joint="curve")
        for p in (pts[0], pts[-1]): d.ellipse([p[0] - w / 2, p[1] - w / 2, p[0] + w / 2, p[1] + w / 2], fill=col)
    if path: im.save(path)
    return im

def _bbox(s):
    xs = [p[0] for p in s["pts"]]; ys = [p[1] for p in s["pts"]]
    return min(xs), min(ys), max(xs), max(ys)

def senID(strokes, bbox, pad=0.015):
    """読み取りの bbox（0〜1）の中に中心がある線の id"""
    x0, y0, x1, y1 = bbox; out = []
    for s in strokes:
        a, b, c, d = _bbox(s); cx, cy = (a + c) / 2, (b + d) / 2
        if x0 - pad <= cx <= x1 + pad and y0 - pad <= cy <= y1 + pad: out.append(s["id"])
    return out

# ── ② 板書を読む係（AI・画像）────────────────────────────────
PROMPT = ("あなたは数学の授業の黒板（iPadの手書き）を読む係です。画像ファイル {path} を Read で開いて見てください。"
          "{only}書いてある物を、次の JSON だけで答えてください（前置き・説明・コードフェンスなし）：\n"
          '{{"式":[{{"text":"1行の式（＝は全角、マイナスは−、二乗は²、かっこは半角）","color":"インクの色（黒・赤・青など）","bbox":[x0,y0,x1,y1],"確か":0〜1}}],'
          '"図":[{{"種類":"グラフ|矢印|囲み|表|その他","頂点":[x,y]か null,"軸":"x=2 のような式か null","向き":"下に凸|上に凸|null","切片":"読めた切片か null","点線あり":true|false,"色":"…","bbox":[x0,y0,x1,y1],"説明":"20字以内"}}],'
          '"言葉":[{{"text":"日本語の文字","bbox":[x0,y0,x1,y1]}}]}}\n'
          "bbox は画像全体を 0〜1 にした左上と右下。式と言葉は1行ずつ分ける。読めない字は ? にして「確か」を下げる。見えない物を作らない。")

def ask_image(path, only_dark=False, model="sonnet", timeout=300, label="板書読み"):
    os.makedirs(SCRATCH, exist_ok=True)
    cmd = ["claude", "-p", "--model", model, "--output-format", "json", "--tools", "Read", "--allowedTools", "Read", "--no-session-persistence",
           "--disable-slash-commands", "--setting-sources", "", "--strict-mcp-config",
           "--system-prompt", "あなたは黒板の写真を読む係。答えは指定の JSON だけ。"]
    only = "濃い（黒や色のついた）線だけを読み、薄いグレーの線は前からある物なので読まないでください。" if only_dark else ""
    t0 = time.time()
    r = subprocess.run(cmd, input=PROMPT.format(path=path, only=only), capture_output=True, text=True, timeout=timeout, cwd=SCRATCH)
    dt = time.time() - t0
    try: j = json.loads(r.stdout)
    except Exception: j = {"result": "", "error": (r.stdout + r.stderr)[:300]}
    u = j.get("usage", {})
    rec = {"at": datetime.datetime.now().isoformat(timespec="seconds"), "label": label, "model": model, "sec": round(dt, 1), "cost_usd": j.get("total_cost_usd"),
           "in": u.get("input_tokens"), "cache_create": u.get("cache_creation_input_tokens"), "cache_read": u.get("cache_read_input_tokens"), "out": u.get("output_tokens"),
           "error": j.get("error") or (j.get("is_error") and j.get("result"))}
    try:
        with open(LOG, "a", encoding="utf-8") as f: f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    except Exception: pass
    return j.get("result", ""), rec

def norm_text(t):
    """読み取った式の書き方をそろえる：ASCIIの = - を ＝ − に（板書の表記）"""
    return (t or "").replace("=", "＝").replace("-", "−").replace("−>", "->")

def parse_reading(txt):
    m = re.search(r"\{.*\}", txt or "", re.S)
    if not m: return None
    try: d = json.loads(m.group(0))
    except Exception: return None
    d.setdefault("式", []); d.setdefault("図", []); d.setdefault("言葉", [])
    for x in d["式"]: x["text"] = norm_text(x.get("text"))
    return d

def yomu(path, only_dark=False):
    """写真1枚 → {式,図,言葉}。読めなかったら None（理由は raw に）"""
    txt, rec = ask_image(path, only_dark)
    d = parse_reading(txt)
    if d is None: return {"error": "JSONにならなかった", "raw": (txt or "")[:300], "式": [], "図": [], "言葉": []}
    d["_rec"] = {k: rec.get(k) for k in ("sec", "cost_usd")}
    return d

def yomu_kugiri(strokes, page_events=(), size=(1600, 1200), outdir=None, gap=3.0):
    """区切りごとに写真→読む。線ID・時刻つきの読み取りを返す：[{t, t_end, 種類:'式'|'図'|'言葉', text…, 線ID, 出どころ}]"""
    outdir = outdir or SCRATCH; os.makedirs(outdir, exist_ok=True); res = []
    for n, seg in enumerate(kugiru(strokes, page_events, gap), 1):
        alive = [s for s in strokes if s["t"] <= max((x.get("t_end") or x["t"]) for x in seg)]
        p = os.path.join(outdir, f"ban_{n:03d}.png"); shashin(alive, {s["id"] for s in seg}, size, p)
        d = yomu(p, only_dark=True); t0 = min(s["t"] for s in seg); t1 = max((s.get("t_end") or s["t"]) for s in seg)
        for kind in ("式", "図", "言葉"):
            for it in d[kind]:
                ids = senID(seg, it["bbox"]) if it.get("bbox") else [s["id"] for s in seg]
                res.append({**it, "種類": kind, "t": t0, "t_end": t1, "線ID": ids or [s["id"] for s in seg], "区切り": n, "出どころ": "板書（読み取り）"})
    return res

# ── ③ 声と板書の突き合わせ ─────────────────────────────────────
def _fm(t):
    """式として比べられる形（全角・²・空白をそろえた文字）"""
    return bunrui.norm_formula(t).replace("*", "")

def _sim(a, b):
    return difflib.SequenceMatcher(None, S._strip_br(a), S._strip_br(b)).ratio()

def _voice_formulas(raw):
    """声の1行 → 式の候補 [(式の文字, 壊れているか)]。壊れ＝読めない・読み上げの言葉が残る"""
    h = S.hyouji(raw, [])
    out = []
    # 崩れた聞き取り（「01Yイコールに X の2乗」）も拾う：イコール/＝を含む塊を、前後の日本語1〜2字まで含めて取る
    for r in S._formula_runs(h["表示"]):
        out.append((r, (not S._parses(r)) or bool(S.residual(h["表示"]))))
    if not out and re.search(r"イコール|＝|=", raw):
        m = re.search(r"[0-9A-Za-zxy]*\s*[A-Za-z]\s*(イコール|＝|=).{0,12}", raw)
        if m: out.append((m.group(0), True))
    return out, h["表示"]

def _board_ok(item):
    t = item["text"]
    return S._parses(t) and "?" not in t and "？" not in t and (item.get("確か", 1) or 0) >= 0.6

def tsukiawase(voice_lines, board_items, window=10.0):
    """声（先生の行）と板書の式を、同じ時計の前後 window 秒で比べる。
    voice_lines=[{行ID,t,text}]、board_items=[{text,t,線ID?,確か?}]（式だけ）。
    戻り：[{行ID,声の式,板書の式,結果,理由,直し}]。結果＝一致|部分|声の聞き違い|字の読み違い|両方はっきり違う|両方崩れ|板書に無い
    「両方はっきり違う」は直さずに返す。直すのは hantei / naoshi_all（AIが判断して直し、印を付け、元は残す。先生が1タップで戻せる）"""
    out = []
    for v in voice_lines:
        vfs, shown = _voice_formulas(v["text"])
        near = [b for b in board_items if abs(b["t"] - v["t"]) <= window]
        for vf, vbroken in vfs:
            if not near: out.append({"行ID": v["行ID"], "声の式": vf, "板書の式": None, "結果": "板書に無い", "理由": "前後の板書に式が無い"}); continue
            best = max(near, key=lambda b: (_sim(vf, b["text"]) if not vbroken else _sim(re.sub(r"[^\w＝=²+−\-()]", "", vf), b["text"])))
            b = best; bt = b["text"]; bbroken = not _board_ok(b)
            if not vbroken and not bbroken:
                if S.bunrui.same_expr(vf, bt) is True or _fm(vf) == _fm(bt) or S._strip_br(vf) == S._strip_br(bt):
                    out.append({"行ID": v["行ID"], "声の式": vf, "板書の式": bt, "結果": "一致", "理由": "sympyで同じ式", "確か": "両方", "線ID": b.get("線ID")}); continue
                if S.match_board(vf, [bt])[0] == "部分" or S.match_board(bt, [vf])[0] == "部分":
                    out.append({"行ID": v["行ID"], "声の式": vf, "板書の式": bt, "結果": "部分", "理由": "どちらかがもう片方の一部"}); continue
                if _sim(vf, bt) < 0.45:
                    out.append({"行ID": v["行ID"], "声の式": vf, "板書の式": None, "結果": "板書に無い", "理由": "似た板書の式が前後に無い"}); continue
                out.append({"行ID": v["行ID"], "声の式": vf, "板書の式": bt, "結果": "両方はっきり違う", "理由": "両方はっきりしていて式が違う→hantei（AIが判断して直す）へ", "線ID": b.get("線ID"), "板書t": b.get("t")}); continue
            if _sim(re.sub(r"[^\w＝=²+−\-()]", "", vf), bt) < 0.3 and vbroken and bbroken:
                out.append({"行ID": v["行ID"], "声の式": vf, "板書の式": None, "結果": "板書に無い", "理由": "似た板書が無い"}); continue
            if vbroken and not bbroken: out.append({"行ID": v["行ID"], "声の式": vf, "板書の式": bt, "結果": "声の聞き違い", "理由": "声の式だけ崩れている", "直し": {"声の表示": bt}, "線ID": b.get("線ID")})
            elif bbroken and not vbroken: out.append({"行ID": v["行ID"], "声の式": vf, "板書の式": bt, "結果": "字の読み違い", "理由": "板書の読みだけ崩れている", "直し": {"板書": vf}, "線ID": b.get("線ID")})
            else: out.append({"行ID": v["行ID"], "声の式": vf, "板書の式": bt, "結果": "両方崩れ", "理由": "声も板書も読めない"})
    return out

_V = re.compile(r"頂点は\s*(マイナス)?\s*(\d+(?:\.\d+)?)\s*[、,]\s*(マイナス)?\s*(\d+(?:\.\d+)?)")
_A = re.compile(r"軸は[^。]{0,12}?x\s*(?:イコール|＝|=)\s*(マイナス|−)?\s*(\d+(?:\.\d+)?)")
def zu_to_koe(raw, zu):
    """声の「頂点は 2、1」「軸は x イコール 2」「上に凸」と、図（頂点・軸・向き）を照らす。戻り：[{項目,声,図,結果}]"""
    out = []
    m = _V.search(raw)
    if m and zu.get("頂点"):
        v = (-float(m.group(2)) if m.group(1) else float(m.group(2)), -float(m.group(4)) if m.group(3) else float(m.group(4)))
        g = tuple(float(x) for x in zu["頂点"]); out.append({"項目": "頂点", "声": list(v), "図": list(g), "結果": "一致" if v == g else "食い違い"})
    m = _A.search(raw)
    if m and zu.get("軸"):
        v = (-float(m.group(2)) if m.group(1) else float(m.group(2))); mm = re.search(r"(-?\d+(?:\.\d+)?)", _fm(str(zu["軸"]))); g = float(mm.group(1)) if mm else None
        out.append({"項目": "軸", "声": v, "図": g, "結果": "一致" if g is not None and v == g else "食い違い"})
    for k in ("下に凸", "上に凸"):
        if k in raw and zu.get("向き"): out.append({"項目": "向き", "声": k, "図": zu["向き"], "結果": "一致" if zu["向き"] == k else "食い違い"})
    return out

# ── ④ カードの裏へ ──────────────────────────────────────
def to_events(readings):
    """読み取り（式・言葉）→ bunrui.build_cards の board_events。出どころ＝板書（読み取り）"""
    ev = []
    for i, r in enumerate(readings):
        if r["種類"] != "式": continue
        ev.append({"type": "stroke", "layer": "board", "id": f"yomi{i}", "t": r["t"], "t_end": r["t_end"], "text": r["text"], "線ID": r.get("線ID"), "確か": r.get("確か"), "出どころ": "板書（読み取り）"})
    return ev

def zu_ura(lid, readings, voice_lines=None, window=12.0, save=True):
    """図の記述を、データ/lessons/<lid>/zu_ura.json に（検索で引けるように）。近い先生の言葉（行ID・原文・声の区間）を付ける"""
    out = []
    for i, r in enumerate(x for x in readings if x["種類"] == "図"):
        near = [v for v in (voice_lines or []) if abs(v["t"] - r["t"]) <= window]
        kw = " ".join(filter(None, [r.get("種類"), "頂点" if r.get("頂点") else "", "軸" if r.get("軸") else "", r.get("向き") or "", "切片" if r.get("切片") else "", "点線" if r.get("点線あり") else "", r.get("説明") or "", "グラフ放物線"]))
        out.append({"id": f"{lid}/Z{i + 1}", "授業": lid, "種類": r.get("種類"), "頂点": r.get("頂点"), "軸": r.get("軸"), "向き": r.get("向き"), "切片": r.get("切片"), "説明": r.get("説明"), "色": r.get("色"),
                    "検索語": kw, "線ID": r.get("線ID"), "時刻": {"始め": r["t"], "終わり": r["t_end"]}, "出どころ": r.get("出どころ", "板書（読み取り）"),
                    "先生の一言": [{"行ID": v["行ID"], "t": v["t"], "原文": v.get("text") or v.get("原文"), "表示": v.get("表示")} for v in near]})
    if save: json.dump(out, open(os.path.join(bunrui.ldir(lid), "zu_ura.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    return out

_ZQ = [("頂点", r"頂点"), ("軸", r"軸|対称"), ("向き", r"凸|開|向き"), ("切片", r"切片|y軸との|交点"), ("グラフ", r"グラフ|放物線|図|曲線")]
def hiku_zu(question, lessons=None, limit=3):
    """「グラフの頂点ってどこ」→ 図の記述から、頂点などを持つ図と、そのとき先生が言った言葉（原文・声の区間）を返す"""
    want = [k for k, rx in _ZQ if re.search(rx, question)]
    res = []
    for lid in (lessons or bunrui.all_lessons()):
        p = os.path.join(bunrui.ldir(lid), "zu_ura.json")
        if not os.path.exists(p): continue
        mk = bunrui._load(os.path.join(bunrui.ldir(lid), "marks.json"), {}) or {}
        if mk.get("授業印") == "使わない": continue                   # 先生が「使わない」とした授業の図は引かない
        for z in json.load(open(p, encoding="utf-8")):
            s = sum(1 for k in want if (k == "頂点" and z.get("頂点")) or (k == "軸" and z.get("軸")) or (k == "向き" and z.get("向き")) or (k == "切片" and z.get("切片")) or (k == "グラフ" and z["種類"] == "グラフ"))
            for dk in ("上に凸", "下に凸"):                       # 「上に凸ってどんなグラフ」→向きが同じ図を先に
                if dk in question: s += 5 if z.get("向き") == dk else -5
            if want and s == 0: continue
            res.append((s, z))
    res.sort(key=lambda x: -x[0])
    return [{"図": z["id"], "授業": z["授業"], "種類": z["種類"], "頂点": z["頂点"], "軸": z["軸"], "向き": z["向き"], "時刻": z["時刻"], "線ID": z["線ID"], "先生の一言": z["先生の一言"], "出どころ": z["出どころ"]} for s, z in res[:limit]]


# ── ⑤ 両方はっきり違う時：AIが判断して直す（開発者20:09）─────────────────
def _teacher(lid): return bunrui._load(os.path.join(bunrui.ldir(lid), "lesson.json"), {}).get("teacher_id") or bunrui._load(os.path.join(bunrui.ldir(lid), "lesson.json"), {}).get("先生")
def kuse_path(lid):
    import kikichigai as KK
    t = _teacher(lid); base = KK.path(t) if t else None
    return base.replace(".json", "_板書と声.json") if base else None
def kuse_load(lid):
    p = kuse_path(lid)
    if not p or not os.path.exists(p): return {"戻された": [], "正しかった側": {"声": 0, "板書": 0}, "直した": []}
    return json.load(open(p, encoding="utf-8"))
def kuse_save(lid, d):
    p = kuse_path(lid)
    if not p: return
    os.makedirs(os.path.dirname(p), exist_ok=True); json.dump(d, open(p, "w", encoding="utf-8"), ensure_ascii=False, indent=1)

def _eq(a, b):
    try: return bunrui.same_expr(a, b) is True
    except Exception: return False

def _chain(v, b, prev, nxt):
    """前の板書の式・次の板書の式と、sympyで「同じ式」でつながるのは声と板書のどちらか。戻り：(手がかり dict, 決まった側 or None)"""
    c = {"前の式": prev, "次の式": nxt, "前とつながる": [], "次とつながる": []}
    for name, f in (("声", v), ("板書", b)):
        if prev and _eq(prev, f): c["前とつながる"].append(name)
        if nxt and _eq(nxt, f): c["次とつながる"].append(name)
    sup = {"声": len(set(["声"]) & set(c["前とつながる"])) + len(set(["声"]) & set(c["次とつながる"])), "板書": len(set(["板書"]) & set(c["前とつながる"])) + len(set(["板書"]) & set(c["次とつながる"]))}
    side = "声" if sup["声"] > sup["板書"] else ("板書" if sup["板書"] > sup["声"] else None)
    return c, side

def hantei(lid, voice_raw, v, b, prev=None, nxt=None, ask=None, around=None):
    """声の式 v と板書の式 b が、両方はっきりしていて違う時の判断。手がかり：①前の板書の式から計算でつながる側 ②次の板書の式が前提にしている側 ③その先生のクセ帳。
    戻り：{判断:'声が正しい'|'板書が正しい'|'どちらも正しい'|'決められない', 正しい式, 理由, 方法:'クセ帳'|'計算'|'AI', 手がかり}"""
    kuse = kuse_load(lid); clue, side = _chain(v, b, prev, nxt)
    for e in kuse["戻された"]:                                       # 先生が戻した組は、同じ組なら今度は直さない
        if _fm(e["声の式"]) == _fm(v) and _fm(e["板書の式"]) == _fm(b): return {"判断": "どちらも正しい", "正しい式": None, "理由": f"先生が前に戻した組（{e['先生の答え']}）", "方法": "クセ帳", "手がかり": clue}
    if side:
        n = {"声": "声が正しい", "板書": "板書が正しい"}[side]; ok = v if side == "声" else b
        when = "・".join(x for x in (("前の式から" if side in clue["前とつながる"] else ""), ("次の式へ" if side in clue["次とつながる"] else "")) if x)
        return {"判断": n, "正しい式": ok, "理由": f"{side}の式だけが{when}計算でつながる", "方法": "計算", "手がかり": clue}
    import ai
    ask = ask or (lambda sy, us, lb: ai.ask(sy, us, lb))
    try: os.makedirs(ai.SCRATCH, exist_ok=True)
    except Exception: pass
    sysm = ("あなたは数学の授業の補助係。先生が声で言った式と、黒板に書いた式が、両方はっきりしていて違う。どちらが先生の意図か、間違いを恐れず判断する。"
            "手がかり：前の板書の式から計算でつながるのはどちらか／次の板書の式がどちらを前提にしているか／前後で先生が言った言葉（その式を使った続きの計算など）／その先生のクセ。"
            "出力はJSONだけ：{\"判断\":\"声が正しい\"|\"板書が正しい\"|\"どちらも正しい\"|\"決められない\",\"理由\":\"30字以内\"}。"
            "『どちらも正しい』は、別の形・途中の言い方で、片方が間違いではない時。")
    us = json.dumps({"声（先生の言葉の原文）": voice_raw, "声の式": v, "板書の式": b, "前の板書の式": prev, "次の板書の式": nxt,
                     "計算でつながる側": {"前": clue["前とつながる"], "次": clue["次とつながる"]},
                     "前後の先生の言葉": around or [], "この先生のクセ": {"正しかった側の回数": kuse["正しかった側"], "戻された組": kuse["戻された"][-5:]}}, ensure_ascii=False)
    out, rec = ask(sysm, us, "板書と声の判断")
    m = re.search(r"\{.*\}", out or "", re.S)
    try: j = json.loads(m.group(0)); jud = j["判断"]; why = j.get("理由", "")
    except Exception: return {"判断": "決められない", "正しい式": None, "理由": "AIの答えが読めなかった", "方法": "AI", "手がかり": clue}
    if jud not in ("声が正しい", "板書が正しい", "どちらも正しい", "決められない"): jud = "決められない"
    return {"判断": jud, "正しい式": v if jud == "声が正しい" else (b if jud == "板書が正しい" else None), "理由": why, "方法": "AI", "手がかり": clue}

def naoshi_all(lid, voice_lines, board_items, window=10.0, ask=None, save=True):
    """tsukiawase の「両方はっきり違う」を hantei で判断して直す。直した所に「AIが直した」印・元の声と元の板書・理由を残す（消さない）。
    直し方：声が正しい→板書の読み取りを声の式に／板書が正しい→声の表示を板書の式に。戻り：記録のリスト（先生の画面に並べる物）"""
    recs = []; items = sorted(board_items, key=lambda x: x["t"]); vmap = {v["行ID"]: v for v in voice_lines}; kuse = kuse_load(lid)
    for r in tsukiawase(voice_lines, board_items, window):
        if r["結果"] != "両方はっきり違う": continue
        tb = r.get("板書t"); prev = next((x["text"] for x in reversed(items) if x["t"] < tb - 0.5 and x["text"] != r["板書の式"]), None); nxt = next((x["text"] for x in items if x["t"] > tb + 0.5 and x["text"] != r["板書の式"]), None)
        t0 = vmap[r["行ID"]]["t"]; around = [f'{v["行ID"]} {v["text"]}' for v in sorted(voice_lines, key=lambda v: v["t"]) if v["行ID"] != r["行ID"] and abs(v["t"] - t0) <= 30][:6]
        h = hantei(lid, vmap[r["行ID"]]["text"], r["声の式"], r["板書の式"], prev, nxt, ask, around)
        rec = {"id": f"{lid}/{r['行ID']}/N{len(recs) + 1}", "授業": lid, "行ID": r["行ID"], "元の声": vmap[r["行ID"]]["text"], "元の声の式": r["声の式"], "元の板書の式": r["板書の式"], "線ID": r.get("線ID"),
               "判断": h["判断"], "理由": h["理由"], "方法": h["方法"], "手がかり": h["手がかり"], "作った日時": datetime.datetime.now().isoformat(timespec="seconds")}
        if h["判断"] in ("声が正しい", "板書が正しい"):
            rec.update(状態="AIが直した", 直した側="板書" if h["判断"] == "声が正しい" else "声", 直した後の式=h["正しい式"])
            kuse["直した"].append({"id": rec["id"], "判断": h["判断"], "声": r["声の式"], "板書": r["板書の式"]})
        else: rec.update(状態="直さなかった", 直した側=None, 直した後の式=None)
        recs.append(rec)
    if save and recs:
        kuse_save(lid, kuse)
        p = os.path.join(bunrui.ldir(lid), "naoshi_ai.json"); old = json.load(open(p, encoding="utf-8")) if os.path.exists(p) else []
        json.dump(old + recs, open(p, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    return recs

def naoshi_list(lid):
    """先生の画面に並べる「AIが直した所」（印つき・元と理由つき）。1タップで戻す＝modosu"""
    p = os.path.join(bunrui.ldir(lid), "naoshi_ai.json")
    return [r for r in (json.load(open(p, encoding="utf-8")) if os.path.exists(p) else []) if r["状態"] == "AIが直した"]

def modosu(lid, naoshi_id, by="先生"):
    """先生が1タップで戻す：元の声・元の板書に戻し、状態を『先生が戻した』にして、判断をクセ帳に入れる（次からのAIの手がかり）"""
    p = os.path.join(bunrui.ldir(lid), "naoshi_ai.json"); recs = json.load(open(p, encoding="utf-8")); hit = None
    for r in recs:
        if r["id"] == naoshi_id and r["状態"] == "AIが直した": hit = r
    if not hit: return None
    hit.update(状態="先生が戻した", 戻した人=by, 戻した日時=datetime.datetime.now().isoformat(timespec="seconds"))
    json.dump(recs, open(p, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    k = kuse_load(lid); wrong_side = "声" if hit["判断"] == "板書が正しい" else "板書"
    k["戻された"].append({"声の式": hit["元の声の式"], "板書の式": hit["元の板書の式"], "AIの判断": hit["判断"], "先生の答え": "元のまま（AIの判断は違った）", "at": hit["戻した日時"]})
    k["正しかった側"]["板書" if hit["判断"] == "声が正しい" else "声"] += 1          # AIが「声が正しい」とした判断を先生が覆した＝板書が正しかった、の記録
    kuse_save(lid, k)
    return hit
