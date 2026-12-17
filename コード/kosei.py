"""AI校正係：先生ごとに育つ、数学専門の聞き違い直し（12/11 19:10 林さんの考え）。
 5段：①疑わしい所を見つける（AmiVoiceの単語ごとの確からしさ＜0.8、または その先生のクセ帳にある語。どちらも数学の文脈の近くだけ）
      ②AI校正（ai.py＝claude -p）：前後の文・その時刻の板書と教材・教え帳・数学の言葉の一覧・その先生のクセ帳を渡し、数学の言葉と式だけ「合っているか／違うなら正しくは」を考えさせる。数学以外は一字も触らせない
      ③門番：括弧の釣り合い・直した語が板書/教え帳/一覧/クセ帳のどれかに在るか・元の語がその場所にあるか。通らなければ確からしさを「中」に落とす
      ④確からしさ「高」は自動で直す。「中・低」は先生に1タップで聞く（確認待ち。答えはクセ帳に入る）。クセ帳で確認済み（2回以上）の組は聞かずに直す
      ⑤クセ帳は先生ごと（データ/クセ帳/<先生ID>.json）。確認が溜まるほど聞かずに直る
元の文字は text_raw に、直した所は 校正 に残る。AIが失敗しても授業の文字起こしは止めない（直さずに返す）。
環境変数 ARE_KOSEI=0 で止める。"""
import hashlib, json, os, re, time, threading
from flask import Blueprint, jsonify, request
import kikichigai as KK
bp = Blueprint("kosei", __name__)
_ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
LOCK = threading.Lock()
THRESH = float(os.environ.get("ARE_KOSEI_THRESH", "0.8"))
MODEL = os.environ.get("ARE_KOSEI_MODEL", "sonnet")
_SYM = re.compile(r"[A-Za-zＡ-Ｚａ-ｚ0-9０-９±＋+−\-＝=²√/÷()（）]")
_PUNCT = re.compile(r"^[、。，．,.？?！!\s「」]+$")
_BASIC = {"イコール", "プラス", "マイナス", "ルート", "二乗", "２乗", "乗", "分", "かっこ", "符号", "正", "負", "式", "次", "軸", "点", "線", "値", "数", "形", "グラフ", "座標", "関数"}

def data_dir():
    d = os.environ.get("ARE_DATA") or os.path.join(_ROOT, "データ", "lessons"); return os.path.dirname(d.rstrip("/"))
def terms():
    p = os.environ.get("ARE_MATH_TERMS") or os.path.join(data_dir(), "数学の言葉.txt")
    try: return [l.strip() for l in open(p, encoding="utf-8") if l.strip() and not l.startswith("#")]
    except Exception: return sorted(_BASIC)

def _is_math(w, tset):
    return bool(_SYM.search(w)) or w in tset or w in _BASIC or any(len(t) >= 2 and t in w for t in tset)

def find_spans(tokens, wrongs, tset, thr=THRESH):
    """疑わしい所＝(確からしさ<thr または クセ帳の語) かつ 数学の文脈（前後3語に式・記号・数学の言葉）。続く語はひとまとまりにする。戻り：[(始め語番号, 終わり語番号)]"""
    n = len(tokens); flag = [False] * n
    for i, t in enumerate(tokens):
        w = t.get("w") or ""
        if not w.strip() or _PUNCT.match(w): continue
        c = t.get("c"); low = c is not None and c < thr
        if not (low or w in wrongs): continue
        if any(_is_math(tokens[j].get("w") or "", tset) for j in range(max(0, i - 3), min(n, i + 4)) if j != i): flag[i] = True
    out = []; i = 0
    while i < n:
        if flag[i]:
            j = i
            while j + 1 < n and flag[j + 1]: j += 1
            out.append((i, j)); i = j + 1
        else: i += 1
    return out

def _board_text(board, t0, t1, pad=6):
    """板書の記録（events）から、その時刻の近くの板書と教材の文字（同じ時計）。"""
    out = []
    for e in (board or {}).get("events", []):
        t = e.get("t", 0); te = e.get("t_end", t)
        if te >= t0 - pad and t <= t1 + pad:
            if e.get("text"): out.append(e["text"])
            if e.get("type") == "problem": out.append(f'問題 {e.get("problem_id")}')
            if e.get("type") == "page": out.append(f'教材 p.{e.get("page")}')
    return out

