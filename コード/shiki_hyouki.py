#!/usr/bin/env python3
"""先生の声の欄を「話した言葉のまま」ではなく式で見せる：表示用の式表記。

直す順（前の段で直らなかった所だけ次へ）：
  ① 規則        yomi.fix（読み直し規則.csv）。baseline。ここだけだと「y＝、(x−2、)²」「x−2²」のように崩れる
  ② 話し言葉→式  先生の話し言葉を、記号に直す。読点は式の中に入れない・かっこが閉じていなければ ²の前で閉じる
  ③ 板書に合わせる 前後の行で書かれた板書の式と照らし、同じ式（括弧の付き方違いも）なら板書の表記にそろえる＝同じ時計の強み
  ④ AI           それでも式が壊れている所だけ ai.ask（claude -p）。数学以外の字が変わった・sympyで式として読めない答えは捨てる
  ⑤ sympy        表示の式が板書の式と同じ式（または部分）かを確かめて、結果を「一致」に残す
数学以外の言葉は一字も変えない（変えたら①〜④の結果を捨てて原文のまま・検査 hi_keshi で確かめる）。原文は消さない。
使い方：hyouji(text, 板書の式のリスト) → {表示, 決め手, 一致…}／apply_lesson(授業ID) → 台本・場面・カードの裏に「表示」を足す"""
import json, os, re, sys, unicodedata, datetime, shutil

HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(HERE, "..", "データ", "lessons")
sys.path.insert(0, HERE)
import yomi, bunrui
import sympy

# ── ② 話し言葉 → 式 ────────────────────────────────────────────
_KW = {"イコール": "＝", "マイナス": "−", "プラス": "+", "かける": "×", "かっこ閉じて": ")", "かっこ閉じ": ")", "かっこ": "(", "の二乗": "²", "二乗": "²", "の2乗": "²", "2乗": "²"}
_TOK = re.compile(r"かっこ閉じて|かっこ閉じ|かっこ(?=\s*[A-Za-z0-9（(])|イコール|マイナス|プラス|かける|の二乗|二乗|の2乗|(?<![0-9])2乗|\d+[A-Za-z]?|(?<![A-Za-z])[A-Za-z](?![A-Za-z])")
_VARS = "xyabpqXYABPQ"

def _tokens(text):
    """[(開始, 終わり, 種類 'kw'|'v', 中身)]"""
    out = []
    for m in _TOK.finditer(text):
        s = m.group(0)
        out.append((m.start(), m.end(), "kw" if s in _KW else "v", s))
    return out

def _runs(text):
    """数学の言葉・式の文字が、空白だけでつながっている所を1つの「ひとかたまり」にする。
    戻り：[(開始, 終わり, [token…])]。コンマは「かっこ閉じて」の前・イコールの後ろ だけ式の中に入れる（読点は呼吸）。"""
    toks = _tokens(text); runs = []; cur = None
    for t in toks:
        if cur is None: cur = [t]; continue
        gap = text[cur[-1][1]:t[0]]
        if re.fullmatch(r"\s*", gap): cur.append(t)
        elif re.fullmatch(r"\s*、\s*", gap) and (t[3].startswith("かっこ閉じ") or cur[-1][3] == "イコール"): cur.append(t)
        elif re.fullmatch(r"\s*、\s*", gap) and t[3] in ("プラス", "マイナス") and _has_letter_or_sq(cur): cur.append(t)   # 「二乗、プラス 1」。「マイナス 2、マイナス 3」（座標）は切る
        else: runs.append(cur); cur = [t]
    if cur: runs.append(cur)
    return [(r[0][0], r[-1][1], r) for r in runs]

def _has_letter_or_sq(run):
    return any((t[2] == "v" and re.search(r"[A-Za-z]", t[3])) or t[3] in ("の二乗", "二乗", "かっこ閉じて", "かっこ閉じ") for t in run)

