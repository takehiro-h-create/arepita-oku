#!/usr/bin/env python3
"""授業の切り分け（作り直し）：3段のカード＋種類＋一歩カード＋カードの裏（cards_ura.json）＋引く関数。

3段：場面（大）→ 説明のかたまり（中）→ 一歩（小）。
種類（かたまり）7つ：根本の考え／解き方の手順／記号・言葉の意味／計算の一歩／注意・つまずき／問題の解説／雑談・進行
  決め方＝機械の手がかり → AIが確かめる → 先生が直せる。どの手がかりで決めたかを「決め手」に残す。
一歩カード：同じ場面で板書の式が続く所を1組ずつ。2つの式の間に先生が言った言葉・操作の名前・sympyで「同じ式か」・声の区間を付ける。
カードの裏：データ/lessons/<授業ID>/cards_ura.json（AIの頭の中に置かず、こちらで持つ）。先生の直しは cards_ura_naoshi.json に別に残し、作り直しても消えない。

AIは判断を求める所にだけ使う（呼び出しは ai.ask＝claude -p）。作る・引く・sympy は機械だけ。
つなぎ込み用の関数：build_lesson / build_cards / ai_check / naoshi / hiku_shiki / hiku_shurui / hiku_zentei / hiku_kind_cards（末尾の説明）。"""
import json, os, re, sys, unicodedata, datetime, time, math

HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(HERE, "..", "データ", "lessons")
KINDS = ["根本の考え", "解き方の手順", "記号・言葉の意味", "計算の一歩", "注意・つまずき", "問題の解説", "雑談・進行"]
PRIO = ["注意・つまずき", "問題の解説", "記号・言葉の意味", "計算の一歩", "解き方の手順", "根本の考え", "雑談・進行"]   # 同点のときの優先