SYSTEM = """あなたは、数学の授業の音声認識（AmiVoice）の結果を校正する、数学専門の校正係です。
入力の文には 〔#番号 原文〕 で囲んだ「疑わしい所」があります。音声認識は、発声のクセで同じ聞き違いを繰り返します（例：「二乗」→「事情」、「頂点」→「条件」「地域」、「a が 2 で正」→「映画に生」）。
やること：各「疑わしい所」について、前後の文脈（数学は次に来る言葉を予想しやすい）、板書と教材の文字、教え帳、数学の言葉の一覧、この先生のクセ帳を手がかりに、
その語が合っているか、違うなら先生は何と言ったはずか（正しい語・式）を判断する。
守ること：
- 直すのは数学の言葉と式だけ。数学以外の言葉は一字も触らない。疑わしい所の外は一切書き換えない。
- 直した語は、板書・教え帳・数学の言葉の一覧・クセ帳にある言い方か、式の文字（x や a、数字、記号）にする。根拠の無い新しい言葉を作らない。
- 確信が持てなければ 確からしさ は「低」、合っていれば判定は「合っている」。迷うなら直さない。
- 「高」は、文脈と板書・教え帳の両方からほぼ確実に言えるときだけ。
出力はJSONだけ：{"items":[{"id":番号,"判定":"合っている" または "直す","直":"直した語（合っているなら空）","理由":"20字以内","確からしさ":"高" または "中" または "低"}]}。疑わしい所の数だけ、id ごとに1件。"""

def _ask_ai(user, label):
    import ai
    out, rec = ai.ask(SYSTEM, user, label, model=MODEL)
    m = re.search(r"\{.*\}", out or "", re.S)
    try: return json.loads(m.group(0)).get("items", []) if m else None
    except Exception: return None

def _vocab(tset, board_lines, notebook, kuse_ok):
    v = " ".join(list(tset) + list(board_lines) + [n.get("text", "") for n in (notebook or [])] + list(kuse_ok))
    return v

def _bal(s):
    return tuple(s.count(a) - s.count(b) for a, b in (("(", ")"), ("（", "）"), ("「", "」"), ("{", "}")))
def _balanced_ok(old, new):
    """括弧：直したあとが釣り合っている、または 直す前より悪くなっていない（元から片側だけの文でも、直しのせいで増えなければ通す）。"""
    return all(x == 0 for x in _bal(new)) or all(abs(a) <= abs(b) for a, b in zip(_bal(new), _bal(old)))

def gate(orig_span, fix_span, new_text, vocab, tset, old_text=""):
    """門番：括弧の釣り合い・直した語がどこかに在るか。戻り：(通ったか, 理由)"""
    if not fix_span or fix_span == orig_span: return False, "直しが空か同じ"
    if not _balanced_ok(old_text, new_text): return False, "括弧が釣り合わない（直しで悪くなる）"
    # 直した語が、板書・教え帳・一覧・クセ帳のどれかに在る（式の文字・数字・記号だけの直しは在る扱い）
    only_sym = re.fullmatch(r"[A-Za-zＡ-Ｚａ-ｚ0-9０-９±＋+−\-＝=²√/÷()（）\s]+", fix_span) is not None
    if not only_sym:
        toks = re.findall(r"[一-龥々]+|[ァ-ヶー]+|[ぁ-ん]+", fix_span)
        known = lambda w: w in vocab or w in tset or w in _BASIC
        if not all(known(w) or w in "のはがをにでとも" for w in toks if len(w) >= 2) : return False, "直した語が板書・教え帳・一覧に無い"
    return True, ""

def _nth_replace(text, old, new, nth):
    pos = -1
    for _ in range(nth + 1):
        pos = text.find(old, pos + 1)
        if pos < 0: return None
    return text[:pos] + new + text[pos + len(old):]

