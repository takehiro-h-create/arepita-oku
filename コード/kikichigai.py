"""【先生ごとのクセ帳】（12/11 19:10 開発者：主役は教える先生。発声のクセでいつも同じ聞き違いをする言葉を、先生ごとに直していく）
帳＝データ/クセ帳/<先生ID>.json。先生IDが無い口（先生が誰か分からない声）は帳を使わない。AI校正係（kosei.py）が確かめた答え（はい/いいえ/打つ）もここに積む。
以下は元の説明：
聞き違い帳：先生が「直して送る」と、AmiVoiceの元の文字と直した文の差から「聞き違い→正しい」の組を取り出して溜め、次からの文字起こしに効かせる。
 1. learn(card_id, 元の文字, 直した文)：difflib（語の単位）で差を取り、データ/聞き違い帳.json に積む（回数・最初/最後・どのカード）。カードごとの寄与から毎回集計し直す＝同じカードを直し直しても二重に数えない。
 2a. merge_words(words)：正しい側の語を AmiVoice の profileWords に足す（書式「表記 読み」・読みが付けられた漢字語だけ。読みは macOS 標準の日本語トークナイザー＝yomikata.swift）。koe._post を通る全部の口（授業・カード・生徒の質問）に効く。
 2b. fix(text)：同じ組が2回以上出た（状態＝有効）ものだけ、数学の文脈（前後が式・記号・x/a/b）のときに限って置き換える。1回だけの組は候補として残すだけ。
元の文字は消さない（text_raw に残す）。環境変数 ARE_KIKICHIGAI_OFF=1 で全部止める（実測の「帳なし」用）。"""
import difflib, json, os, re, subprocess, threading, time
from flask import Blueprint, jsonify
bp = Blueprint("kikichigai", __name__)
_ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
LOCK = threading.Lock()
MAX_PROFILE = 60
RULE_MIN = 2            # この回数以上で「有効」（置き換え規則に使う）

def _data():
    return os.environ.get("ARE_DATA") or os.path.join(_ROOT, "データ", "lessons")
def path(teacher):
    if not teacher: return None
    safe = re.sub(r"[^\w\-ぁ-んァ-ヶ一-龥々]", "_", str(teacher))[:40]
    base = os.environ.get("ARE_KUSE_DIR") or os.path.join(os.path.dirname(_data().rstrip("/")), "クセ帳")
    return os.path.join(base, safe + ".json")
def teacher_of_lesson(lesson_id):
    try:
        d = json.load(open(os.path.join(_data(), lesson_id, "lesson.json"), encoding="utf-8")); return d.get("teacher_id") or d.get("先生") or None
    except Exception: return None
def off(): return os.environ.get("ARE_KIKICHIGAI_OFF") == "1"

def _load(teacher):
    try: return json.load(open(path(teacher), encoding="utf-8"))
    except Exception: return {"先生": teacher, "カード別": {}, "否定": [], "組": [], "読み": {}}
def _save(teacher, d):
    p = path(teacher); os.makedirs(os.path.dirname(p), exist_ok=True); tmp = p + ".tmp"
    json.dump(d, open(tmp, "w", encoding="utf-8"), ensure_ascii=False, indent=1); os.replace(tmp, p)