def _formulaish(run):
    """式として読み上げている：数や文字が入っている（「二乗の形」「かっこの二乗」のような言葉だけの所は式でない）"""
    return any(t[2] == "v" for t in run) and any(t[2] == "kw" for t in run)

def _render(run):
    """トークン列 → 式の文字。かっこが閉じていなければ ² の前で閉じる。x−2² は (x−2)² に。"""
    parts = []; depth = 0
    for i, (_, _, k, s) in enumerate(run):
        if k == "kw":
            c = _KW[s]
            later_close = sum(1 for t in run[i + 1:] if _KW.get(t[3]) == ")")   # このあと先生が「かっこ閉じて」と言うなら、²の前では閉じない
            if c == "(": depth += 1
            elif c == ")": depth = max(0, depth - 1)
            elif c == "²" and depth > later_close and (not parts or parts[-1] != ")"): parts.append(")"); depth -= 1
            parts.append(c)
        else:
            parts.append(s.lower() if s in list("XYABPQ") else s)
    st = "".join(parts)
    st = re.sub(r"(?<![)\w²])([a-z])([−+])(\d+)²", r"(\1\2\3)²", st)        # x−2² → (x−2)²（先生の「x マイナス 2 の二乗」は (x−2)²）
    return st

def hanashi_to_shiki(text):
    """原文 → ②の結果（板書合わせの前）。数学の言葉が入っていない所は触らない。"""
    runs = _runs(text); out = []; pos = 0; changed = []
    for s, e, run in runs:
        if not _formulaish(run): continue                          # 文字や数字だけ・言葉だけの所（「a が 2」「二乗の形」）は触らない
        r = _render(run)
        out.append(text[pos:s]); out.append(r); pos = e; changed.append((text[s:e], r))
    out.append(text[pos:])
    return "".join(out), changed

# ── 板書と合わせる・sympyで確かめる ────────────────────────────
def _strip_br(s):
    return re.sub(r"[(){}\[\]（）｛｝]", "", bunrui.norm_formula(s)).replace("*", "")

def _canon_text(s):
    return bunrui.norm_formula(s).replace("*", "")

_MATHRUN = re.compile(r"[A-Za-z0-9²³()（）{}+\-−×＝=.]{2,}")
def _formula_runs(text):
    """表示の中の「式らしい所」：文字を含み、記号（＝ ² + − ( ）か文字2つ以上"""
    out = []
    for m in _MATHRUN.finditer(unicodedata.normalize("NFC", text)):
        s = m.group(0)
        if re.search(r"[A-Za-z]", s) and re.search(r"[＝=²+−\-×()（）]", s): out.append(s)
    return out

def _parses(s):
    return bunrui.parse_eq(s, evaluate=False) is not None and s.count("(") == s.count(")")

def match_board(run, cands):
    """run が板書の式と「同じ」か。戻り (結果, 板書の式, 方法)：結果＝'同じ'|'部分'|None。"""
    if not _parses(run): return None, None, "式として読めない"
    cr = _canon_text(run)
    for c in cands:
        if _canon_text(c) == cr: return "同じ", c, "字面が同じ"
    for c in cands:
        if _strip_br(c) == _strip_br(run): return "同じ", c, "括弧の付き方だけ違う（板書の表記にそろえる）"
    for c in cands:
        try:
            if bunrui.same_expr(run, c) is True: return "同じ", c, "sympyで同じ式"
        except Exception: pass
    pr = bunrui.parse_eq(run, evaluate=False)
    for c in cands:
        pc = bunrui.parse_eq(c, evaluate=False)
        if not pc: continue
        sub = pr[1] if pr[1] is not None else pr[0]
        try:
            if any(part is not None and part.has(sub) for part in pc if part is not None) and sub.free_symbols: return "部分", c, "板書の式の一部"
        except Exception: pass
    return None, None, "板書に無い"

