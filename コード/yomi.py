"""読み直しの層：AmiVoiceの返し(表記・読み)を、授業（二次関数）の言葉だけの小さな規則で、式の記号に直す。
規則表＝あれピタ奥/読み直し規則.csv（読める・直せる）。規則は授業の台本の言い回しから先に決めた（聞き違いの例に合わせて選んでいない）。
辞書は他の研究の物を使わない（出どころ・利用許諾が未確認のため）。元の文字は必ず残す。
fix(text, words=None) → {"text":直した文, "text_raw":元の文, "applied":[{"id","回数"}], "記号化":式の記号になった回数}
  words=[{"w":表記,"r":読み(あれば)}]：読みが返っていれば 読み段(D) を先に使う。"""
import csv, os, re
CSV = os.environ.get("ARE_YOMI_CSV") or os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "読み直し規則.csv")
_RULES = None
def rules():
    global _RULES
    if _RULES is None:
        _RULES = []
        for r in csv.DictReader(open(CSV, encoding="utf-8")):
            _RULES.append({**r, "re": re.compile(r["パターン"]) if r["段"] == "表記" else None})
    return _RULES

def fix(text, words=None):
    raw = text; applied = {}; sym = 0
    rs = rules()
    if words and any(w.get("r") for w in words):            # 読み段：続く単語の読みをつなげて、規則の読みと同じなら、その範囲の表記を置き換える
        ws = [dict(w) for w in words]; dr = [r for r in rs if r["段"] == "読み"]; out = []; i = 0
        while i < len(ws):
            hit = None
            for r in dr:
                acc = ""
                for j in range(i, min(i + 8, len(ws))):
                    acc += ws[j].get("r") or ""
                    if acc == r["パターン"]: hit = (j, r); break
                    if not r["パターン"].startswith(acc): break
                if hit: break
            if hit and "".join(w["w"] or "" for w in ws[i:hit[0] + 1]) != hit[1]["置き換え"]:
                out.append({"w": hit[1]["置き換え"]}); applied[hit[1]["id"]] = applied.get(hit[1]["id"], 0) + 1; i = hit[0] + 1
            else: out.append(ws[i]); i += 1
        text = "".join(w["w"] or "" for w in out)
    for _ in range(3):                                       # 規則の順番に左右されないよう、変わらなくなるまで（最大3周）
        before = text
        for r in rs:
            if r["段"] != "表記": continue
            n = [0]
            def sub(m, r=r):
                n[0] += 1; return m.group(1).lower() if r["置き換え"] == "小文字" else r["置き換え"]
            text = r["re"].sub(sub, text)
            if n[0]:
                applied[r["id"]] = applied.get(r["id"], 0) + n[0]
                if r["種類"] == "記号": sym += n[0]
        if text == before: break
    return {"text": text, "text_raw": raw, "applied": [{"id": k, "回数": v} for k, v in applied.items()], "記号化": sym}
