#!/usr/bin/env python3
"""門番（作り直し 2026-12-11・開発者19:15『門番もまだ工夫が足りない』）。
元の門番＝機械(場面IDの実在)＋Sonnet(場面に書いてあるか)＋だめな文は落とすだけ。これに足したもの：
 1 計算の門番（機械・sympy）：答えの式を取り出し、変形の前後が同じ式か／頂点・軸・最大最小が式と合うか／当てはめの計算が合うかを確かめる。読めない式は「確かめられず」
 2 先生の言葉の門番（機械）：答えの式・数字が、結んだ場面の板書と先生の行に文字として実在するか
 3 先生のやり方の門番（AI・元の門番の呼び出しに相乗り＝呼び出しは増やさない）：教え帳の手順の順・呼び方／まだ習っていない言葉
 4 別会社の門番（GPT＝Codex）：門番AIが迷った文・計算が「確かめられず」の文だけ。割れたら配らない（先生へのカード）
 5 穴を作らない：落とした文は、その場面の先生の原文（板書と先生の行）に差し替える／先生の直し・生徒の「ちがうかも」は 測定/門番の試験帳.json へ積む
環境: ARE_MONBAN_OLD=1 で前の門番に戻す／ARE_MONBAN_NOCODEX=1 で別会社を呼ばない"""
import os, re, sys, json, time, subprocess, tempfile, threading, unicodedata, uuid
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
HERE = os.path.dirname(os.path.abspath(__file__))
SHIKEN_CHO = os.environ.get("ARE_SHIKEN_CHO") or os.path.join(HERE, "..", "測定", "門番の試験帳.json")
CODEX = "/Applications/ChatGPT.app/Contents/Resources/codex-cli/CodexCLI.app/Contents/MacOS/codex"
_LOCK = threading.Lock()

# ---------------- 文字の整え ----------------
_SPOKEN = [("イコール", "="), ("プラス", "+"), ("マイナス", "-"), ("かける", "*"), ("の二乗", "²"), ("の三乗", "³"), ("二乗", "²"), ("三乗", "³")]

def norm(s, spoken=True):
    """全角→半角・²³→**2/**3・−×÷→-*/ ・「a分のb」→(b)/(a)。spoken=True なら 話し言葉(イコール・プラス…)も記号に。"""
    s = s or ""
    if spoken:
        for a, b in _SPOKEN: s = s.replace(a, b)
    s = s.replace("²", "**2").replace("³", "**3").replace("^", "**")
    s = unicodedata.normalize("NFKC", s)
    s = s.replace("−", "-").replace("–", "-").replace("×", "*").replace("÷", "/").replace("·", "*")
    s = re.sub(r"(?<=[0-9A-Za-z)])ー(?=[0-9A-Za-z(])", "-", s)
    s = re.sub(r"([A-Za-z0-9*()]+)分の([+\-]?[A-Za-z0-9*()]+)", r"(\2)/(\1)", s)
    return s

_RUN = re.compile(r"[A-Za-z0-9.+\-*/=() ]+")

def runs(text):
    """正規化した文から、数式らしい塊（演算子か＝を含み、数字か文字を含む）を取り出す。"""
    out = []
    for m in _RUN.finditer(norm(text)):
        r = m.group(0).strip(" .")
        if len(r) < 3 or len(r) > 90 or not re.search(r"[A-Za-z0-9]", r): continue
        if not re.search(r"[=+\-*/]", r): continue
        if re.fullmatch(r"[-+]?\d+(\.\d+)?", r): continue
        out.append(re.sub(r"\s+", " ", r))
    return out