# ── 式を読む（sympy）────────────────────────────────────────────
import sympy
from sympy.parsing.sympy_parser import parse_expr, standard_transformations, implicit_multiplication_application
_TR = standard_transformations + (implicit_multiplication_application,)
_LD = {c: sympy.Symbol(c) for c in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ"}
_OK = re.compile(r"^[0-9A-Za-z+\-*/().=]+$")

def norm_formula(s):
    """表記ゆれをそろえる：² ^2 全角 ＝ − × ÷ 空白。"""
    s = (s or "").replace("²", "**2").replace("³", "**3").replace("^", "**")
    s = unicodedata.normalize("NFKC", s)
    s = s.replace("{", "(").replace("}", ")").replace("｛", "(").replace("｝", ")").replace("−", "-").replace("－", "-").replace("ー", "-").replace("×", "*").replace("÷", "/").replace("·", "*").replace("＝", "=")
    return re.sub(r"\s+", "", s)

def _parse(t, evaluate=True):
    return parse_expr(t, transformations=_TR, evaluate=evaluate, local_dict=_LD)

def parse_eq(s, evaluate=True):
    """式なら (左, 右) を返す（＝が無ければ右=None）。式でなければ None（日本語・カンマ・不等号などは式としない）。"""
    t = norm_formula(s)
    if not t or not _OK.match(t) or not re.search(r"[A-Za-z]", t) or t.count("=") > 1: return None
    try:
        if "=" in t:
            l, r = t.split("=")
            if not l or not r: return None
            return _parse(l, evaluate), _parse(r, evaluate)
        return _parse(t, evaluate), None
    except Exception:
        return None

def canon(s):
    """形そのもののキー（表記ゆれは同じ・式の形が違えば別）。引くときの照合に使う。"""
    p = parse_eq(s, evaluate=False)
    if not p: return None
    return sympy.srepr(p[0]) + ("=" + sympy.srepr(p[1]) if p[1] is not None else "")

def canon_rhs(s):
    p = parse_eq(s, evaluate=False)
    if not p: return None
    return sympy.srepr(p[1] if p[1] is not None else p[0])

def same_expr(a, b):
    """True＝同じ式（値が同じ）／False＝違う／None＝確かめられない"""
    pa, pb = parse_eq(a), parse_eq(b)
    if not pa or not pb: return None
    try:
        if (pa[1] is None) != (pb[1] is None):                      # 片方が「y＝…」、片方が右辺だけ（板書で y＝ を省く）→ 右辺どうし
            ra = pa[1] if pa[1] is not None else pa[0]; rb = pb[1] if pb[1] is not None else pb[0]
            d = sympy.expand(ra - rb); return d == 0 or sympy.simplify(d) == 0
        if pa[1] is None: d = sympy.expand(pa[0] - pb[0]); return d == 0 or sympy.simplify(d) == 0
        if pa[0] == pb[0]:                                           # 左が同じ（y＝…）→ 右どうし
            d = sympy.expand(pa[1] - pb[1]); return d == 0 or sympy.simplify(d) == 0
        ea, eb = pa[0] - pa[1], pb[0] - pb[1]
        for e in (ea - eb, ea + eb):
            if sympy.expand(e) == 0 or sympy.simplify(e) == 0: return True
        q = sympy.simplify(ea / eb) if eb != 0 else None
        return bool(q is not None and q.is_number and q != 0)
    except Exception:
        return None

_FRE = re.compile(r"[A-Za-z0-9²³^(){}｛｝（）+\-−×÷*/＝=.．　 ]{3,}")
def extract_formulas(text):
    """文章の中から式らしい所を取り出す（生徒の質問・声の文字）。＝のある物を先に。"""
    out = []
    for m in _FRE.finditer(text):
        seg = m.group(0).strip(" 　")
        if re.search(r"[A-Za-z]", seg) and parse_eq(seg): out.append(seg)
    out.sort(key=lambda s: (0 if re.search(r"[=＝]", s) else 1, -len(s)))
    return out

# ── 手がかり（機械）────────────────────────────────────────────
CLUES = [
    ("なぜ・つまり・同じグラフ", r"なぜ|どうして|理由|つまり|ということは|だから|同じグラフ|同じ放物線|表しています|そもそも|考え方|イメージ|平行移動したもの|平行移動したグラフ|基本の", "根本の考え", 2),
    ("手順の言葉", r"手順|まず|次に|最後に|やり方|順番に|その方法が|方法です|読む方法|直す方法", "解き方の手順", 2),
    ("〜といいます・名前をつける", r"といいます|と呼び|と名前|名前をつけ|のことです|という意味|の意味|と読みます|記号", "記号・言葉の意味", 3),
    ("足し引きの計算", r"(プラス|マイナス|かける|たす|ひく|引く|足す|足して|引いて)\s*[0-9０-９]|[0-9０-９]\s*(かける|で、)", "計算の一歩", 2),
    ("間違えやすい・惜しい", r"間違え|ミス|注意|気をつけ|忘れ|惜しい|違います|うっかり|ひっかけ|ありません", "注意・つまずき", 3),
    ("例・問題の言葉", r"^例\s*[0-9０-９]|^では例|問\s*[0-9０-９]|番は|練習問題|問題集", "問題の解説", 2),
    ("授業の進行", r"始めます|時間です|宿題|今日はここまで|おつかれ|ノート|目標|今日は|順番は|質問はありますか|いいですか|ページ", "雑談・進行", 2),
]
_CLUE_RE = [(n, re.compile(p), k, w) for n, p, k, w in CLUES]

GLOSS = ["頂点の形", "一般形", "頂点", "軸", "平方完成", "二乗", "展開", "移項", "判別式", "解の公式", "最大値", "最小値", "放物線", "下に凸", "上に凸", "平行移動",
         "係数", "定数", "式変形", "因数分解", "代入", "範囲", "グラフ", "符号", "x軸", "y軸", "a の符号", "原点"]

OPS = [("平方完成", r"平方完成|二乗の形に直|二乗の形にし|二乗の形に|二乗に直|二乗を完成"), ("符号を逆にして読む", r"符号を逆"), ("まとめる", r"まとめ|くくり|外に.{0,6}出し"),
       ("移項", r"移項|右に持っていく|左に持っていく|移し"), ("展開", r"展開(して|し|する|します|すると|しま)"), ("因数分解", r"因数分解"), ("代入", r"代入"),
       ("割る", r"で割る|で割って"), ("計算", r"プラス|マイナス|かける|足し|引い|たす|ひく|になります|で、")]

def _rhs_struct(s):
    p = parse_eq(s, evaluate=False)
    return None if not p else (p[1] if p[1] is not None else p[0])

def _sq(e): return any(isinstance(n, sympy.Pow) and n.exp == 2 and isinstance(n.base, sympy.Add) and n.base.free_symbols for n in sympy.preorder_traversal(e))
def _grp(e): return sum(1 for n in sympy.preorder_traversal(e) if isinstance(n, sympy.Mul) and any(isinstance(f, sympy.Add) for f in n.args))
def _nums(e):
    def walk(n):
        if n.is_Number: return 1
        if isinstance(n, sympy.Pow): return walk(n.base)                  # 指数の2は数えない
        return sum(walk(x) for x in n.args)
    return walk(e)

def op_name(words, a, b):
    """操作の名前（まとめる／平方完成／展開／分配／足して引く／移項／符号を逆にして読む／計算／式変形）。
    式の形（sympyで調べた構造）で決まる物を先に、決まらなければ先生の言葉の手がかり、それも無ければ項の数。"""
    t = "".join(words); ra, rb = _rhs_struct(a), _rhs_struct(b); st = None
    if ra is not None and rb is not None:
        sa, sb = _sq(ra), _sq(rb); ga, gb = _grp(ra), _grp(rb)
        if sb and not sa: st = ("平方完成", "式の形：二乗のかっこ（x−p)²が現れた")
        elif sa and not sb: st = ("展開", "式の形：二乗のかっこが無くなった")
        elif sa and sb and ga > gb: st = ("分配（外の数を中にかける）", "式の形：かっこの外の数が中に入った")
        elif not sa and not sb and gb > ga: st = ("まとめる", "式の形：かっこでくくった")
        elif not sa and not sb and gb < ga: st = ("展開", "式の形：かっこが外れた")
    if st: return st
    for n, p in OPS:
        if re.search(p, t): return n, f"先生の言葉（{n}）"
    if ra is not None and rb is not None:
        na, nb = _nums(ra), _nums(rb)
        if nb > na: return "足して引く", "式の形：同じ数を足して引いた（数が増えた）"
        if nb < na: return "計算", "式の形：数が減った"
    return "式変形", "手がかりなし"

# ── 小物 ────────────────────────────────────────────
def mmss(t): return f"{int(t)//60}:{int(t)%60:02d}"
def _load(p, default=None):
    try: return json.load(open(p, encoding="utf-8"))
    except Exception: return default
def ldir(lid): return os.path.join(DATA, lid)

def _material_pages():
    d = _load(os.path.join(HERE, "..", "データ", "教材索引.json"), [])
    out = {}
    for x in d:
        out.setdefault(x["scene_id"], []).append({"教材": x.get("教材"), "page": x.get("page"), "問題": x.get("問題")})
    return out

def terms_in(text):
    t = unicodedata.normalize("NFKC", text)
    return [g for g in GLOSS if unicodedata.normalize("NFKC", g) in t]

# ── 場面 → 3段のカード ────────────────────────────────────────
def _scene_items(sc, lines):
    """場面の板書を、時刻つきの列にする。台本の板書(行に付く) → 線の記録(strokes) → 声の中の式、の順に使える物を使う。"""
    items = []
    for ln in lines:
        for b in ln.get("板書", []):
            items.append({"t": ln["t"], "t_end": None, "種類": b.get("する", "書く"), "式": b.get("中身", ""), "前": b.get("前"), "後": b.get("後"), "場所": b.get("場所"), "行ID": ln["行ID"], "出どころ": "板書（台本）"})
    for e in sc.get("_strokes", []):
        items.append({"t": e["t"], "t_end": e.get("t_end"), "種類": "書く", "式": e.get("text", ""), "前": None, "後": None, "場所": None, "線ID": e.get("id"), "行ID": None, "出どころ": e.get("出どころ", "板書（線）"), "線ID": e.get("線ID")})
    if not items:                                                   # 板書が無い（声だけ）→ 先生の言葉に出てきた式を、書いた物として拾う（弱い）
        for ln in lines:
            if ln.get("who", "先生") != "先生": continue
            for f in extract_formulas(ln["text"]):
                if "=" in norm_formula(f): items.append({"t": ln["t"], "t_end": None, "種類": "書く", "式": f, "前": None, "後": None, "場所": None, "行ID": ln["行ID"], "出どころ": "声の中の式"})
    items.sort(key=lambda i: i["t"])
    return items

def _line_end(lines, k, sc):
    return lines[k + 1]["t"] if k + 1 < len(lines) else sc["t_end"]

def build_cards(d, scenes=None, marks=None, board_events=None, tsumazuki=None, material=None, lesson_id=None):
    """台本d（データ担当チームの形 または jugyo_koe.to_script の形）から3段のカードを作る。ファイルは触らない。
    board_events＝授業中の線の記録の events（type=stroke, layer=board, text, t, t_end）があれば、板書として使う。"""
    import kiru
    lid = lesson_id or d.get("lesson_id") or d.get("id")
    scenes = scenes or kiru.kiru(d)
    marks = marks or {}; material = material or {}
    byline = {l["行ID"]: l for l in d["行"]}
    tsu = {x["行ID"]: x for x in (tsumazuki if tsumazuki is not None else d.get("つまずき", [])) if x.get("行ID")}
    strokes = [e for e in (board_events or []) if e.get("type") == "stroke" and e.get("layer") == "board" and e.get("text")]
    cards = []
    gl = []                                                           # 授業ぜんぶの行（場面をまたいで言葉を集めるため）
    for sc0 in scenes:
        for l0 in sc0["lines"]: gl.append(dict(l0, sid=sc0["scene_id"], 板書=byline.get(l0["行ID"], {}).get("板書", [])))
    naosu_mae = {canon(b.get("前")) for l in d["行"] for b in l.get("板書", []) if b.get("する") == "直す" and b.get("前") and canon(b.get("前"))}
    carry = None
    for sc in scenes:
        sid = sc["scene_id"]
        lines = [dict(l, 板書=byline.get(l["行ID"], {}).get("板書", [])) for l in sc["lines"]]
        sc2 = dict(sc, _strokes=[e for e in strokes if sc["t_start"] <= ((e["t_end"] + 5) if e.get("t_end") is not None else e["t"]) < sc["t_end"]])   # 線は「書き終わりの5秒後」の時刻で場面に入れる（先生が書いたあとに説明する）
        items = _scene_items(sc2, lines)
        # 1) 行ごとに種類の点数 ───
        scored = []
        formula_prev = False
        for k, ln in enumerate(lines):
            clue = []; score = {}
            if ln.get("who", "先生") != "先生":
                scored.append((ln, None, 0, 0, [])); continue
            def hit(name, kind, w, word):
                clue.append({"手がかり": name, "種類": kind, "重み": w, "行ID": ln["行ID"], "語": word}); score[kind] = score.get(kind, 0) + w
            for name, rx, kind, w in _CLUE_RE:
                m = rx.search(ln["text"])
                if m: hit(name, kind, w, m.group(0))
            lit = [i for i in items if i["行ID"] == ln["行ID"]] if ln.get("板書") is not None else []
            lit = [i for i in items if i.get("行ID") == ln["行ID"] or (i["t_end"] is not None and ln["t"] <= i["t"] < _line_end(lines, k, sc))]
            fo = [i for i in lit if i["種類"] == "書く" and parse_eq(i["式"]) and "=" in norm_formula(i["式"])]
            if fo:
                hit("板書に式が書かれた", "計算の一歩", 2, fo[0]["式"])
                if formula_prev: hit("板書に式が続けて書かれる", "計算の一歩", 1, fo[0]["式"])
            formula_prev = bool(fo)
            if any(i["種類"] == "直す" for i in lit): hit("板書を直した", "注意・つまずき", 3, "直す")
            if ln["行ID"] in tsu: hit("つまずきの表にある行", "注意・つまずき", 3, tsu[ln["行ID"]].get("中身", "")[:20])
            if ln.get("指す") and (ln["指す"] or {}).get("問題"): hit("教材の問題を指している", "問題の解説", 3, str(ln["指す"].get("問題")))
            if "決まり文句" in (ln.get("印") or []): hit("決まり文句（くり返す言い回し）", "解き方の手順", 2, "決まり文句")
            if score:
                order = sorted(score.items(), key=lambda kv: (-kv[1], PRIO.index(kv[0])))
                top, second = order[0][1], (order[1][1] if len(order) > 1 else 0)
                scored.append((ln, order[0][0], top, top - second, clue))
            else:
                scored.append((ln, None, 0, 0, []))
        # 2) 同じ種類が続く行を1つのかたまりに（手がかりの無い行・生徒の行は直前に付く）───
        chunks = []
        for ln, kind, top, margin, clue in scored:
            if kind is None:
                if chunks: chunks[-1]["lines"].append(ln)
                else: chunks.append({"種類": None, "lines": [ln], "clue": [], "margins": [], "tops": []})
                continue
            if chunks and chunks[-1]["種類"] in (None, kind):
                c = chunks[-1]; c["種類"] = kind
            else:
                c = {"種類": kind, "lines": [], "clue": [], "margins": [], "tops": []}; chunks.append(c)
            c["lines"].append(ln); c["clue"] += clue; c["margins"].append(margin); c["tops"].append(top)
        for c in chunks:
            if c["種類"] is None: c["種類"] = "雑談・進行"; c["見立て"] = "手がかりなし"
        # 3) カードにする ───
        mk = marks.get("場面印", {}).get(sid); dan = (marks.get("段") or {}).get(sid)
        stamp = {"授業印": marks.get("授業印"), "場面印": mk, "段": dan, "有効": mk or marks.get("授業印") or "なし"}
        mats = material.get(sid) or ([{"教材": (ln.get("指す") or {}).get("教材"), "page": None, "問題": (ln.get("指す") or {}).get("問題")} for ln in lines if ln.get("指す")] or [])
        scene_card = {"id": sid, "段": "大", "親": None, "種類": None, "決め手": [], "時刻": {"始め": sc["t_start"], "終め": sc["t_end"], "終わり": sc["t_end"]},
                      "見出し": sc.get("見出し"), "先生の行": [], "板書の式": [i["式"] for i in items if i["種類"] == "書く"], "操作": None, "教材": mats, "使っている言葉と記号": terms_in(" ".join(l["text"] for l in lines)),
                      "前提": [], "印": stamp, "作った方法": "機械", "子": [], "授業": lid}
        scene_card.pop("時刻"); scene_card["時刻"] = {"始め": sc["t_start"], "終わり": sc["t_end"]}
        cards.append(scene_card)
        chunk_cards = []
        for n, c in enumerate(chunks, 1):
            cid = f"{sid}/C{n}"; ls = c["lines"]; t0 = ls[0]["t"]
            last = lines.index(ls[-1]) if ls[-1] in lines else len(lines) - 1; t1 = _line_end(lines, last, sc)
            weak = (not c["margins"]) or min(c["margins"]) < 2 or max(c["tops"] or [0]) < 2
            cc = {"id": cid, "段": "中", "親": sid, "種類": c["種類"], "決め手": c["clue"], "時刻": {"始め": t0, "終わり": t1}, "声の区間": {"始め": t0, "終わり": t1},
                  "先生の行": [{"行ID": l["行ID"], "t": l["t"], "who": l.get("who", "先生"), "原文": l["text"], "原文_聞いたまま": l.get("text_raw"), "表示": l.get("表示")} for l in ls],
                  "板書の式": [i["式"] for i in items if i["種類"] == "書く" and ((i.get("行ID") in {l["行ID"] for l in ls}) or (i["行ID"] is None and t0 <= i["t"] < t1))],
                  "操作": None, "教材": [m for m in mats if m.get("問題") is not None and any((l.get("指す") or {}).get("問題") == m.get("問題") for l in ls)] or [],
                  "使っている言葉と記号": terms_in(" ".join(l["text"] for l in ls) + " " + " ".join(i["式"] for i in items)), "前提": [], "印": stamp,
                  "作った方法": "機械" if not weak else "機械（自信なし）", "子": [], "授業": lid}
            if c.get("見立て"): cc["決め手"] = [{"手がかり": "手がかりなし（既定）", "種類": "雑談・進行", "重み": 0, "行ID": ls[0]["行ID"], "語": ""}]
            cards.append(cc); chunk_cards.append((cc, {l["行ID"] for l in ls}, t0, t1)); scene_card["子"].append(cid)
        # 4) 一歩カード：板書の式が続く所を1組ずつ ───
        seq = [i for i in items if i["種類"] == "書く" and parse_eq(i["式"])]
        own_last = seq[-1] if seq else None
        if carry is not None and seq and parse_eq(seq[0]["式"])[1] is None: seq = [carry] + seq     # 前の場面の式から続く（y＝ を省いた板書）
        pairs = []
        for a, b in zip(seq, seq[1:]):
            if canon(a["式"]) == canon(b["式"]): continue                 # 同じ式を書き直しただけ
            pairs.append(("書く", a, b))
        for i in items:
            if i["種類"] == "直す": pairs.append(("直す", {"式": i.get("前") or "", "t": i["t"], "t_end": i["t_end"], "行ID": i.get("行ID"), "場所": i.get("場所")}, dict(i, 式=i.get("後") or i["式"])))
        pairs.sort(key=lambda p: p[2]["t"])
        for p_kind, a, b in pairs:
            SL = 5   # 線の記録は「書き終わりの5秒後まで」を、その式を説明する言葉の窓とみなす（仮の置き方・本物の記録で調整）
            a_t = a["t_end"] + SL if a.get("t_end") else a["t"]; b_t = b["t_end"] + SL if b.get("t_end") else b["t"]
            words = [(l, k) for k, l in enumerate(lines) if a_t < l["t"] <= b_t]
            if a.get("行ID") and a.get("行ID") not in {l["行ID"] for l in lines} or (words == [] and carry is not None and a is carry):
                words = [(l, None) for l in gl if a_t < l["t"] <= b_t]
            if p_kind == "直す" and not words: words = [(l, k) for k, l in enumerate(lines) if b.get("行ID") == l["行ID"]]
            if not words:
                scene_card.setdefault("一歩にしなかった式の組", []).append({"前": a["式"], "後": b["式"], "理由": "間に先生の言葉が無い"}); continue
            wl = [l for l, _ in words]; ws = [l["text"] for l in wl]
            ok = same_expr(a["式"], b["式"])
            wrong_then_fixed = (p_kind == "書く" and ok is False and canon(b["式"]) in naosu_mae)
            if p_kind == "書く" and ok is not True and not wrong_then_fixed:                  # 別の式（新しい例の書き出し）や確かめられない物は「一歩」にしない（理由を場面カードに残す）
                scene_card.setdefault("一歩にしなかった式の組", []).append({"前": a["式"], "後": b["式"], "理由": "別の式（新しい例の書き出し）" if ok is False else "sympyで確かめられない"}); continue
            op, why = op_name(ws, a["式"], b["式"])
            if p_kind == "直す":
                tsu_h = tsu.get(b.get("行ID") or wl[-1]["行ID"])
                op, why = ("直す", "板書を「直す」"); naoshi_info = {"間違いから直した": True, "つまずき": tsu_h}
            else: naoshi_info = {"間違いから直した": False}
            t0 = wl[0]["t"]; gi = [x["行ID"] for x in gl].index(wl[-1]["行ID"]); t1 = gl[gi + 1]["t"] if gi + 1 < len(gl) else sc["t_end"]
            owner = None
            for cc, ids, c0, c1 in chunk_cards:
                if wl[-1]["行ID"] in ids: owner = cc; break
            if owner is None: owner = chunk_cards[-1][0] if chunk_cards else scene_card
            m = len([c for c in cards if c["親"] == owner["id"]]) + 1
            kid = f"{owner['id']}/K{m}"
            step = {"id": kid, "段": "小", "親": owner["id"], "種類": "計算の一歩", "決め手": [{"手がかり": "板書の式が続く（前の式→後の式）", "種類": "計算の一歩", "重み": 2, "行ID": b.get("行ID"), "語": ""}],
                    "時刻": {"始め": t0, "終わり": t1}, "声の区間": {"始め": t0, "終わり": t1},
                    "先生の行": [{"行ID": l["行ID"], "t": l["t"], "who": l.get("who", "先生"), "原文": l["text"], "原文_聞いたまま": l.get("text_raw"), "表示": l.get("表示")} for l in wl],
                    "板書": {"前": {"式": a["式"], "場所": a.get("場所"), "行ID": a.get("行ID"), "線ID": a.get("線ID"), "t": a["t"]}, "後": {"式": b["式"], "場所": b.get("場所"), "行ID": b.get("行ID"), "線ID": b.get("線ID"), "t": b["t"]}, "出どころ": b.get("出どころ")},
                    "操作": op, "操作の決め手": why,
                    "確認": {"sympy": ("同じ式" if ok else ("違う式（あとで先生が直した）" if wrong_then_fixed else "違う式（直しの前後）" if p_kind == "直す" and ok is False else ("式でない" if ok is None else "違う式"))), "前後の式": [a["式"], b["式"]]},
                    "間違いから直した": naoshi_info.get("間違いから直した", False), "つまずき": naoshi_info.get("つまずき"),
                    "教材": owner.get("教材", []), "使っている言葉と記号": terms_in(" ".join(ws) + " " + a["式"] + " " + b["式"]), "前提": [], "印": stamp, "作った方法": "機械", "授業": lid}
            cards.append(step); owner["子"].append(kid)
            if owner["操作"] is None: owner["操作"] = op
        carry = own_last or carry
    # 5) 前提（知っていないと分からない別のカード）───
    _fill_prereq(cards)
    return cards

def _fill_prereq(cards, extra=None):
    """前提＝使っている言葉の『意味カード』（同じ授業）＋同じかたまりの直前の一歩。別の授業の意味カードは索引(registry)で引く。"""
    defs = {}
    for c in cards:
        if c["段"] == "中" and c["種類"] == "記号・言葉の意味":
            for t in c["使っている言葉と記号"]:
                defs.setdefault(t, []).append(c["id"])
    steps_by_parent = {}
    for c in cards:
        if c["段"] == "小": steps_by_parent.setdefault(c["親"], []).append(c)
    for c in cards:
        pre = []
        if c["段"] in ("中", "小"):
            for t in c["使っている言葉と記号"]:
                for cid in defs.get(t, []):
                    if cid != c["id"] and cid not in pre and not c["id"].startswith(cid + "/"): pre.append(cid)
        if c["段"] == "小":
            sib = steps_by_parent.get(c["親"], []); i = sib.index(c)
            if i > 0: pre.insert(0, sib[i - 1]["id"])
        c["前提"] = pre[:6]

# ── AIが確かめる（かたまりの種類）───────────────────────────────
def ai_check(cards, lid="", ask=None, label="bunrui種類"):
    """かたまり（中）の種類を、機械の手がかりを見せてAIに確かめさせる。
    機械が自信ありでAIと割れたら、機械のまま＋『AIと割れた（先生が確認）』を付ける。機械が自信なしならAIの答えを採る。
    ask(system, user, label) -> (文字列, 記録)。省略すると ai.ask(claude -p)。失敗しても機械の結果は変えない。"""
    import ai
    ask = ask or (lambda s, u, l: ai.ask(s, u, l))
    try: os.makedirs(ai.SCRATCH, exist_ok=True)
    except Exception: pass
    chunks = [c for c in cards if c["段"] == "中"]
    if not chunks: return {"呼び出し": 0}
    sysm = ("あなたは数学の授業の書き起こしを分類する。かたまりごとに、次の7つのどれかを選ぶ：" + "／".join(KINDS) +
            "。意味：根本の考え＝なぜそうなるか・全体の見方／解き方の手順＝まず〜次に〜の順／記号・言葉の意味＝名前や記号が何かの説明／計算の一歩＝式を1つ変形する／"
            "注意・つまずき＝間違えやすい・直した／問題の解説＝教材の問題や例題を解く／雑談・進行＝授業の進め方・挨拶・宿題。"
            "書いてある言葉だけを根拠にし、機械の案が正しければ同じ種類を返す。出力は JSON の配列だけ：[{\"id\":..,\"種類\":..,\"理由\":\"20字以内\"}]")
    body = []
    for c in chunks:
        body.append({"id": c["id"], "機械の案": c["種類"], "機械の手がかり": [x["手がかり"] for x in c["決め手"]][:5],
                     "先生の言葉": [f'{l["行ID"]} {l["原文"]}' for l in c["先生の行"]][:8], "板書の式": c["板書の式"][:5]})
    out, rec = ask(sysm, json.dumps(body, ensure_ascii=False), label)
    m = re.search(r"\[.*\]", out or "", re.S)
    try: res = {x["id"]: x for x in json.loads(m.group(0))}
    except Exception: return {"呼び出し": 1, "失敗": (out or "")[:200]}
    st = {"呼び出し": 1, "確かめた": 0, "同じ": 0, "AIで直した": 0, "割れた(機械のまま)": 0}
    for c in chunks:
        r = res.get(c["id"])
        if not r or r.get("種類") not in KINDS: continue
        st["確かめた"] += 1; weak = c["作った方法"].startswith("機械（自信なし")
        c["AIの確認"] = {"種類": r["種類"], "理由": r.get("理由", "")}
        if r["種類"] == c["種類"]:
            st["同じ"] += 1; c["作った方法"] = "機械＋AIが確認"
        elif weak:
            c["機械の案"] = c["種類"]; c["種類"] = r["種類"]; c["作った方法"] = "AI"; st["AIで直した"] += 1
        else:
            c["作った方法"] = "機械（AIと割れた・先生が確認）"; st["割れた(機械のまま)"] += 1
    return st

# ── 先生が直す ────────────────────────────────────────────
def _naoshi_path(lid): return os.path.join(ldir(lid), "cards_ura_naoshi.json")
def naoshi(lesson_id, card_id, shurui=None, sousa=None, by="先生"):
    """先生がカードを直す。種類（かたまり）か操作の名前（一歩）。作り直しても消えない（cards_ura_naoshi.json）。"""
    if shurui is not None and shurui not in KINDS: raise ValueError("種類は " + "／".join(KINDS))
    d = _load(_naoshi_path(lesson_id), {}) or {}
    e = d.setdefault(card_id, {})
    if shurui is not None: e["種類"] = shurui
    if sousa is not None: e["操作"] = sousa
    e["by"] = by; e["at"] = datetime.datetime.now().isoformat(timespec="seconds")
    json.dump(d, open(_naoshi_path(lesson_id), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    _REG.pop(lesson_id, None)
    return e

def _apply_naoshi(lid, cards):
    d = _load(_naoshi_path(lid), {}) or {}
    for c in cards:
        e = d.get(c["id"])
        if not e: continue
        if "種類" in e and e["種類"] != c["種類"]: c["機械の案"] = c.get("機械の案") or c["種類"]; c["種類"] = e["種類"]
        if "操作" in e: c["操作"] = e["操作"]
        c["作った方法"] = "先生が直した"
    return cards

# ── 授業を作る・読む ────────────────────────────────────────
def build_lesson(lid, ai_kakunin=False, ask=None, save=True, board_events=None):
    """データ/lessons/<lid>/lesson.json から cards_ura.json を作る（本番の授業ファイルは読むだけ）。"""
    import kiru
    d = _load(os.path.join(ldir(lid), "lesson.json"))
    marks = _load(os.path.join(ldir(lid), "marks.json"), {}) or {}
    cards = build_cards(d, kiru.kiru(d), marks, board_events, material=_material_pages(), lesson_id=lid)
    st = None
    if ai_kakunin: st = ai_check(cards, lid, ask)
    _apply_naoshi(lid, cards)
    out = {"版": 1, "lesson_id": lid, "作った日時": datetime.datetime.now().isoformat(timespec="seconds"), "AIの確認": st, "集計": stats_of(cards), "cards": cards}
    if save: json.dump(out, open(os.path.join(ldir(lid), "cards_ura.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    return out

def stats_of(cards):
    st = [c for c in cards if c["段"] == "小"]; ch = [c for c in cards if c["段"] == "中"]
    kinds = {}
    for c in ch: kinds[c["種類"]] = kinds.get(c["種類"], 0) + 1
    meth = {}
    for c in ch: meth[c["作った方法"]] = meth.get(c["作った方法"], 0) + 1
    return {"場面": len([c for c in cards if c["段"] == "大"]), "かたまり": len(ch), "一歩": len(st), "操作の名前が付いた一歩": len([c for c in st if c["操作"] and c["操作"] != "式変形"]),
            "sympyで同じ式と確かめた一歩": len([c for c in st if c["確認"]["sympy"] == "同じ式"]), "間違いから直した一歩": len([c for c in st if c["間違いから直した"]]),
            "種類ごとのかたまり": kinds, "かたまりの作った方法": meth}

_REG = {}
def load(lid):
    p = os.path.join(ldir(lid), "cards_ura.json")
    try: mt = os.path.getmtime(p)
    except OSError: return None
    pn = _naoshi_path(lid); mn = os.path.getmtime(pn) if os.path.exists(pn) else 0
    e = _REG.get(lid)
    if not e or e[0] != (mt, mn):
        d = _load(p); d["cards"] = _apply_naoshi(lid, d["cards"]); d["_byid"] = {c["id"]: c for c in d["cards"]}
        _REG[lid] = e = ((mt, mn), d)
    return e[1]

def all_lessons():
    return [x for x in sorted(os.listdir(DATA)) if os.path.exists(os.path.join(DATA, x, "cards_ura.json")) and not x.startswith("L-TEST")]

def _eff(c, lid):
    """お手本の優先：『使わない』は引かない／お手本＞なし。marks.json はいつも読み直す（先生が変えたらすぐ効く）。"""
    mk = _load(os.path.join(ldir(lid), "marks.json"), {}) or {}
    sid = c["id"].split("/")[0]
    v = (mk.get("場面印") or {}).get(sid) or mk.get("授業印") or "なし"
    return v

def _rank(c, lid, base):
    v = _eff(c, lid)
    if v == "使わない": return None
    return base + (10 if v == "お手本" else 0)

# ── 引く：式で ────────────────────────────────────────────
def hiku_shiki(text, lessons=None, limit=5):
    """生徒が打った式・板書の式 → その一歩カードと、先生が間にいった一言。
    表記ゆれ（² ^2 全角 空白 y＝の有無）は sympy の読み取りで吸収。『後の式』に当たれば『なんでこうなる』の答え、『前の式』なら『ここからどうする』。
    戻り：[{一致, 点, カード(一歩), 先生の一言:[{行ID,t,原文}], 声の区間, 授業, 場面, 前, 後, 操作, 確認}] 点の高い順。"""
    qs = extract_formulas(text) or ([text] if parse_eq(text) else [])
    hits = []
    for lid in (lessons or all_lessons()):
        d = load(lid)
        if not d: continue
        for c in d["cards"]:
            if c["段"] != "小": continue
            for q in qs:
                for role in ("後", "前"):
                    f = c["板書"][role]["式"]
                    sc = None
                    if canon(f) and canon(q) == canon(f): sc = 100 if role == "後" else 90; how = f"{role}の式と一致"
                    elif canon_rhs(f) and canon_rhs(q) == canon_rhs(f): sc = 80 if role == "後" else 70; how = f"{role}の式の右辺と一致"
                    if sc: hits.append((sc, how, role, c, lid, q)); break
    if not hits:                                                  # 見つからないとき：値が同じ式（別の書き方）を探す
        for lid in (lessons or all_lessons()):
            d = load(lid)
            for c in (d["cards"] if d else []):
                if c["段"] != "小": continue
                for q in qs:
                    if same_expr(q, c["板書"]["後"]["式"]): hits.append((40, "値が同じ（別の書き方）", "後", c, lid, q))
    out = []; seen = set()
    for sc, how, role, c, lid, q in hits:
        r = _rank(c, lid, sc)
        if r is None or c["id"] in seen: continue
        seen.add(c["id"])
        out.append({"一致": how, "点": r, "カード": c["id"], "先生の一言": [{"行ID": l["行ID"], "t": l["t"], "原文": l["原文"], "表示": l.get("表示") or l["原文"]} for l in c["先生の行"]], "声の区間": c["声の区間"], "授業": lid,
                    "場面": c["id"].split("/")[0], "前": c["板書"]["前"]["式"], "後": c["板書"]["後"]["式"], "操作": c["操作"], "確認": c["確認"]["sympy"], "間違いから直した": c["間違いから直した"]})
    out.sort(key=lambda x: -x["点"])
    return out[:limit]

# ── 引く：種類で ────────────────────────────────────────────
ASK_KINDS = [
    ("記号・言葉の意味", r"って何|ってなに|とは|の意味|ってどういう|って何ですか|読み方|何のこと|どういう意味|記号"),
    ("根本の考え", r"なんで|なぜ|どうして|そもそも|理由|何のために|どういうこと|考え方"),
    ("注意・つまずき", r"間違え|ミス|注意|気をつけ|うっかり|ひっかけ|よくやる|忘れ"),
    ("問題の解説", r"p\.?\s*\d+|ページ|問\s*\d+|の問題|練習問題|例\s*\d+"),
    ("解き方の手順", r"どう解|どうやっ|やり方|手順|解き方|方法|どうする|どうすれば|求め方|出し方"),
    ("計算の一歩", r"計算|変形|展開|移項|なんでこの式|この式"),
]
def hiku_shurui(question):
    """質問の言い方から、どの種類のカードを先に見るかを決める。式が入っていれば計算の一歩が先。
    戻り：{"順":[種類…], "手がかり":[{種類,語}], "式あり":bool}"""
    t = question; clue = []; order = []
    for k, rx in ASK_KINDS:
        m = re.search(rx, t)
        if m: clue.append({"種類": k, "語": m.group(0)}); order.append(k)
    has_formula = bool(extract_formulas(t))
    if has_formula:
        order = ["計算の一歩"] + [k for k in order if k != "計算の一歩"]; clue.insert(0, {"種類": "計算の一歩", "語": "質問に式がある"})
    for k in ("解き方の手順", "根本の考え"):
        if k not in order: order.append(k)
    if not clue: clue = [{"種類": "解き方の手順", "語": "手がかりなし（既定）"}]
    return {"順": order, "手がかり": clue, "式あり": has_formula}

def hiku_kind_cards(question, lessons=None, limit=5):
    """種類の順に、かたまりのカードを引く（お手本が先・使わないは引かない・質問と言葉が重なる物が先）。"""
    o = hiku_shurui(question); qterms = set(terms_in(question)); qbi = {question[i:i + 2] for i in range(len(question) - 1)}
    res = []
    for lid in (lessons or all_lessons()):
        d = load(lid)
        if not d: continue
        for c in d["cards"]:
            if c["段"] != "中" or c["種類"] not in o["順"]: continue
            txt = "".join(l["原文"] for l in c["先生の行"]); ov = len(qterms & set(c["使っている言葉と記号"])) * 3 + len({txt[i:i + 2] for i in range(len(txt) - 1)} & qbi) / 4
            base = (len(o["順"]) - o["順"].index(c["種類"])) * 10 + ov
            r = _rank(c, lid, base)
            if r is None: continue
            res.append((r, c, lid))
    res.sort(key=lambda x: -x[0])
    return {"種類の順": o["順"], "手がかり": o["手がかり"], "カード": [{"カード": c["id"], "種類": c["種類"], "授業": lid, "点": round(r, 1), "声の区間": c["声の区間"], "先生の一言": [x["原文"] for x in c["先生の行"]][:4]} for r, c, lid in res[:limit]]}

# ── 引く：前提で（一段戻る）────────────────────────────────
def hiku_zentei(card_id, lessons=None):
    """そのカードの『知っていないと分からない別のカード』。一段戻るときに使う。
    同じ授業の前提に加えて、用語の意味カードを、全部の授業（お手本が先）から探す。"""
    lid = None; card = None
    for l in (lessons or all_lessons()):
        d = load(l)
        if d and card_id in d["_byid"]: lid = l; card = d["_byid"][card_id]; break
    if not card: return []
    out = []; seen = set()
    for pid in card["前提"]:
        pc = load(lid)["_byid"].get(pid)
        if pc: out.append((pc, lid, "同じ授業の前提")); seen.add(pid)
    for t in card["使っている言葉と記号"]:
        best = None
        for l in (lessons or all_lessons()):
            d = load(l)
            for c in (d["cards"] if d else []):
                if c["段"] == "中" and c["種類"] == "記号・言葉の意味" and t in c["使っている言葉と記号"] and c["id"] not in seen and c["id"].split("/")[0] != card_id.split("/")[0]:
                    r = _rank(c, l, 1)
                    if r is not None and (best is None or r > best[0]): best = (r, c, l)
        if best: out.append((best[1], best[2], f"『{t}』の意味（別の授業）")); seen.add(best[1]["id"])
    return [{"カード": c["id"], "授業": l, "種類": c["種類"], "理由": why, "声の区間": c["声の区間"], "先生の一言": [x["原文"] for x in c["先生の行"]][:3]} for c, l, why in out]

if __name__ == "__main__":
    a = sys.argv[1:]
    if not a: print(__doc__); sys.exit()
    if a[0] == "build":
        ai_on = "--ai" in a; lids = [x for x in a[1:] if not x.startswith("--")] or [x for x in sorted(os.listdir(DATA)) if os.path.exists(os.path.join(DATA, x, "lesson.json")) and not x.startswith("L-TEST")]
        for lid in lids:
            r = build_lesson(lid, ai_kakunin=ai_on); print(lid, json.dumps(r["集計"], ensure_ascii=False), r["AIの確認"] or "")
    elif a[0] == "shiki": print(json.dumps(hiku_shiki(" ".join(a[1:])), ensure_ascii=False, indent=1))
    elif a[0] == "shurui": print(json.dumps(hiku_kind_cards(" ".join(a[1:])), ensure_ascii=False, indent=1))


# ── 引く：ぜんぶまとめて（生徒の言葉1つ → 先生の一言の瞬間）─────────────
_STOP = re.compile(r"なんで|なぜ|どうして|って何|ってなに|とは|ですか|ますか|でしょうか|んですか|の？|ですよね|教えて|わからない|分からない|よく|ちょっと|そもそも|どういうこと|どういう意味|する|なる|です|ます|[？?！!。、,.　 ]")
_SYM = [("²", "の二乗"), ("^2", "の二乗"), ("−", "マイナス"), ("-", "マイナス"), ("+", "プラス"), ("＋", "プラス"), ("＝", "イコール"), ("=", "イコール"), ("×", "かける"), ("(", "かっこ"), ("（", "かっこ")]
def _spoken(s):
    s = s or ""
    for a, b in _SYM: s = s.replace(a, b)
    return unicodedata.normalize("NFKC", s)
def _bigrams(s):
    s = re.sub(r"\s+", "", _STOP.sub("", _spoken(s)))
    return {s[i:i + 2] for i in range(len(s) - 1)}

_LINEIDX = {}
def _line_index():
    """全授業の先生の行：{授業,行ID,原文,t,かたまり,場面,種類}。cards_ura.json から作る。"""
    key = tuple((l, os.path.getmtime(os.path.join(ldir(l), "cards_ura.json"))) for l in all_lessons())
    if _LINEIDX.get("key") == key: return _LINEIDX["v"]
    rows = []; df = {}
    for lid in all_lessons():
        d = load(lid)
        for c in d["cards"]:
            if c["段"] != "中": continue
            for k, l in enumerate(c["先生の行"]):
                nxt = c["先生の行"][k + 1]["t"] if k + 1 < len(c["先生の行"]) else c["声の区間"]["終わり"]
                rows.append({"授業": lid, "行ID": l["行ID"], "原文": l["原文"], "who": l["who"], "t": l["t"], "声の区間": {"始め": l["t"], "終わり": nxt}, "かたまり": c["id"], "場面": c["id"].split("/")[0], "種類": c["種類"], "bg": _bigrams(l["原文"])})
    for r in rows:
        for g in r["bg"]: df[g] = df.get(g, 0) + 1
    _LINEIDX.update(key=key, v=(rows, df, len(rows)))
    return _LINEIDX["v"]

_DEF = re.compile(r"といいます|のことです|という|名前|です。|意味|方法が|イメージ")
_WHY = re.compile(r"だから|つまり|なぜ|同じ|表して|からです|ので|ため|そのまま|かかる|かける|決まり|ほど|いる")
def hiku(question, lessons=None, limit=3):
    """生徒の言葉 → 先生が言った一言の瞬間（元の言葉・声の区間・板書つき）。順位つき。
    式が入っていれば一歩カードを先に（hiku_shiki）、そのあと言葉で探す。種類（hiku_shurui）で点を足す。
    戻り：[{順,授業,場面,カード,種類,行ID,原文,声の区間,点,出どころ}]（原文と声の区間が主役。AIの言い換えは入れない）"""
    out = []; seen = set(); lessons = lessons or all_lessons()
    for h in hiku_shiki(question, lessons, limit=limit):
        d = load(h["授業"]); c = d["_byid"][h["カード"]]
        key = (h["授業"], tuple(x["行ID"] for x in h["先生の一言"]))
        if key in seen: continue
        seen.add(key)
        out.append({"授業": h["授業"], "場面": h["場面"], "カード": h["カード"], "種類": "計算の一歩", "行ID": [x["行ID"] for x in h["先生の一言"]], "原文": [x["原文"] for x in h["先生の一言"]], "表示": [x.get("表示") or x["原文"] for x in h["先生の一言"]],
                    "声の区間": h["声の区間"], "点": 1000 + h["点"], "出どころ": f"式で引いた（{h['一致']}）", "操作": h["操作"], "板書": {"前": h["前"], "後": h["後"]}})
    rows, df, n = _line_index(); q = _bigrams(question)
    T = re.sub(r"\s+", "", _STOP.sub("", _spoken(question)))                     # 質問から言い回しを除いた「言葉そのもの」（軸・標準形 など短い言葉も拾う）
    if not q and len(T) >= 1: q = {T}
    o = hiku_shurui(question); kind_rank = {k: i for i, k in enumerate(o["順"])}
    if q:
        want_def = "記号・言葉の意味" in [x["種類"] for x in o["手がかり"]]; want_why = "根本の考え" in [x["種類"] for x in o["手がかり"]]
        sc = {}
        for i, r in enumerate(rows):
            if r["授業"] not in lessons or _eff({"id": r["場面"]}, r["授業"]) == "使わない": continue
            s = sum(math.log(1 + n / df[g]) for g in q & r["bg"])
            if T and len(T) <= 6 and T in _spoken(r["原文"]): s += 2.0             # 質問の言葉がそのまま先生の言葉に出てくる
            if s: sc[i] = s
        res = []
        for i, r in enumerate(rows):
            if r["授業"] not in lessons or _eff({"id": r["場面"]}, r["授業"]) == "使わない": continue
            s = sc.get(i, 0) / (1 + 0.15 * len(r["bg"]) ** 0.5)
            if r["who"] != "先生":                                     # 生徒の質問の行は、次の先生の行に点を渡す（本人は返さない）
                continue
            if i > 0 and rows[i - 1]["授業"] == r["授業"] and rows[i - 1]["who"] != "先生": s += 0.6 * sc.get(i - 1, 0)
            if s <= 0: continue
            if want_def and _DEF.search(r["原文"]): s *= 1.5
            if want_def and T and T in _spoken(r["原文"]) and re.search(r"といいます|のことです|という意味|名前", r["原文"]): s *= 1.5
            if want_why and _WHY.search(r["原文"]): s *= 1.25
            if r["種類"] in kind_rank: s *= 1 + 0.05 * (len(kind_rank) - kind_rank[r["種類"]])
            if _eff({"id": r["場面"]}, r["授業"]) == "お手本": s *= 1.2
            res.append((s, r))
        res.sort(key=lambda x: -x[0])
        for s, r in res:
            key = (r["授業"], (r["行ID"],))
            if key in seen: continue
            seen.add(key)
            out.append({"授業": r["授業"], "場面": r["場面"], "カード": r["かたまり"], "種類": r["種類"], "行ID": [r["行ID"]], "原文": [r["原文"]], "声の区間": r["声の区間"], "点": round(s, 2), "出どころ": "言葉で引いた"})
            if len(out) >= limit + 10: break
    for i, x in enumerate(out[:limit], 1): x["順"] = i
    return out[:limit]