_TOK = re.compile(r"[一-龥々〆]+|[ぁ-ん]+|[ァ-ヶー]+|[A-Za-zＡ-Ｚａ-ｚ]+|[0-9０-９]+|\s+|.")
def pairs_of(orig, fixed):
    """語の単位で差を取る。両側が1〜3語・各8字以内で、前後どちらかに「同じ語」がある所だけ（言い直し・書き直しの塊は拾わない）。"""
    a = _TOK.findall(orig); b = _TOK.findall(fixed); out = {}
    ops = difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes()
    for k, (tag, i1, i2, j1, j2) in enumerate(ops):
        if tag != "replace": continue
        if i2 - i1 > 3 or j2 - j1 > 3: continue
        has_ctx = (k > 0 and ops[k - 1][0] == "equal") or (k + 1 < len(ops) and ops[k + 1][0] == "equal")
        if not has_ctx: continue
        cand = list(zip(a[i1:i2], b[j1:j2])) if (i2 - i1 == j2 - j1 and i2 - i1 > 1) else [("".join(a[i1:i2]), "".join(b[j1:j2]))]   # 同じ語数なら1語ずつ組にする
        for wrong, right in cand:
            wrong, right = wrong.strip(), right.strip()
            while len(wrong) > 1 and len(right) > 1 and wrong[-1] == right[-1]: wrong, right = wrong[:-1], right[:-1]     # 語の頭・尻の同じ字を落とす（事情分→二乗分 は 事情→二乗）
            while len(wrong) > 1 and len(right) > 1 and wrong[0] == right[0]: wrong, right = wrong[1:], right[1:]
            if not wrong or not right or wrong.lower() == right.lower() or len(wrong) > 8 or len(right) > 8: continue   # 大文字小文字だけの差は読み直しの層の仕事
            if not re.search(r"[一-龥ぁ-んァ-ヶA-Za-z0-9]", wrong + right): continue
            out[(wrong, right)] = out.get((wrong, right), 0) + 1
    return out

def _yomikata(words):
    """漢字を含む語の読み（ひらがな）。出せなければ空。"""
    if not words: return {}
    try:
        r = subprocess.run(["swift", os.path.join(os.path.dirname(os.path.abspath(__file__)), "yomikata.swift"), *words], capture_output=True, text=True, timeout=60)
        return {l.split("\t")[0]: l.split("\t")[1].strip() for l in r.stdout.splitlines() if "\t" in l}
    except Exception: return {}

def _rebuild(d):
    agg = {}
    for cid, rec in d["カード別"].items():
        for p in rec["組"]:
            e = agg.setdefault((p["誤"], p["正"]), {"誤": p["誤"], "正": p["正"], "回数": 0, "最初": rec["at"], "最後": rec["at"], "カード": []})
            e["回数"] += p["回数"]; e["最初"] = min(e["最初"], rec["at"]); e["最後"] = max(e["最後"], rec["at"])
            if cid not in e["カード"]: e["カード"].append(cid)
    for e in agg.values(): e["状態"] = "有効" if e["回数"] >= RULE_MIN else "候補"
    d["組"] = sorted(agg.values(), key=lambda e: (-e["回数"], e["誤"]))
    need = sorted({e["正"] for e in d["組"] if re.search(r"[一-龥]", e["正"]) and not re.search(r"[A-Za-z0-9]", e["正"]) and e["正"] not in d["読み"]})
    if need: d["読み"].update({k: v for k, v in _yomikata(need).items() if v})
    return d

def learn(card_id, orig, fixed, teacher=None):
    """先生が直して送ったとき。戻り：このカードから取れた組（[{誤,正,回数}]）。teacher＝先生ID（無ければ学ばない）。"""
    if not teacher: return []
    ps = pairs_of(orig, fixed)
    with LOCK:
        d = _load(teacher); d.setdefault("読み", {})
        if ps: d["カード別"][card_id] = {"at": time.strftime("%Y-%m-%dT%H:%M:%S"), "組": [{"誤": w, "正": r, "回数": n} for (w, r), n in ps.items()]}
        else: d["カード別"].pop(card_id, None)
        _save(teacher, _rebuild(d))
    return [{"誤": w, "正": r, "回数": n} for (w, r), n in ps.items()]

def confirm(teacher, wrong, right, answer, src_id):
    """AI校正係の「ここは『二乗』？」への先生の1タップ。はい＝その組を1回数える／いいえ＝その組は二度と直さない・聞かない／打つ＝先生が打った語で組を作る（right にその語を渡す）。"""
    if not teacher: return None
    with LOCK:
        d = _load(teacher); d.setdefault("読み", {}); d.setdefault("否定", [])
        if answer == "いいえ":
            if [wrong, right] not in d["否定"]: d["否定"].append([wrong, right])
        elif answer in ("はい", "打つ"):
            d["カード別"]["Q:" + src_id] = {"at": time.strftime("%Y-%m-%dT%H:%M:%S"), "組": [{"誤": wrong, "正": right, "回数": 1}]}
        _save(teacher, _rebuild(d)); return summary(teacher)

