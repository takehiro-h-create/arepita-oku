#!/usr/bin/env python3
"""あれピタ奥の本体：場面 → 教え帳 → 答え(一文ずつ場面つき) → 門番。
答える役と門番役は別々のAI呼び出し。結べない文は落とす。"""
import json, re, sys, os
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from ai import ask
from kiru import kiru

def _json(text):
    """最初の { から読めるところまで読む（前後の余計な文字や囲みを許す）。"""
    dec = json.JSONDecoder()
    for m in re.finditer(r"\{", text):
        try:
            return dec.raw_decode(text[m.start():])[0]
        except ValueError:
            continue
    return None

def scenes_text(scenes):
    out = []
    for s in scenes:
        out.append(f'【場面 {s["scene_id"]}】{s.get("見出し") or ""}({s["t_start"]}〜{s["t_end"]}秒・{s.get("lesson_label","")})')
        for l in s["lines"]:
            who = l.get("who", "先生"); pt = l.get("指す")
            tail = f' ←指す:{json.dumps(pt, ensure_ascii=False)}' if pt else ""
            out.append(f'  {who}: {l["text"]}{tail}')
        for b in s["board"]:
            if b.get("種類") == "直す": out.append(f'  板書(直す): {b.get("前")} → {b.get("後")}')
            elif b.get("内容"): out.append(f'  板書({b["種類"]}): {b["内容"]}')
    return "\n".join(out)

SYS_COMMON = ("あなたは塾の授業の記録だけを材料に働く。材料に無いことは足さない。一般の知識で補わない。"
"生徒の発言は先生の教えではない（生徒の間違い・質問は教えとして使わない。先生が直した後の正しい内容だけを使う）。出力は指定のJSONのみ。")

def make_notebook(scenes):
    """教え帳：先生の教え方を、場面つきの項目にまとめる（授業の夜）。"""
    user = (scenes_text(scenes) + "\n\n上の授業から、この先生の教え方の項目を作れ。"
            "各項目は先生が実際に言った・書いた事だけ。出力: "
            '{"items":[{"kind":"解き方|コツ|注意|言い回し","text":"...","scene_ids":["..."]}]}')
    for _ in range(2):
        out, rec = ask(SYS_COMMON, user, "教え帳")
        j = _json(out)
        if j and "items" in j: return j["items"], rec
    raise RuntimeError("教え帳のJSONが読めない: " + out[:200])

def prefix(scenes, notebook):
    """答える役と門番で同じ前置き（キャッシュに乗せる＝2回目の読みが速く安くなる）"""
    return "【教え帳】\n" + json.dumps(notebook, ensure_ascii=False) + "\n\n" + scenes_text(scenes)

def answer(question, scenes, notebook):
    user = (prefix(scenes, notebook) +
            f"\n\n生徒の質問: {question}\n\n"
            "上の授業の材料だけで、先生の言い方で答えを作れ。答えは短い文の並び。各文に kind を付ける："
            "「やり方」＝解き方・コツ・言い回し（必ず scene_ids に根拠の場面を入れる）／"
            "「当てはめ」＝生徒が出した数字で計算した文（from に、どのやり方の文(0始まりの番号)を当てはめたか）。"
            "材料に答えが無ければ sentences を空にし、no_material を true にする。\n"
            "【守ること】(1)各文の scene_ids は、その文の内容が実際に書かれている場面だけ。関係の薄い隣の場面は引かない。ただし答えに必要な場面が複数あるときは、同じ話題の場面を全部探して必要な物をすべて引く。"
            "(2)材料はこの先生の全部の授業（今年・去年・2年前・別の学年）から来る。場面の見出しにある授業の名前（例「去年の授業「…」」）が、いつの授業かの印。先頭に並ぶ「（お手本）」の場面は、先生が選んだ良い授業なので、同じ内容が複数の授業にあるときは先に使う。質問が「去年」「2年前」と時期を言うときは、その時期の授業を使う。時期を言わないときは、お手本があればお手本、なければ新しい授業を使い、別の授業の呼び方や手順を一つの文の中で混ぜない。答えの文に別の授業の内容を使ったときは、その文の text の頭に「去年の授業で先生は、」「2年前の授業で先生は、」のように、その文が根拠にした場面の授業の名前にある時期（去年／2年前／今年など）をそのまま使って付ける（時期を取り違えない）（今日の授業なら付けなくてよい）。質問が時期を言っていないときは、1つの答えは原則1つの授業（先頭に並ぶ、いちばん優先の授業）の場面だけで作り、今年と去年のように別の授業を混ぜない。別の授業を使うのは、いちばん優先の授業にその内容が無いときだけ。質問に「p.35の問3」のように教材のページ・問題番号があり、材料に「教材の索引」の場面が示されているときは、その場面を最優先で引く。"
            "(3)生徒が「さっきの〜」「授業の〜」と呼ぶ具体的な式・数字が授業の材料に実在しないときは、似た例を勝手に当てはめず no_material を true にする（生徒が新しい式を出して「これでやるとどうなる」と手順を聞くときは、手順を当てはめてよい）。(4)手順を聞かれたら、基本の手順だけでなく、条件が違うとき（a が 1 でないとき等）の手順も、書かれている場面を探して両方を答えに入れ、それぞれの場面を引く。「手順は一つだけ」「これしかない」のように唯一と言い切る文は作らない（条件が違うと手順が増えるため）。出力: "
            '{"no_material":false,"sentences":[{"text":"...","kind":"やり方","scene_ids":["..."]},'
            '{"text":"...","kind":"当てはめ","from":0}]}')
    for _ in range(2):
        out, rec = ask(SYS_COMMON, user, "答える")
        j = _json(out)
        if j and "sentences" in j: return j, rec
    raise RuntimeError("答えのJSONが読めない: " + out[:200])