def proofread(utts, teacher, board=None, notebook=None, src=None, call_ai=True, thr=THRESH, label="AI校正", words_too=False):
    """発話の列（words に w, c=確からしさ が付いていること）を校正して返す。戻り：(utts, 報告)。報告＝{items:[…], 聞く:[…], 自動:n, ai呼び出し:n}"""
    rep = {"items": [], "自動": 0, "聞く": 0, "見送り": 0, "疑わしい所": 0, "ai呼び出し": 0}
    if os.environ.get("ARE_KOSEI") == "0" or not teacher: return utts, rep
    tset = set(terms()); confirmed = KK.confirmed(teacher); wr = KK.wrongs(teacher)
    kuse_ok = set(confirmed.values())
    jobs = []     # (utt index, span, 元の語, その語が utt 内で何番目か)
    for ui, u in enumerate(utts):
        ws = u.get("words") or []
        for (a, b) in find_spans(ws, wr, tset, thr):
            orig = "".join((w.get("w") or "") for w in ws[a:b + 1])
            nth = "".join((w.get("w") or "") for w in ws[:a]).count(orig)             # その語が文の中で何番目に出るか
            jobs.append({"ui": ui, "a": a, "b": b, "元": orig, "nth": nth, "id": len(jobs)})
    rep["疑わしい所"] = len(jobs)
    if not jobs: return utts, rep
    # クセ帳で確認済みの組は、AIに聞かず・先生にも聞かずに直す
    rest = []
    for j in jobs:
        if j["元"] in confirmed: j["直"] = confirmed[j["元"]]; j["確"] = "高"; j["理由"] = "この先生のクセ帳で確認済み"; j["出"] = "クセ帳"
        else: rest.append(j)
    if rest and call_ai:
        marked = []
        for ui in sorted({j["ui"] for j in rest}):
            ws = utts[ui]["words"]; spans = {j["a"]: j for j in rest if j["ui"] == ui}; s = ""; i = 0
            while i < len(ws):
                if i in spans: j = spans[i]; s += f'〔#{j["id"]} {j["元"]}〕'; i = j["b"] + 1
                else: s += ws[i].get("w") or ""; i += 1
            marked.append(f'[{ui}] ({utts[ui]["t_start"]:.0f}秒) {s}')
        t0 = min(utts[j["ui"]]["t_start"] for j in rest); t1 = max(utts[j["ui"]]["t_end"] for j in rest)
        bl = _board_text(board, t0, t1)
        user = ("【音声認識の文】\n" + "\n".join(marked) +
                "\n\n【その時刻の板書と教材の文字】\n" + ("\n".join(bl) or "（なし）") +
                "\n\n【この授業の教え帳】\n" + ("\n".join("・" + n.get("text", "") for n in (notebook or [])[:20]) or "（なし）") +
                "\n\n【数学の言葉の一覧】\n" + "、".join(sorted(tset)) +
                "\n\n【この先生のクセ帳（聞き違い→正しい）】\n" + ("\n".join(f"・{e['誤']}→{e['正']}（{e['回数']}回）" for e in KK._load(teacher).get('組', [])) or "（まだありません）"))
        items = _ask_ai(user, label) if call_ai else None; rep["ai呼び出し"] += 1
        if items is None: rep["ai失敗"] = True
        by = {j["id"]: j for j in rest}
        vocab = _vocab(tset, bl, notebook, kuse_ok)
        for it in items or []:
            j = by.get(it.get("id")) if isinstance(it.get("id"), int) else None
            if not j: continue
            if it.get("判定") != "直す" or not it.get("直") or str(it["直"]).strip() == j["元"]: j["判定"] = "合っている"; continue
            j["直"] = str(it["直"]).strip(); j["確"] = it.get("確からしさ") if it.get("確からしさ") in ("高", "中", "低") else "低"; j["理由"] = str(it.get("理由", ""))[:40]; j["出"] = "AI"
    vocab = _vocab(tset, _board_text(board, 0, 1e9, 0), notebook, kuse_ok)
    for j in jobs:
        if not j.get("直"): continue
        u = utts[j["ui"]]; new = _nth_replace(u["text"], j["元"], j["直"], j["nth"]) if j["元"] in u["text"] else None
        if new is None: j["処理"] = "見送り（元の語が文に無い）"; rep["見送り"] += 1; rep["items"].append(_pub(j, u)); continue
        if KK.denied(teacher, j["元"], j["直"]): j["処理"] = "見送り（先生が「いいえ」と答えた組）"; rep["見送り"] += 1; rep["items"].append(_pub(j, u)); continue
        ok, why = gate(j["元"], j["直"], new, vocab, tset, u["text"])
        if not ok and j["確"] == "高": j["確"] = "中"; j["門番"] = why
        if j["確"] == "高" and ok:
            j["処理"] = "自動で直した"; rep["自動"] += 1
        else:
            j["処理"] = "先生に聞く"; rep["聞く"] += 1; _pend(teacher, j, u, src)
        j["_new"] = new; rep["items"].append(_pub(j, u))
    # 自動で直したものを、発話に反映（同じ発話の複数は後ろから）
    for ui in sorted({j["ui"] for j in jobs}):
        u = utts[ui]; auto = sorted((j for j in jobs if j["ui"] == ui and j.get("処理") == "自動で直した"), key=lambda j: -j["a"])
        if not auto: continue
        text = u["text"]; done = []
        for j in auto:
            nt = _nth_replace(text, j["元"], j["直"], j["nth"])
            if nt is not None: text = nt; done.append({"元": j["元"], "直": j["直"], "理由": j.get("理由"), "出": j.get("出")})
        if done: u["text_raw"] = u.get("text_raw") or u["text"]; u["text"] = text; u["校正"] = done
        if words_too:
            for j in auto: _edit_words(u["words"], j["a"], j["b"], j["直"])
    return utts, rep