# ---------------- 計算の門番（sympy） ----------------
try:
    import sympy as sp
    from sympy.parsing.sympy_parser import parse_expr, standard_transformations, implicit_multiplication_application
    _TR = standard_transformations + (implicit_multiplication_application,)
    _LOC = {c: sp.Symbol(c) for c in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ"}
    SYMPY = True
except Exception:
    SYMPY = False

def P(s):
    s = s.strip().strip("=").strip()
    if not s or len(s) > 80: return None
    try: return parse_expr(s, local_dict=_LOC, transformations=_TR, evaluate=True)
    except Exception: return None

def _same(a, b):
    try:
        d = sp.simplify(a - b)
        if d == 0: return True
        fs = sorted(d.free_symbols, key=str)
        if not fs: return abs(complex(d)) < 1e-9
        import random
        for _ in range(3):
            v = {x: sp.Rational(random.randint(-9, 9), random.randint(1, 5)) for x in fs}
            if abs(complex(d.subs(v))) > 1e-9: return False
        return True
    except Exception: return None

def _num(e):
    try: return None if e.free_symbols else complex(e)
    except Exception: return None

def _vnum(s):
    try: return sp.Rational(norm(s, False).replace(" ", ""))
    except Exception:
        try: return sp.nsimplify(float(s))
        except Exception: return None

WORD_HENKEI = re.compile(r"展開|変形|平方完成|整理|因数分解|まとめ|直す|直せ|書き直|すると|になる|になります|と同じ")

def ctx_defs(texts):
    """場面の板書・先生の行から、「y＝…」のような定義の式を集める → {記号: [式,…]}"""
    d = {}
    for t in texts:
        for r in runs(t):
            sides = [x.strip() for x in r.split("=")]
            if len(sides) < 2 or any(not x for x in sides): continue
            e0 = P(sides[0])
            if e0 is None or not isinstance(e0, sp.Symbol): continue
            for s in sides[1:]:
                e = P(s)
                if e is not None and e.free_symbols: d.setdefault(e0, []).append(e)
    return d

def _quad(f):
    """f が x の2次式なら (a,b,c,x)"""
    try:
        for x in sorted(f.free_symbols, key=str):
            p = sp.Poly(sp.expand(f), x)
            if p.degree() == 2 and len(f.free_symbols) == 1:
                c = p.all_coeffs(); return c[0], c[1], c[2], x
    except Exception: pass
    return None

def keisan_sentence(text, defs, ctx):
    """1文を確かめる。defs＝この答えで今までに出た定義(記号→式)・ctx＝結んだ場面の定義。
    戻り: {"状態": ok|ng|確かめられず|対象外, "細かく":[{"式","結果","理由"}]}"""
    items = []
    t = norm(text)
    assign = {}
    chains = [[x.strip() for x in r.split("=")] for r in runs(text) if "=" in r and "==" not in r]
    for sides in chains:
        if len(sides) < 2 or any(not x for x in sides): continue
        label = "=".join(sides)
        ex = [P(x) for x in sides]
        if any(e is None for e in ex): items.append({"式": label, "結果": "確かめられず", "理由": "読めない式"}); continue
        free = set().union(*[e.free_symbols for e in ex])
        # 代入の宣言（x=3）
        if len(sides) == 2 and isinstance(ex[0], sp.Symbol) and not ex[1].free_symbols:
            assign[ex[0]] = ex[1]
            if ex[0] in defs:   # 定義がわかっていれば、その値が合うか（y = 数 の形）
                pass
            continue
        # 定義（y = 式）
        if len(sides) == 2 and isinstance(ex[0], sp.Symbol) and ex[0] not in assign:
            sym = ex[0]; rhs = ex[1]
            if not rhs.free_symbols:    # y = 数（xに代入した値）
                f = defs.get(sym)
                if f is not None and set(f.free_symbols) <= set(assign):
                    v = f.subs(assign)
                    ok = _same(v, rhs); items.append({"式": label, "結果": "ok" if ok else "ng", "理由": f"{sym}の式に代入すると {v}" + ("" if ok else f" で、{rhs} と合わない")})
                else: items.append({"式": label, "結果": "確かめられず", "理由": "代入の元の式が無い"})
                continue
            known = ctx.get(sym, [])
            hit = any(_same(rhs, k) for k in known) if known else None
            prev = defs.get(sym); defs[sym] = rhs
            if hit: items.append({"式": label, "結果": "ok", "理由": "場面の式と同じ"}); continue
            if prev is not None and prev.free_symbols == rhs.free_symbols:     # 同じ記号の式が答えの中に前に出ている＝変形のはず
                eq = _same(prev, rhs)
                if eq: items.append({"式": label, "結果": "ok", "理由": "前の式と同じ式（変形が合う）"}); continue
                if eq is False and WORD_HENKEI.search(text): items.append({"式": label, "結果": "ng", "理由": f"前の式 {prev} と同じ式にならない"}); continue
            items.append({"式": label, "結果": "確かめられず", "理由": "場面の式と合わない（別の式かもしれない）" if known else "場面に同じ式が無い"})
            continue
        body = ex[1:] if (isinstance(ex[0], sp.Symbol) and ex[0] not in assign and len(sides) >= 3) else ex
        if isinstance(ex[0], sp.Symbol) and ex[0] not in assign and len(sides) >= 3 and ex[0] not in defs:
            defs[ex[0]] = body[0]
        free_b = set().union(*[e.free_symbols for e in body])
        if free_b and free_b <= set(assign):
            vals = [e.subs(assign) for e in body]
            bad = [(i, vals[i], vals[i + 1]) for i in range(len(vals) - 1) if not _same(vals[i], vals[i + 1])]
            items.append({"式": label, "結果": "ng" if bad else "ok", "理由": (f"代入して {bad[0][1]} と {bad[0][2]} が合わない" if bad else "代入して全部同じ値")})
            continue
        if not free_b:
            vals = [e for e in body]
            bad = [(vals[i], vals[i + 1]) for i in range(len(vals) - 1) if not _same(vals[i], vals[i + 1])]
            items.append({"式": label, "結果": "ng" if bad else "ok", "理由": (f"計算が合わない：{bad[0][0]} ≠ {bad[0][1]}" if bad else "計算が合う")})
            continue
        same_syms = all(e.free_symbols == body[0].free_symbols for e in body)
        if not same_syms:
            items.append({"式": label, "結果": "確かめられず", "理由": "方程式か文字の入った式（恒等式ではない）"}); continue
        res = [_same(body[i], body[i + 1]) for i in range(len(body) - 1)]
        if None in res: items.append({"式": label, "結果": "確かめられず", "理由": "sympyで確かめられない"}); continue
        if all(res): items.append({"式": label, "結果": "ok", "理由": "変形の前後が同じ式"}); continue
        if len(sides) >= 3 or WORD_HENKEI.search(text):
            items.append({"式": label, "結果": "ng", "理由": "変形の前後が同じ式にならない"})
        else:
            items.append({"式": label, "結果": "確かめられず", "理由": "方程式かもしれない（変形と言い切れない）"})
    # 頂点・軸・最大最小
    f = None
    for k in ("y",):
        for cand in ([defs.get(sp.Symbol(k))] + list(ctx.get(sp.Symbol(k), []))):
            if cand is not None and _quad(cand): f = cand; break
        if f is not None: break
    cands = [c for c in ([defs.get(sp.Symbol("y"))] + list(ctx.get(sp.Symbol("y"), []))) if c is not None and _quad(c)]
    m = re.search(r"頂点(?:の座標)?(?:は|が)?\s*\(\s*(-?[\d./]+)\s*,\s*(-?[\d./]+)\s*\)", t)
    ax = re.search(r"軸(?:は|が)?\s*x\s*=\s*(-?[\d./]+)", t)
    mm = re.search(r"(最大値|最小値)(?:は|が)?\s*(?:x\s*=\s*-?[\d./]+\s*(?:の|で)(?:とき)?\s*)?(-?[\d./]+)", t)
    RANGE = re.search(r"以上|以下|≦|≧|<=|>=|範囲|から.{0,8}まで|<=x|x<|未満|両端|端", t)
    if mm and RANGE: mm = None          # 範囲つきの最大最小は頂点だけでは決まらない（ここでは確かめない）
    own = defs.get(sp.Symbol("y"))
    ny = sum(1 for sd in chains if len(sd) == 2 and sd[0].strip() == "y" and P(sd[1]) is not None and P(sd[1]).free_symbols)
    if ny > 1: m = ax = mm = None                   # 1文に y の式が2つ以上＝どの式の頂点か決められない
    if (m or ax or mm):
        if not cands: items.append({"式": "頂点・軸・最大最小", "結果": "確かめられず", "理由": "元の2次式が分からない"})
        elif own is None or not _quad(own): items.append({"式": "頂点・軸・最大最小", "結果": "確かめられず", "理由": "答えの中に2次式が出ていない（場面の式とは別の式かもしれない）"})
        else:
            def vtx(c):
                a, b, cc, x = _quad(c); px = -b / (2 * a); return a, px, sp.simplify(c.subs(x, px))
            oks = []
            for c in [own]:
                a, px, qy = vtx(c); good = True; why = ""
                if m:
                    pv, qv = _vnum(m.group(1)), _vnum(m.group(2))
                    if pv is None or qv is None or not (sp.simplify(pv - px) == 0 and sp.simplify(qv - qy) == 0): good = False; why = f"頂点は({px}, {qy})"
                if good and ax:
                    av = _vnum(ax.group(1))
                    if av is None or sp.simplify(av - px) != 0: good = False; why = f"軸は x={px}"
                if good and mm:
                    kind = mm.group(1); vv = _vnum(mm.group(2))
                    if (kind == "最小値") != (a > 0) or vv is None or sp.simplify(vv - qy) != 0: good = False; why = f"{'最小' if a > 0 else '最大'}値は{qy}"
                oks.append((good, why))
            good = any(g for g, _ in oks)
            items.append({"式": "頂点・軸・最大最小", "結果": "ok" if good else "ng", "理由": "式と合う" if good else "式と合わない：" + oks[0][1]})
    if not items: return {"状態": "対象外", "細かく": []}
    rs = [i["結果"] for i in items]
    st = "ng" if "ng" in rs else ("ok" if "ok" in rs else "確かめられず")
    return {"状態": st, "細かく": items}

def keisan_all(sents, ctx_by_sent):
    """答え全体（文の順に）。定義は答えの中で引き継ぐ。戻り: [結果 …]"""
    if not SYMPY: return [{"状態": "確かめられず", "細かく": [{"式": "", "結果": "確かめられず", "理由": "sympyが無い"}]} for _ in sents]
    defs = {}; out = []
    for s, ctx in zip(sents, ctx_by_sent):
        try: out.append(keisan_sentence(s.get("text", ""), defs, ctx))
        except Exception as e: out.append({"状態": "確かめられず", "細かく": [{"式": "", "結果": "確かめられず", "理由": "計算の門番が失敗：" + type(e).__name__}]})
    return out

# ---------------- 先生の言葉の門番（機械） ----------------
def board_lines(sc):
    out = []
    for b in sc.get("board") or []:
        if b.get("種類") == "直す": out += [b.get("後") or ""]          # 先生が消して直した板書は、直した後だけが正しい（前は書き間違い）
        elif b.get("内容"): out.append(b["内容"])
    return [x for x in out if x]

def scene_texts(sc):
    return board_lines(sc) + [l["text"] for l in sc.get("lines", []) if l.get("who", "先生") == "先生"]

def _ns(s): return re.sub(r"\s+", "", norm(s))

_CNT = re.compile(r"^(つ|段|番|個|回|年|ステップ|点|日|人|行|ページ|問|秒|分|枚|月|種類|通り|目)")
def kotoba_sentence(s, sc_by):
    """答えの式・数字が結んだ場面の板書と先生の行に文字として実在するか。戻り: 実在しない物の一覧"""
    ids = [x for x in (s.get("scene_ids") or []) if x in sc_by]
    if s.get("kind") != "やり方" or not ids: return None
    hay = _ns(" ".join(t for i in ids for t in scene_texts(sc_by[i])))
    miss = []
    for r in runs(s.get("text", "")):
        sides = [re.sub(r"\s+", "", x) for x in r.split("=")]
        for sd in sides:
            if sd and re.search(r"[A-Za-z0-9]", sd) and re.search(r"[+\-*/]", sd) and sd not in hay:
                sk = re.sub(r"[^A-Za-z0-9]", "", sd)
                if not (sk and sk in re.sub(r"[^A-Za-z0-9]", "", hay)): miss.append(sd)
    body = norm(s.get("text", ""))
    for m in re.finditer(r"(?<![A-Za-z0-9.*/=+\-(])(\d+(?:\.\d+)?)(?![A-Za-z0-9.*/=+\-)])", body):
        tail = body[m.end():m.end() + 4]; head = body[max(0, m.start() - 4):m.start()]
        if _CNT.match(tail) or re.search(r"(ステップ|手順|第|p\.?|ページ)$", head): continue
        if m.group(1) not in hay and m.group(1) not in miss: miss.append(m.group(1))
    return miss

# ---------------- 別会社の門番（Codex＝GPT） ----------------
def codex_ask(sents_idx, sents, sc_by, question, timeout=170):
    """迷った文・確かめられずの文だけ。戻り: ({i: True/False}, 記録)。失敗は ({}, {"error"})。"""
    if os.environ.get("ARE_MONBAN_NOCODEX") == "1" or not sents_idx: return {}, {"skipped": True}
    ids = []
    for i in sents_idx:
        for x in sents[i].get("scene_ids") or []:
            if x in sc_by and x not in ids: ids.append(x)
    body = []
    for x in ids:
        sc = sc_by[x]; body.append(f'【場面 {x}】{sc.get("見出し") or ""}')
        body += ["  先生: " + l["text"] for l in sc["lines"] if l.get("who", "先生") == "先生"] + ["  板書: " + b for b in board_lines(sc)]
    prm = ("あなたは塾の授業の答えを点検する。下の「授業の記録」だけを材料にする。一般の知識で補わない。ファイルや道具は使わない。\n"
           "生徒の質問: " + question + "\n\n【授業の記録（結んだ場面）】\n" + "\n".join(body) + "\n\n【点検する文】\n" +
           json.dumps([{"i": i, "text": sents[i].get("text"), "kind": sents[i].get("kind"), "場面": sents[i].get("scene_ids")} for i in sents_idx], ensure_ascii=False) +
           "\n\n各文について、(1)結んだ場面に、その内容が書かれているか (2)式の変形・頂点・当てはめの計算が正しいか、のどちらも満たせば ok=true、ひとつでも崩れるか確かめられなければ ok=false。"
           '出力はJSONだけ: {"results":[{"i":0,"ok":true}]}')
    out = os.path.join(tempfile.mkdtemp(), "o.txt"); t0 = time.time()
    try:
        r = subprocess.run([CODEX, "exec", "--skip-git-repo-check", "--sandbox", "read-only", "--ephemeral", "-o", out, prm],
                           capture_output=True, text=True, timeout=timeout, cwd=tempfile.mkdtemp(), stdin=subprocess.DEVNULL)
        txt = open(out, encoding="utf-8").read() if os.path.exists(out) else r.stdout
        from pipeline import _json
        j = _json(txt); res = {}
        for x in (j or {}).get("results", []):
            if isinstance(x.get("i"), int) and isinstance(x.get("ok"), bool) and x["i"] in sents_idx: res[x["i"]] = x["ok"]
        return res, {"sec": round(time.time() - t0, 1), "返事": txt[:300]}
    except Exception as e:
        return {}, {"error": type(e).__name__ + ": " + str(e)[:120], "sec": round(time.time() - t0, 1)}

# ---------------- 門番AI（相乗り）と全体 ----------------
def gate_ai(ans_sents, scenes, notebook, mishuu):
    """元の門番のSonnet呼び出しに、先生のやり方（教え帳の順・呼び方）と未習の言葉の点検、迷った文(mayou)の申告を足したもの。戻り: ({i:'ok'|'ng'|'mayou'}, rec)"""
    from pipeline import _json, prefix, SYS_COMMON, GATE_MODEL
    from ai import ask
    sc2 = []
    for s in scenes:
        if s["scene_id"] in mishuu: s = dict(s, lesson_label=(s.get("lesson_label") or "") + "【この生徒はまだ習っていない授業】")
        sc2.append(s)
    user = (prefix(sc2, notebook) + "\n\nあなたは厳しい点検役になれ。\n【答えの文】\n" + json.dumps([dict(x, i=k) for k, x in enumerate(ans_sents)], ensure_ascii=False) +
            "\n\n各文について判定せよ。やり方の文＝結んだ場面の中に、その内容が書かれているか／"
            "当てはめの文＝from の文を数字に当てはめた計算として正しく、場面に無い新しい事実を足していないか。"
            "また、「手順は一つだけ」「これしかない」のように手順や方法が唯一だと言い切る文は、場面に別の場合の手順が書かれていれば、だめな文にする。"
            "さらに次の2つも見る。(a)先生のやり方：教え帳の手順の順番や言葉の呼び方と食い違う文（先生が先にすると言った事を後にする、先生が使わない呼び方に変える等）はだめな文。"
            "(b)未習：場面の見出しに【この生徒はまだ習っていない授業】とある授業にしか出てこない言葉・やり方を使う文はだめな文。"
            "どちらとも決められず迷う文は、ng に入れず mayou に入れよ。番号は各文の i（0始まり）。理由は書くな。出力: "
            '{"ng":[2],"mayou":[3]}')
    n = len(ans_sents)
    for _ in range(2):
        out, rec = ask(SYS_COMMON, user, "門番", model=GATE_MODEL)
        j = _json(out)
        if j and isinstance(j.get("ng"), list):
            ng = j["ng"]; my = j.get("mayou") if isinstance(j.get("mayou"), list) else []
            if not all(isinstance(x, int) and not isinstance(x, bool) and 0 <= x < n for x in ng + my): continue
            return {i: ("ng" if i in ng else ("mayou" if i in my else "ok")) for i in range(n)}, rec
    raise RuntimeError("門番のJSONが読めない: " + out[:200])

def judge(sents, scenes, notebook, question="", mishuu=(), use_codex=True):
    """新しい門番の全体。戻り: (status[文ごと], recs, stats)。status[i] = {"ok":bool,"by":None|計算|言葉|門番AI|別会社|機械,"reason","keisan","kotoba","ai","codex"}"""
    from pipeline import mech_check
    t0 = time.time(); n = len(sents)
    valid = {s["scene_id"] for s in scenes}; sc_by = {s["scene_id"]: s for s in scenes}
    mech = mech_check(sents, valid)
    ctxs = []
    for s in sents:
        ids = [x for x in (s.get("scene_ids") or []) if x in sc_by]
        if s.get("kind") == "当てはめ" and isinstance(s.get("from"), int) and 0 <= s["from"] < n:
            ids += [x for x in (sents[s["from"]].get("scene_ids") or []) if x in sc_by and x not in ids]
        ctxs.append(ctx_defs([t for i in ids for t in scene_texts(sc_by[i])]))
    t1 = time.time(); kei = keisan_all(sents, ctxs); t_kei = time.time() - t1
    kot = [kotoba_sentence(s, sc_by) for s in sents]
    for i in range(n):      # 確かめられず でも、式と数字が全部 板書・先生の行に文字どおり有る文は「板書どおり」＝先生が書いた物として通す（別会社へ回さない）
        if kei[i]["状態"] == "確かめられず" and kot[i] == [] and sents[i].get("kind") == "やり方" and not any(x["理由"] == "読めない式" for x in kei[i]["細かく"]):
            kei[i] = dict(kei[i], 状態="ok", 板書どおり=True)
    st = [{"ok": True, "by": None, "reason": None, "keisan": kei[i], "kotoba": kot[i], "ai": None, "codex": None} for i in range(n)]
    live = [i for i in range(n) if not mech[i]]
    # 先に別会社へ：計算が「確かめられず」の文は、門番AIを待たずに並行して
    cx = {"res": {}, "rec": {}}; cx2 = {"res": {}, "rec": {}}; th = None
    pre = [i for i in live if kei[i]["状態"] == "確かめられず"] if use_codex else []
    def _bg(): cx["res"], cx["rec"] = codex_ask(pre, sents, sc_by, question)
    if pre: th = threading.Thread(target=_bg); th.start()
    verdict, rec = gate_ai(sents, scenes, notebook, set(mishuu))
    for i in range(n): st[i]["ai"] = verdict[i]
    for i in range(n):
        if mech[i]: st[i].update(ok=False, by="機械", reason=mech[i]); continue
        if kei[i]["状態"] == "ng":
            st[i].update(ok=False, by="計算", reason="; ".join(x["式"] + "：" + x["理由"] for x in kei[i]["細かく"] if x["結果"] == "ng")); continue
        if kot[i] and kei[i]["状態"] in ("ng", "確かめられず"):
            st[i].update(ok=False, by="言葉", reason="場面に無い式・数字：" + "、".join(kot[i])); continue
        if verdict[i] == "ng": st[i].update(ok=False, by="門番AI", reason="門番AIがだめと判定")
    if th: th.join()
    more = [i for i in live if st[i]["ok"] and (verdict[i] == "mayou" or (kot[i] and kei[i]["状態"] == "対象外")) and i not in cx["res"] and i not in pre] if use_codex else []
    if more: cx2["res"], cx2["rec"] = codex_ask(more, sents, sc_by, question)
    asked = [i for i in pre + more if st[i]["ok"]]
    res = {**cx["res"], **cx2["res"]}
    for i in asked:
        st[i]["codex"] = res.get(i, "判定なし")
        if res.get(i) is not True:
            st[i].update(ok=False, by="別会社", reason=("別会社(GPT)がだめと判定" if res.get(i) is False else "別会社の判定が取れなかった"),
                         **({"割れた": True} if res.get(i) is False or res.get(i) is None else {}))
    # 連鎖は呼び出し側（run）で行う
    stats = {"keisan_ng": sum(1 for k in kei if k["状態"] == "ng"), "keisan_ok": sum(1 for k in kei if k["状態"] == "ok"),
             "keisan_unk": sum(1 for k in kei if k["状態"] == "確かめられず"), "kotoba_miss": sum(1 for k in kot if k),
             "codex_asked": len(asked), "codex_dropped": sum(1 for i in asked if st[i]["by"] == "別会社"), "mayou": sum(1 for v in verdict.values() if v == "mayou"),
             "sec_keisan": round(t_kei, 2), "sec_total": round(time.time() - t0, 1),
             "codex_sec": (cx["rec"].get("sec") or 0) + (cx2["rec"].get("sec") or 0)}
    return st, [rec], stats

# ---------------- 穴を作らない：落とした文を先生の原文に／一歩の飛ばし・抜けた一言を先生の原文で補う ----------------
DATA = os.environ.get("ARE_DATA") or os.path.join(HERE, "..", "データ", "lessons")

def mmss(t):
    t = int(t or 0); return f"{t // 60}:{t % 60:02d}"

def _teacher_lines(sc): return [l for l in sc.get("lines", []) if l.get("who", "先生") == "先生"]

def best_lines(sc, text, n=2):
    """答えの文に一番近い先生の行を n 本（文字の重なりで選ぶ・元の順）。"""
    ls = _teacher_lines(sc)
    if not ls: return []
    ref = set(re.sub(r"[\s、。，．]", "", norm(text)))
    sc_ = sorted(range(len(ls)), key=lambda i: -len(ref & set(re.sub(r"[\s、。，．]", "", norm(ls[i]["text"])))) / max(1, len(set(ls[i]["text"]))))
    return [ls[i] for i in sorted(sc_[:n])]

def genbun(sc, nlines=3, text=None):
    """先生の原文（先生の行＋板書）。AIが作った文は使わない。▶授業 何分何秒 つき。"""
    ls = best_lines(sc, text, nlines) if text else _teacher_lines(sc)[:nlines]
    b = board_lines(sc)[-2:]
    parts = []
    if ls: parts.append("先生「" + "」「".join(x["text"].strip() for x in ls) + "」")
    if b: parts.append("板書「" + "」「".join(b) + "」")
    if not parts: return None
    when = f"（▶授業 {mmss(ls[0]['t'])}）" if ls else ""
    return "授業ではこう言っていました" + when + "：" + "／".join(parts)

_STEPS = {}
def steps_of(scene_id):
    """その場面の「計算の一歩」カード（tsukuru の cards_ura.json）を時刻順に。無ければ []。"""
    lid = scene_id.split("#")[0]
    if lid not in _STEPS:
        try: _STEPS[lid] = json.load(open(os.path.join(DATA, lid, "cards_ura.json"), encoding="utf-8")).get("cards", [])
        except Exception: _STEPS[lid] = []
    out = [c for c in _STEPS[lid] if c.get("種類") == "計算の一歩" and str(c.get("id", "")).startswith(scene_id + "/") and (c.get("板書") or {}).get("前") and (c.get("板書") or {}).get("後")]
    return sorted(out, key=lambda c: (c.get("時刻") or {}).get("始め", 0))

def _rhs_key(e):
    e = _ns(e); return e.split("=", 1)[1] if "=" in e else e

def _card_t(c):
    ls = [l for l in c.get("先生の行", []) if l.get("who", "先生") == "先生"]
    return ls[0]["t"] if ls else (c.get("時刻") or {}).get("始め", 0)

def step_quote(c):
    ls = [l for l in c.get("先生の行", []) if l.get("who", "先生") == "先生"]
    b = c["板書"]
    return "授業ではこう言っていました（▶授業 " + mmss(ls[0]["t"] if ls else (c.get("時刻") or {}).get("始め", 0)) + "）：" + ("先生「" + "」「".join(l["原文"].strip() for l in ls) + "」／" if ls else "") + "板書「" + b["前"]["式"] + " → " + b["後"]["式"] + "」"

OPS_SKIP = {None, "", "計算", "直す", "その他"}

def chain_of(scene_id):
    """板書の式の流れ：[{"式","カード"}…]。カード＝その式を作った一歩（先生が書き直した所は、直した後の式にまとめる＝間違った式は引かない）。"""
    st = [c for c in steps_of(scene_id) if "=" in norm(c["板書"]["前"]["式"]) and "=" in norm(c["板書"]["後"]["式"])]
    nodes = []
    for c in st:
        pre, post = c["板書"]["前"]["式"], c["板書"]["後"]["式"]
        if nodes and _ns(nodes[-1]["式"]) == _ns(pre) and not c.get("間違いから直した"):
            nodes.append({"式": post, "カード": c})
        elif nodes and c.get("間違いから直した") and _ns(nodes[-1]["式"]) == _ns(pre):      # 直した：前の式は書き間違い。直した後の式に置き換える（先生の行は両方残す）
            prev = nodes[-1]["カード"]; merged = dict(prev, 板書={"前": prev["板書"]["前"], "後": c["板書"]["後"]}, 先生の行=list(prev.get("先生の行", [])) + list(c.get("先生の行", [])))
            nodes[-1] = {"式": post, "カード": merged}
        elif not nodes:
            nodes.append({"式": pre, "カード": None}); nodes.append({"式": post, "カード": c})
        else:
            nodes.append({"式": pre, "カード": None}); nodes.append({"式": post, "カード": c})
    if nodes:       # 一歩カードの前に、板書にある最初の式（先頭の式）があれば、道のりの始まりに足す
        sc = _scene_cache.get(scene_id)
        if sc:
            for t in board_lines(sc):
                nt = norm(t)
                if "=" in nt and _rhs_key(t) != _rhs_key(nodes[0]["式"]):
                    if not any(_rhs_key(t) == _rhs_key(n["式"]) for n in nodes): nodes.insert(0, {"式": t, "カード": None})
                    break
                if "=" in nt: break
    return nodes

_scene_cache = {}

def enrich(keep, scenes, head=True):
    """配る文に、先生の元の言葉を差し込む。⑥一歩の飛ばし＝式Aから式Cへ飛んでいたら、間の一歩カードの原文を入れる／⑦抜けた一言＝操作の名前（平方完成 等）が文に無ければ、その一歩の先生の原文を入れる／頭に、その瞬間の先生の原文と ▶授業 何分何秒。差し込む物は、先生の行と板書の原文だけ（AIが作った文は入れない）。
    戻り: (新しい keep, 差し込みの記録)"""
    sc_by = {s["scene_id"]: s for s in scenes}; log = []; _scene_cache.update(sc_by)
    for i, s in enumerate(keep): s["_id"] = i
    for s in keep:
        if s.get("kind") == "当てはめ" and isinstance(s.get("from"), int) and 0 <= s["from"] < len(keep): s["_f"] = s["from"]
    out = []; done = set(); prev_text = ""
    for s in keep:
        ins = []
        if s.get("kind") == "やり方" and not s.get("差し替え"):
            keys_in_sentence = [_rhs_key(r) for r in runs(s["text"])]
            for sid in [x for x in (s.get("scene_ids") or []) if x in sc_by]:
                nodes = chain_of(sid)
                if len(nodes) < 3: continue
                nk = [_rhs_key(n["式"]) for n in nodes]
                found = [k for k in range(len(nk)) if nk[k] in keys_in_sentence]
                if len(found) >= 2 and found[-1] - found[0] >= 2:          # ⑥ 飛ばし
                    for k in range(found[0] + 1, found[-1]):
                        c = nodes[k]["カード"]
                        if c and c["id"] not in done and k not in found:
                            done.add(c["id"]); ins.append({"text": step_quote(c), "kind": "原文", "scene_ids": [sid], "差し込み": "一歩の飛ばし", "カード": c["id"], "t": _card_t(c)})
                for k in found:                                            # ⑦ 抜けた一言
                    c = nodes[k]["カード"]
                    if not c or c["id"] in done: continue
                    op = (c.get("操作") or "").split("（")[0]
                    if op in OPS_SKIP or op in s["text"] or op in prev_text: continue
                    if any(x["カード"] == c["id"] for x in ins): continue
                    done.add(c["id"]); ins.append({"text": step_quote(c), "kind": "原文", "scene_ids": [sid], "差し込み": "抜けた一言（" + op + "）", "カード": c["id"], "t": _card_t(c)})
        for x in ins: x["_id"] = None; out.append(x)
        out.append(s); prev_text = (s.get("text") or "")
        log += [{"差し込み": x["差し込み"], "カード": x["カード"], "文の前": s["text"][:50]} for x in ins]
    if head and out and out[0].get("kind") != "原文":
        f = out[0]; ids = [x for x in (f.get("scene_ids") or []) if x in sc_by]
        if ids:
            ls = best_lines(sc_by[ids[0]], f["text"], 1)
            if ls:
                out.insert(0, {"text": f"先生はこう言っていました（▶授業 {mmss(ls[0]['t'])}）：「{ls[0]['text'].strip()}」", "kind": "原文", "scene_ids": [ids[0]], "差し込み": "頭", "_id": None, "t": ls[0]["t"]}); log.append({"差し込み": "頭", "カード": None, "文の前": f["text"][:50]})
    pos = {x["_id"]: k for k, x in enumerate(out) if x.get("_id") is not None}
    for x in out:
        if x.get("kind") == "当てはめ" and "_f" in x: x["from"] = pos[x["_f"]]
        x.pop("_id", None); x.pop("_f", None)
    return out, log

def verbatim_rate(sents, scenes):
    """答えの文のうち、先生の元の言葉（先生の行・板書）をそのまま使っている文の割合。原文として差し込んだ文は数える。"""
    sc_by = {s["scene_id"]: s for s in scenes}; n = ok = 0
    for s in sents:
        n += 1
        if s.get("kind") == "原文": ok += 1; continue
        hay = _ns(" ".join(t for i in (s.get("scene_ids") or []) if i in sc_by for t in scene_texts(sc_by[i])))
        body = _ns(re.sub(r"^[^、。]{0,14}の授業で先生は、", "", s.get("text", "")))
        body = body.strip("。")
        if body and len(body) >= 6 and body in hay: ok += 1
    return (ok / n) if n else None

# ---------------- 育つ門番：試験帳 ----------------
def _load_cho():
    try: return json.load(open(SHIKEN_CHO, encoding="utf-8"))
    except Exception: return {"問題": []}

def add_shiken(由来, 質問, 文, 期待, メモ="", scene_ids=None, 元=None):
    """期待: 落とす／通す／未判定。文＝[{text,kind,scene_ids}]。戻り: 問題のid"""
    if isinstance(文, str): 文 = [{"text": 文, "kind": "やり方", "scene_ids": list(scene_ids or [])}]
    with _LOCK:
        d = _load_cho(); q = {"id": "M" + uuid.uuid4().hex[:6], "由来": 由来, "質問": 質問, "文": 文, "期待": 期待, "メモ": メモ, "追加": time.strftime("%Y-%m-%dT%H:%M:%S")}
        if 元: q["元"] = 元
        d.setdefault("問題", []).append(q); os.makedirs(os.path.dirname(SHIKEN_CHO), exist_ok=True)
        tmp = SHIKEN_CHO + ".tmp"; json.dump(d, open(tmp, "w", encoding="utf-8"), ensure_ascii=False, indent=1); os.replace(tmp, SHIKEN_CHO)
    return q["id"]

def add_from_card(card, wrong, right):
    """先生がカードの答えを直した → 直す前＝落とすべき文／直した後＝通すべき文 を試験帳へ"""
    sc = list(card.get("近い場面") or [])
    mk = lambda t: [{"text": x + "。", "kind": "やり方", "scene_ids": sc} for x in re.split(r"。", t) if x.strip()]
    a = add_shiken("先生の直し", card.get("質問") or "", mk(wrong), "落とす", f"カード{card.get('id')}：直す前の文字", 元=card.get("id"))
    b = add_shiken("先生の直し", card.get("質問") or "", mk(right), "通す", f"カード{card.get('id')}：先生が直した文字", 元=card.get("id"))
    return [a, b]

from flask import Blueprint, request
bp = Blueprint("monban", __name__)

@bp.post("/chigau")
def chigau():
    """生徒の「ちがうかも」（データ担当チーム案2の口）。{student_id, question, text, scene_ids, memo} → 試験帳へ（期待＝未判定。先生が見るまで正解は分からない）"""
    d = request.get_json(force=True, silent=True) or {}
    text = (d.get("text") or d.get("文") or "").strip()
    if not text or len(text) > 600: return {"error": "text（ちがうかもと思った文・600字まで）が要ります"}, 400
    ids = [x for x in (d.get("scene_ids") or []) if isinstance(x, str)][:6]
    qid = add_shiken("生徒のちがうかも", str(d.get("question") or d.get("質問") or "")[:300], text, "未判定", str(d.get("memo") or "")[:200], ids, 元=str(d.get("student_id") or ""))
    return {"ok": True, "試験帳の問題": qid}

@bp.get("/monban/shiken")
def shiken_list():
    d = _load_cho(); c = {}
    for q in d.get("問題", []): c[q["由来"] + "/" + q["期待"]] = c.get(q["由来"] + "/" + q["期待"], 0) + 1
    return {"問題数": len(d.get("問題", [])), "内訳": c}