GATE_MODEL = os.environ.get("ARE_GATE_MODEL", "sonnet")

def gate(ans, scenes, notebook):
    """門番：答えを作ったAIとは別の呼び出し。一文ずつ、結んだ場面に本当にその内容があるか。
    出力は「だめな文の番号」だけ（理由を書かせない＝書く量が減って速い）。"""
    user = (prefix(scenes, notebook) + "\n\nあなたは厳しい点検役になれ。\n【答えの文】\n" + json.dumps(ans["sentences"], ensure_ascii=False) +
            "\n\n各文について判定せよ。やり方の文＝結んだ場面の中に、その内容が書かれているか／"
            "当てはめの文＝from の文を数字に当てはめた計算として正しく、場面に無い新しい事実を足していないか。"
            "また、「手順は一つだけ」「これしかない」のように手順や方法が唯一だと言い切る文は、場面に別の場合の手順（a が 1 でないとき等）が書かれていれば、だめな文にする。"
            "だめな文の番号(0始まり)だけを返せ。全部よければ空。理由は書くな。出力: "
            '{"ng":[2]}')
    for _ in range(2):
        out, rec = ask(SYS_COMMON, user, "門番", model=GATE_MODEL)
        j = _json(out)
        if j and isinstance(j.get("ng"), list):
            n = len(ans["sentences"])
            if not all(isinstance(x, int) and not isinstance(x, bool) and 0 <= x < n for x in j["ng"]):
                continue   # 範囲外・数字でない番号は信用しない＝読み直し（2回続けば失敗＝答えを配らない）
            bad = set(j["ng"])
            return [{"i": i, "ok": i not in bad} for i in range(len(ans["sentences"]))], rec
    raise RuntimeError("門番のJSONが読めない: " + out[:200])

ONLY = re.compile(r"(手順|やり方|方法)は(ひとつ|一つ|1つ|1個)(だけ|しか|のみ)?(です|だ|で|。|$)|これしかない|それしかない|一つしかない")   # 唯一の言い切り（データ担当チーム監査）

def mech_check(sents, valid_ids):
    """機械の確認（AIを信じない）：やり方＝実在する場面を1つ以上引く／当てはめ＝やり方の文を指す。
    返す: 各文の None(合格) か 理由の文字列"""
    bad = []
    for i, s in enumerate(sents):
        if ONLY.search(s.get("text", "")):
            bad.append("手順が唯一だと言い切る文"); continue
        if s.get("kind") == "やり方":
            ids = s.get("scene_ids") or []
            bad.append(None if ids and all(x in valid_ids for x in ids) else "場面が空か存在しない")
        elif s.get("kind") == "当てはめ":
            f = s.get("from")
            ok = isinstance(f, int) and 0 <= f < len(sents) and sents[f].get("kind") == "やり方"
            bad.append(None if ok else "fromがやり方の文を指していない")
        else:
            bad.append("kindが不明")
    return bad

def judge_old(sents, scenes, notebook, ans):
    """前の門番（機械＋Sonnet・落とすだけ）。status は judge と同じ形。"""
    valid = {s["scene_id"] for s in scenes}; mech = mech_check(sents, valid); ver, r2 = gate(ans, scenes, notebook); ok = {v["i"]: v for v in ver}
    st = []
    for i in range(len(sents)):
        if mech[i]: st.append({"ok": False, "by": "機械", "reason": mech[i]})
        elif not ok.get(i, {}).get("ok"): st.append({"ok": False, "by": "門番AI", "reason": "門番AIがだめと判定"})
        else: st.append({"ok": True, "by": None, "reason": None})
    return st, [r2], {}