# ── 数学以外が変わっていないか ──────────────────────────────────
_MATHSTUFF = re.compile(r"イコール|マイナス|プラス|かっこ閉じて|かっこ閉じ|かっこ|カッコ|の二乗|二乗|の2乗|2乗|かける|[A-Za-z0-9０-９²³()（）{}｛｝+\-−×÷＝=、,，.．。\s]")
def hi_keshi(raw, shown):
    """True＝数学以外は同じ（式の言葉・記号・空白・読点を除いた残りが一致）"""
    return _MATHSTUFF.sub("", raw) == _MATHSTUFF.sub("", shown)

def has_formula(raw):
    """式を含む行：式として読み上げられている所がある（イコール・二乗・かっこ…＋数や文字）"""
    return any(_formulaish(run) for _, _, run in _runs(raw))

def residual(text):
    """直しきれなかった印：式の中に読み上げの言葉が残っている／かっこが合わない／式の中に読点"""
    r = []
    if re.search(r"イコール|(?<=[0-9a-z)²])\s*(マイナス|プラス)|(マイナス|プラス)\s*[0-9a-z(]|かっこ閉じ", text): r.append("読み上げの言葉が残る")
    for s in _formula_runs(text):
        if s.count("(") != s.count(")"): r.append("かっこが合わない")
    if re.search(r"、\)|＝、|\(、", text): r.append("式の中に読点")
    return r

# ── ④ AI ────────────────────────────────────────────────
def _ai_fix(raw, current, cands, ask=None):
    import ai
    ask = ask or (lambda s, u, l: ai.ask(s, u, l))
    try: os.makedirs(ai.SCRATCH, exist_ok=True)
    except Exception: pass
    sysm = ("あなたは数学の授業の書き起こしの『式の書き方』だけを直す。先生の話し言葉（例：y イコール、かっこ x マイナス 2、かっこ閉じて二乗、プラス 1）を式（y＝(x−2)²+1）で書く。"
            "数学以外の言葉は一字も変えない。板書の式（答えの候補）に当てはまるなら、その書き方にそろえる。"
            "出力は直した1行の文字だけ。説明や引用符は付けない。")
    user = f"原文：{raw}\n今の表示：{current}\nその時刻の前後の板書の式：{' ／ '.join(cands) if cands else '（なし）'}"
    out, rec = ask(sysm, user, "式表記")
    return (out or "").strip().splitlines()[0].strip().strip("「」\"") if out else ""

# ── 1行を直す ────────────────────────────────────────────
def hyouji(raw, cands=None, ai=False, ask=None):
    """原文1行 → {表示, 決め手, 一致, …}。cands＝その行の前後で板書された式のリスト。"""
    cands = cands or []; res = {"原文": raw}
    r1 = yomi.fix(raw)["text"]; res["規則のみ"] = r1
    if not has_formula(raw):
        res.update(表示=raw, 式の行=False, 決め手=[], 一致=None); return res
    res["式の行"] = True
    s2, ch = hanashi_to_shiki(raw)
    res["話し言葉→式"] = s2; steps = ["規則" if r1 != raw else None, "話し言葉→式"]
    cur = s2; log = []
    # ③ 板書に合わせる：表示の中の式らしい所を、板書の式と照らす
    for run in sorted(set(_formula_runs(cur)), key=len, reverse=True):
        kind, c, how = match_board(run, cands)
        if kind == "同じ" and c and c != run and _canon_text(c) != _canon_text(run) and _strip_br(c) == _strip_br(run):
            cur = cur.replace(run, c); log.append({"式": run, "板書": c, "方法": how}); steps.append("板書に合わせた")
    res["板書に合わせた"] = cur
    shown = cur; method = [s for s in steps if s]
    if ai and residual(shown):
        a = _ai_fix(raw, shown, cands, ask)
        if a and hi_keshi(raw, a) and not residual(a) and all(_parses(x) for x in _formula_runs(a)):
            shown = a; method.append("AI")
        else: res["AIの答えを捨てた"] = a
    # 数学以外が変わっていないか。変わっていたら原文に戻す
    if not hi_keshi(raw, shown): res["検査で原文に戻した"] = shown; shown = raw; method = ["原文のまま（検査）"]
    # ⑤ sympy
    runs = _formula_runs(shown); match = []
    for run in runs:
        k, c, how = match_board(run, cands); match.append({"式": run, "結果": k, "板書": c, "方法": how})
    res["表示"] = shown; res["決め手"] = method; res["式の確認"] = match; res["残った問題"] = residual(shown)
    ev = [m for m in match if m["結果"] or m["方法"] == "板書に無い"] if cands else []
    res["一致"] = (all(m["結果"] for m in match) and bool(match)) if cands and match else None
    return res