def denied(teacher, wrong, right):
    return [wrong, right] in (_load(teacher).get("否定") or [])

def confirmed(teacher):
    """先生が確かめた（有効＝2回以上）組：{誤: 正}。"""
    return {e["誤"]: e["正"] for e in _load(teacher).get("組", []) if e["状態"] == "有効"}

def wrongs(teacher):
    return {e["誤"] for e in _load(teacher).get("組", [])}

def profile_entries(teacher=None):
    if off() or not teacher: return []
    d = _load(teacher); out = []; seen = set()
    for e in d.get("組", []):
        r = e["正"]
        if r in seen or not re.search(r"[一-龥ぁ-んァ-ヶ]", r) or re.search(r"[A-Za-z0-9]", r): continue
        yomi = d.get("読み", {}).get(r) or (r if re.fullmatch(r"[ぁ-んー]+", r) else "")
        if yomi: out.append(f"{r} {yomi}"); seen.add(r)
    return out[:MAX_PROFILE]

def merge_words(words, teacher=None):
    """渡された profileWords（「表記 読み|表記 読み」）に、その先生の帳の語を足す。同じ表記があれば足さない。"""
    add = profile_entries(teacher)
    if not add: return words
    have = [w for w in (words or "").split("|") if w.strip()]; heads = {w.split(" ")[0] for w in have}
    have += [w for w in add if w.split(" ")[0] not in heads]
    return "|".join(have)

_B = r"(?<=[A-Za-z0-9)）²＝=+＋\-−])|(?<=[A-Za-z0-9)）]の)|(?<=プラス)|(?<=マイナス)|(?<=イコール)|(?<=かける)"
_A = r"(?=[+＋\-−＝=²*/÷)）]|イコール|コール|分の)"
def fix(text, teacher=None):
    """その先生の有効な組を、数学の文脈のときだけ置き換える。戻り：(直した文, [{誤,正,回数}])。"""
    if off() or not text or not teacher or os.environ.get("ARE_KIKICHIGAI_NOFIX") == "1": return text, []      # NOFIX＝profileWordsだけ効かせる実測用
    done = []
    for e in sorted((e for e in _load(teacher).get("組", []) if e["状態"] == "有効"), key=lambda e: -len(e["誤"])):
        pat = re.compile(r"(?:(?:" + _B + ")" + re.escape(e["誤"]) + "|" + re.escape(e["誤"]) + _A + ")", re.I)
        text, n = pat.subn(e["正"], text)
        if n: done.append({"誤": e["誤"], "正": e["正"], "回数": n})
    return text, done

def fix_utts(utts, teacher=None):
    """授業の声の発話列に fix を当てる（元の文字は text_raw に残す）。"""
    for u in utts:
        t, done = fix(u.get("text", ""), teacher)
        if done: u["text_raw"] = u["text"]; u["text"] = t; u["聞き違い帳"] = done
    return utts

def summary(teacher):
    d = _load(teacher); ps = d.get("組", [])
    return {"先生": teacher, "組": len(ps), "有効": sum(1 for e in ps if e["状態"] == "有効"), "候補": sum(1 for e in ps if e["状態"] == "候補"), "profileWordsに足す語": len(profile_entries(teacher)), "直さない印": len(d.get("否定") or [])}

def teachers():
    base = os.path.dirname(path("x")); 
    return sorted({f[:-5].replace("_確認待ち", "") for f in os.listdir(base) if f.endswith(".json")}) if os.path.isdir(base) else []

@bp.get("/kikichigai")
def kikichigai():
    """クセ帳の数（先生ごと）。?teacher=先生ID で一覧つき。無ければ全員ぶんの合計と先生ごとの数。"""
    from flask import request
    t = request.args.get("teacher")
    if t: d = _load(t); return jsonify({**summary(t), "一覧": d.get("組", []), "読み": d.get("読み", {})})
    per = [summary(x) for x in teachers()]
    return jsonify({"組": sum(x["組"] for x in per), "有効": sum(x["有効"] for x in per), "候補": sum(x["候補"] for x in per), "先生ごと": per})