def run(question, scenes, notebook, mishuu=(), old=None):
    """戻り: (結果, 呼び出し記録の列)。結果.stats = made/no_ground_made/gate_dropped/kept ＋ 新しい門番の数字"""
    import monban
    if old is None: old = os.environ.get("ARE_MONBAN_OLD") == "1"
    ans, r1 = answer(question, scenes, notebook)
    if ans.get("no_material") or not ans["sentences"]:
        return {"sentences": [], "dropped": [], "card": {"送った先": "先生", "質問": question},
                "stats": {"made": 0, "no_ground_made": 0, "gate_dropped": 0, "kept": 0}}, [r1]
    cap = os.environ.get("ARE_MONBAN_CAPTURE")          # 測定用：答えの素を保存（前後の門番を同じ答えで比べるため）
    if cap:
        try: open(cap, "a", encoding="utf-8").write(json.dumps({"question": question, "ans": ans, "scenes": scenes, "notebook": notebook, "mishuu": sorted(mishuu)}, ensure_ascii=False) + "\n")
        except Exception: pass
    res = judged(ans, scenes, notebook, question, mishuu, old)
    return res["_result"], [r1] + res["_recs"]

def judged(ans, scenes, notebook, question, mishuu=(), old=False, use_codex=True):
    """答えの素に門番をかけて、配る文・落とした文・差し替えを作る（答える所を除いた全部＝測定でも使う）。"""
    import monban
    sents = ans["sentences"]
    if old: st, recs, xstats = judge_old(sents, scenes, notebook, ans)
    else: st, recs, xstats = monban.judge(sents, scenes, notebook, question, mishuu, use_codex)
    mech = [x["reason"] if x["by"] == "機械" else None for x in st]
    keep_idx, drop = [], []
    for i, s in enumerate(sents):
        if not st[i]["ok"]: drop.append({**s, "dropped_by": st[i]["by"], "reason": st[i].get("reason"), "gate": st[i], "i": i})
        else: keep_idx.append(i)
    # 当てはめが指すやり方の文が落ちていたら、その当てはめも落とす（連鎖）。繰り返して安定させる
    changed = True
    while changed:
        changed = False
        for i in list(keep_idx):
            if sents[i]["kind"] == "当てはめ" and sents[i]["from"] not in keep_idx:
                keep_idx.remove(i); drop.append({**sents[i], "dropped_by": "連鎖", "reason": "指すやり方の文が落ちた", "i": i}); changed = True
    # 穴を作らない：落とした文（門番が落としたもの）は、その場面の先生の原文に差し替える
    by = {s["scene_id"]: s for s in scenes}; quotes = {}; seen = set(); nrep = 0
    if not old:
        for d in sorted(drop, key=lambda x: x["i"]):
            if d["dropped_by"] in ("機械", "連鎖") and not [x for x in (d.get("scene_ids") or []) if x in by]: continue
            ids = [x for x in (d.get("scene_ids") or []) if x in by]
            if not ids and d["kind"] == "当てはめ" and isinstance(d.get("from"), int): ids = [x for x in (sents[d["from"]].get("scene_ids") or []) if x in by]
            if not ids or ids[0] in seen: continue
            q = monban.genbun(by[ids[0]], text=d["text"])
            if q: seen.add(ids[0]); quotes[d["i"]] = {"text": q, "kind": "原文", "scene_ids": [ids[0]], "差し替え": True, "落とした文": d["text"], "落とした理由": d["dropped_by"]}; nrep += 1
    order = sorted(set(keep_idx) | set(quotes))
    newno = {old_: new for new, old_ in enumerate(order)}           # 番号を詰め直す
    keep = []
    for old_ in order:
        if old_ in quotes: keep.append(quotes[old_]); continue
        s = dict(sents[old_]); s["gate"] = st[old_]
        if s["kind"] == "当てはめ": s["from"] = newno[s["from"]]
        keep.append(s)
    nkept = len(keep_idx); ins_log = []
    if not old and os.environ.get("ARE_MONBAN_NOENRICH") != "1":
        try: keep, ins_log = monban.enrich(keep, scenes)
        except Exception as e: ins_log = [{"error": type(e).__name__ + ": " + str(e)[:100]}]
    stats = {"made": len(sents), "no_ground_made": sum(1 for m in mech if m and "唯一" not in m), "only_dropped": sum(1 for m in mech if m and "唯一" in m),
             "gate_dropped": sum(1 for d in drop if d["dropped_by"] in ("門番AI", "計算", "言葉", "別会社")), "kept": nkept, "replaced": nrep, "差し込み": [x for x in ins_log if "error" not in x], "差し込み失敗": [x for x in ins_log if "error" in x], **xstats}
    if not old:
        stats["dropped_by"] = {k: sum(1 for d in drop if d["dropped_by"] == k) for k in ("機械", "計算", "言葉", "門番AI", "別会社", "連鎖")}
    split = [d for d in drop if d["dropped_by"] == "別会社"]
    return {"_result": {"sentences": keep, "dropped": drop, "card": None, "stats": stats, "割れた文": split}, "_recs": recs}

if __name__ == "__main__":
    d = json.load(open(sys.argv[1], encoding="utf-8")); sc = kiru(d)
    nb, rec = make_notebook(sc); print("教え帳", json.dumps(nb, ensure_ascii=False, indent=1), rec)
    for q in sys.argv[2:]:
        res, recs = run(q, sc, nb); print("\n質問:", q); print(json.dumps(res, ensure_ascii=False, indent=1)); print([r["sec"] for r in recs])