# ── 授業ぜんぶに足す ──────────────────────────────────────
def _board_cands(lines, k, back=3, fwd=2):
    out = []
    for l in lines[max(0, k - back): k + fwd + 1]:
        for b in l.get("板書", []):
            for key in ("中身", "後", "前"):
                v = b.get(key)
                if not v: continue
                if v not in out and bunrui.parse_eq(v): out.append(v)
                for r in _formula_runs(v):                          # 「放物線（下に凸）頂点(0,0) 軸 x＝0」のような板書の中の式（x＝0）も候補に
                    if r not in out and bunrui.parse_eq(r): out.append(r)
    return out

def run_lesson(lid, ai=False, ask=None, only_teacher=True):
    d = json.load(open(os.path.join(DATA, lid, "lesson.json"), encoding="utf-8"))
    rows = []
    for k, l in enumerate(d["行"]):
        if only_teacher and l["話す人"] != "先生": continue
        r = hyouji(l["言葉"], _board_cands(d["行"], k), ai=ai, ask=ask); r["行ID"] = l["行ID"]; r["授業"] = lid; r["候補"] = _board_cands(d["行"], k)
        rows.append(r)
    return rows

def apply_lesson(lid, ai=False, ask=None, save=True):
    """lesson.json の行・scenes.json の lines・cards_ura.json の先生の行に「表示」を足す（原文は残す）。足す前の控えを 控え/ に取る。"""
    rows = {r["行ID"]: r for r in run_lesson(lid, ai, ask)}
    ldir = os.path.join(DATA, lid); n = 0
    if save:
        bk = os.path.join(HERE, "..", "控え", "式表記_" + datetime.datetime.now().strftime("%Y%m%d_%H%M%S") + "_" + lid); os.makedirs(bk, exist_ok=True)
        for f in ("lesson.json", "scenes.json", "cards_ura.json"):
            if os.path.exists(os.path.join(ldir, f)): shutil.copy2(os.path.join(ldir, f), os.path.join(bk, f))
    def patch(path, getter):
        nonlocal n
        if not os.path.exists(path): return
        d = json.load(open(path, encoding="utf-8")); changed = 0
        for item, rawkey in getter(d):
            r = rows.get(item.get("行ID"))
            if not r: continue
            item["表示"] = r["表示"]; item["表示の決め手"] = r["決め手"]; changed += 1
        if save: json.dump(d, open(path, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
        n += changed
    patch(os.path.join(ldir, "lesson.json"), lambda d: [(l, "言葉") for l in d["行"]])
    patch(os.path.join(ldir, "scenes.json"), lambda d: [(l, "text") for sc in d for l in sc["lines"]])
    patch(os.path.join(ldir, "cards_ura.json"), lambda d: [(l, "原文") for c in d["cards"] for l in c["先生の行"]])
    return rows

if __name__ == "__main__":
    a = sys.argv[1:]
    if a and a[0] == "apply":
        for lid in (a[1:] or [x for x in sorted(os.listdir(DATA)) if x.startswith("L-") and not x.startswith("L-TEST")]):
            rows = apply_lesson(lid); print(lid, "表示を足した行", len(rows))
    elif a and a[0] == "show":
        for r in run_lesson(a[1]):
            if r.get("式の行"): print(r["行ID"], r["原文"], "\n   規則のみ:", r["規則のみ"], "\n   表示   :", r["表示"], r["決め手"], r.get("一致"))