def _edit_words(ws, a, b, new):
    """直した所を単語の列にも反映（あとから回す道は単語から読む）。元の語は w_raw・元の確からしさは c_raw に残す。"""
    if not (0 <= a <= b < len(ws)) or ws[a].get("w_raw") is not None: return
    ws[a]["w_raw"] = "".join((w.get("w") or "") for w in ws[a:b + 1]); ws[a]["c_raw"] = ws[a].get("c"); ws[a]["w"] = new; ws[a]["c"] = 1.0
    for i in range(a + 1, b + 1): ws[i]["w_raw"] = ws[i].get("w"); ws[i]["w"] = "_"

def atokara(utts, teacher, frames, out, src=None):
    """あとから回す道の校正（林さん13:11の形）。取り込み時に先生が空だった授業でも、先生が付いたあとのここで走る。
    板書つき（その時刻の板書の枠の文字）・疑わしい所＝確からしさ<0.8＋その先生のクセ帳の語。高＝自動で直す・中低＝先生に聞く（確認待ち）・元の文字は残す。
    out/校正.json に結果を保存し、同じ先生で2回目以降はAIを呼ばず保存した物を使う（二重に走らない）。戻り：(直した単語の列, 報告)"""
    import copy
    if os.environ.get("ARE_KOSEI") == "0": return utts, {"状態": "止めてある（ARE_KOSEI=0）"}
    if not teacher: return utts, {"状態": "走らせていない：先生が空です（先生の名前を付けると走ります）"}
    p = os.path.join(out, "校正.json"); old = None
    try: old = json.load(open(p, encoding="utf-8"))
    except Exception: pass
    if old and old.get("先生") == teacher and not old.get("ai失敗"): r = old; st = "保存した物を使った（二重に走らない）"
    else:
        board = {"events": [{"t": f["t"], "t_end": f.get("t_end", f["t"]), "text": f.get("text")} for f in frames if f.get("t") is not None]}
        _u, r0 = proofread(copy.deepcopy(utts), teacher, board, None, src, call_ai=True)
        r = {"先生": teacher, "at": time.strftime("%Y-%m-%dT%H:%M:%S"), **{k: v for k, v in r0.items() if k != "items"}, "items": r0["items"]}
        os.makedirs(out, exist_ok=True); json.dump(r, open(p, "w", encoding="utf-8"), ensure_ascii=False, indent=1); st = "走った"
    new = copy.deepcopy(utts)
    for it in r["items"]:
        if it.get("処理") == "自動で直した" and it.get("ui") is not None: _edit_words(new[it["ui"]]["words"], it["a"], it["b"], it["直"])
    return new, {"状態": st, "疑わしい所": r.get("疑わしい所"), "自動で直した": r.get("自動"), "先生に聞く": r.get("聞く"), "見送り": r.get("見送り"), "ai失敗": r.get("ai失敗", False)}

def _pub(j, u):
    return {"ui": j.get("ui"), "a": j.get("a"), "b": j.get("b"), "元": j["元"], "直": j.get("直"), "理由": j.get("理由"), "確": j.get("確"), "処理": j.get("処理") or j.get("判定"), "出": j.get("出"), "門番": j.get("門番"), "時刻": round(u["t_start"], 1), "文": u["text"]}

def _pfile(teacher): return KK.path(teacher)[:-5] + "_確認待ち.json"
def _pend(teacher, j, u, src):
    pid = hashlib.sha1(f'{teacher}|{j["元"]}|{j.get("直")}|{u["text"][:40]}'.encode()).hexdigest()[:8]
    with LOCK:
        p = _pfile(teacher)
        try: L = json.load(open(p, encoding="utf-8"))
        except Exception: L = []
        if any(x["id"] == pid for x in L): return
        sid_ = lambda z: (z or {}).get("id") if isinstance(z, dict) else z
        if any(x.get("元") == j["元"] and str(x.get("文", ""))[:40] == u["text"][:40] and (sid_(x.get("出どころ")) == sid_(src) or not x.get("出どころ") or not src) for x in L): return    # 回し直すと AI の「直」の案が変わって別のidになり、同じ語が2回並んでいた(12/14)。同じ授業・同じ語・同じ文なら、前の問いを残して足さない
        L.append({"id": pid, "先生": teacher, "元": j["元"], "直": j["直"], "理由": j.get("理由"), "確": j["確"], "文": u["text"], "時刻": round(u["t_start"], 1),
                  "出どころ": src, "状態": "未回答", "at": time.strftime("%Y-%m-%dT%H:%M:%S")})
        os.makedirs(os.path.dirname(p), exist_ok=True); json.dump(L, open(p, "w", encoding="utf-8"), ensure_ascii=False, indent=1)

def pending(teacher=None):
    out = []
    for t in ([teacher] if teacher else KK.teachers()):
        try: out += [x for x in json.load(open(_pfile(t), encoding="utf-8")) if x["状態"] == "未回答"]
        except Exception: pass
    return out

@bp.get("/kosei/pending")
def kosei_pending():
    p = pending(request.args.get("teacher")); return jsonify({"件数": len(p), "一覧": p})

@bp.post("/kosei/answer")
def kosei_answer():
    """先生の1タップ。{teacher,id,答え:"はい"|"いいえ"|"打つ",text:打つときの正しい語}"""
    q = request.get_json(force=True, silent=True) or {}; t = q.get("teacher"); pid = q.get("id"); ans = q.get("答え")
    if ans not in ("はい", "いいえ", "打つ"): return {"error": "答えは はい／いいえ／打つ"}, 400
    with LOCK:
        try: L = json.load(open(_pfile(t), encoding="utf-8"))
        except Exception: return {"error": "その先生の確認待ちがありません"}, 404
        x = next((x for x in L if x["id"] == pid), None)
        if not x: return {"error": "その確認はありません"}, 404
        right = (q.get("text") or "").strip() if ans == "打つ" else x["直"]
        if ans == "打つ" and not right: return {"error": "打つときは text に正しい語"}, 400
        x["状態"] = "答えた"; x["答え"] = ans; x["先生の語"] = right if ans != "いいえ" else None
        json.dump(L, open(_pfile(t), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    s = KK.confirm(t, x["元"], right, ans, pid)
    applied = False
    src = x.get("出どころ") or {}
    if ans != "いいえ" and src.get("kind") == "card":                 # 元のカードの答えの文字にも反映
        import cards
        with cards.LOCK:
            cs = cards._load(); c = next((c for c in cs if c["id"] == src.get("id")), None)
            if c and c.get("先生の答え") and x["元"] in c["先生の答え"]["text"]:
                a = c["先生の答え"]; a.setdefault("前の文字", []).append(a["text"]); a["text"] = a["text"].replace(x["元"], right, 1); cards._save(cs); applied = True
    return {"ok": True, "帳": s, "カードの文字に反映": applied}
