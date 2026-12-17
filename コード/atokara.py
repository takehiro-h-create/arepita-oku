#!/usr/bin/env python3
"""あとから回す道（手なし）：書き上がった板書を「1枚」で読み、場所（枠）で線の時刻を拾い、単語の時刻で声を切り、
どの板書の説明かを決め、聞き違いを3段で直す。リアルタイムは不要（林さん12/13）。本番の取り込み（server.py）には入っていない別の入口。
段：①板書を1枚で読む(AI) ②枠に入る線を集めて時刻を付ける（枠に入らない線は数を出す） ③単語の時刻で声をかけらに切る
    ④かけら→板書を決める(AI) ⑤聞き違い 3段：(a)AIの案 (b)板書・前後で裏が取れた物は機械が直す (c)2つ目の耳(Apple)と一致したら採用
鍵が無い環境でも、AIの返事を保存した物(--replay)で全段が回る。"""
import os, re, json, sys, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ita_yomu

# ── 取る1枚を決める：書き上がった板書を、いつ取るか ─────────────────────────
def kiri_ban(strokes, page_events=()):
    """「書き上がった1枚」を取る時を決める。ページが替わる直前と授業の終わり。
    消した線は merge_strokes で既に除かれている＝取った時に残っている線が、その1枚。
    戻り：[{ページ, 線:[…], 取る時刻}]。ページ替えが無ければ1枚＝授業の終わり。線が無ければ []（壊れない）。"""
    if not strokes: return []
    marks = sorted(e["t"] for e in page_events if e.get("type") in ("page", "problem") and e.get("t") is not None)
    out = []; edges = [-1.0] + marks + [float("inf")]
    for n in range(len(edges) - 1):
        seg = [s for s in strokes if edges[n] < s["t"] <= edges[n + 1]]
        if not seg: continue
        out.append({"ページ": len(out) + 1, "線": seg, "取る時刻": max((s.get("t_end") or s["t"]) for s in seg)})
    return out

# ── ① 1枚で読む → 板書の枠 ─────────────────────────────────────────────
def _yc(b): return (b[1] + b[3]) / 2
def _iou(a, b):
    w = max(0, min(a[2], b[2]) - max(a[0], b[0])); h = max(0, min(a[3], b[3]) - max(a[1], b[1])); i = w * h
    u = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - i
    return i / u if u > 0 else 0
def shitsu(frames, orphans):
    """読みの出来を機械で測る：線が1本も入らない枠（読み間違い・幻）＋枠に入らない線。0なら良い読み"""
    return sum(1 for f in frames if f["本数"] == 0) + len(orphans)
def waku_dasu(readings):
    """読み取り（式・言葉・図、各 bbox 付き）→ 板書の枠 [{id, 種類, text, bbox}]。
    同じ行で、見出しの言葉（頂点・軸）は右隣の式と1つにする。図は1つの枠。"""
    sk = []
    for r in readings:                         # AIが同じ式を同じ場所に2回返す（読み違いの重複）→ 1つにする
        if not (r.get("bbox") and r.get("種類") in ("式", "言葉")): continue
        if any(q["種類"] == r["種類"] and q["text"] == r["text"] and _iou(q["bbox"], r["bbox"]) > 0.6 for q in sk): continue
        sk.append(r)
    sk.sort(key=lambda r: (round(_yc(r["bbox"]) / 0.04), r["bbox"][0]))
    frames = []; used = set()
    for i, r in enumerate(sk):
        if i in used: continue
        b = list(r["bbox"]); txt = r["text"]
        if r["種類"] == "言葉":
            for j in range(i + 1, len(sk)):
                q = sk[j]
                if j in used or q["種類"] != "式" or abs(_yc(q["bbox"]) - _yc(r["bbox"])) > 0.03: continue
                if 0 <= q["bbox"][0] - r["bbox"][2] <= 0.12:                 # 見出しの終わりと式の始まりが近い時だけ1つにする
                    txt += q["text"]; b = [min(b[0], q["bbox"][0]), min(b[1], q["bbox"][1]), max(b[2], q["bbox"][2]), max(b[3], q["bbox"][3])]; used.add(j)
                break
        frames.append({"種類": "式", "text": txt, "bbox": b, "_言葉だけ": r["種類"] == "言葉" and txt == r["text"]})
    def _in(a, b):          # a が b の中にどれだけ入っているか
        w = max(0, min(a[2], b[2]) - max(a[0], b[0])); h = max(0, min(a[3], b[3]) - max(a[1], b[1])); ar = (a[2] - a[0]) * (a[3] - a[1])
        return w * h / ar if ar > 0 else 0
    frames = [f for f in frames if not (f.pop("_言葉だけ") and any(g is not f and _in(f["bbox"], g["bbox"]) > 0.6 for g in frames))]   # 「頂点」だけの枠が、すでに「頂点(2,1)」に含まれていれば捨てる
    for f in frames: f.pop("_言葉だけ", None)
    for r in readings:
        if r.get("種類") == "図" and r.get("bbox") and not any(r.get(k) for k in ("頂点", "軸", "向き", "切片")):
            # 矢印・囲みなど、グラフの中身が無い小さな図は、同じ行で隣り合う式の一部（「⇒ y＝…」の矢印）
            near = [f for f in frames if abs(_yc(f["bbox"]) - _yc(r["bbox"])) < 0.03 and r["bbox"][2] >= f["bbox"][0] - 0.05 and r["bbox"][0] <= f["bbox"][2] + 0.05]
            if near:
                f = near[0]; f["bbox"] = [min(f["bbox"][0], r["bbox"][0]), min(f["bbox"][1], r["bbox"][1]), max(f["bbox"][2], r["bbox"][2]), max(f["bbox"][3], r["bbox"][3])]; r["_式に入れた"] = True; continue
        if r.get("種類") == "図" and r.get("bbox"):
            frames.append({"種類": "図", "text": "（図）" + "・".join(str(r[k]) for k in ("頂点", "軸", "向き", "切片") if r.get(k)), "bbox": list(r["bbox"]), **{k: r.get(k) for k in ("頂点", "軸", "向き", "切片", "点線あり", "色", "説明")}})
    for n, f in enumerate(sorted(frames, key=lambda f: (round(_yc(f["bbox"]) / 0.04), f["bbox"][0])), 1): pass
    frames = [f for f in frames]
    # 図は複数に読まれることがある → 重なる図は1つに
    zu = [f for f in frames if f["種類"] == "図"]; rest = [f for f in frames if f["種類"] != "図"]
    merged = []
    for f in sorted(zu, key=lambda f: f["bbox"][0]):
        for m in merged:
            if f["bbox"][0] <= m["bbox"][2] + 0.03 and f["bbox"][2] >= m["bbox"][0] - 0.03 and f["bbox"][1] <= m["bbox"][3] + 0.03 and f["bbox"][3] >= m["bbox"][1] - 0.03:
                m["bbox"] = [min(m["bbox"][0], f["bbox"][0]), min(m["bbox"][1], f["bbox"][1]), max(m["bbox"][2], f["bbox"][2]), max(m["bbox"][3], f["bbox"][3])]
                if len(f["text"]) > len(m["text"]): m.update({k: v for k, v in f.items() if k != "bbox"})
                break
        else: merged.append(dict(f))
    out = sorted(rest + merged, key=lambda f: (f["種類"] == "図", round(_yc(f["bbox"]) / 0.04), f["bbox"][0]))
    return [dict(f, id=f"K{n}") for n, f in enumerate(out, 1)]

def _ctr(s):
    a, b, c, d = ita_yomu._bbox(s); return (a + c) / 2, (b + d) / 2

def atsumeru(strokes, frames, pad=0.015):
    """各枠に入る線（中心が枠の中）を集め、書き始め〜終わりを付ける。枠に入らない線は黙って捨てず、数と一覧を返す。
    戻り：(frames+{線ID,本数,t,t_end}, 枠に入らない線[…])。重なる枠に入る線は、中心に近い枠へ。"""
    for f in frames: f["線ID"] = []
    orphans = []
    by0 = {s["id"]: s for s in strokes}
    def _d(f, cx, cy):
        x0, y0, x1, y1 = f["bbox"]; return max(x0 - cx, 0, cx - x1) + max(y0 - cy, 0, cy - y1)
    later = []
    for s in strokes:                          # ① 枠の中にちょうど入る線（どの枠にも入るなら、より近い枠）
        cx, cy = _ctr(s); ins = [f for f in frames if _d(f, cx, cy) == 0]
        near = [f for f in frames if 0 < _d(f, cx, cy) <= pad]
        if len(ins) == 1 and not near: ins[0]["線ID"].append(s["id"])         # ほかの枠の縁のすぐそばでない線は、そのまま
        elif ins: later.append((s, [(f, 0.0) for f in ins] + [(f, _d(f, cx, cy)) for f in near]))
        else: later.append((s, [(f, _d(f, cx, cy)) for f in frames if _d(f, cx, cy) <= pad * 3]))     # 縁の外でも、近い枠は候補（選ぶのは書いた時刻）
    def _tgap(f, t):                           # その枠で①のうちに決まった線の書いた時刻の範囲との差
        ts = [by0[i]["t"] for i in f["線ID"]]
        return 0.0 if not ts else (0.0 if min(ts) <= t <= max(ts) else min(abs(t - min(ts)), abs(t - max(ts))))
    for s, cands in later:                     # ② 枠の縁にまたがる・縁のすぐ外の線：書いた時刻が近い枠へ（同じ近さなら縁に近い枠）
        if cands: min(cands, key=lambda fd: (round(_tgap(fd[0], s["t"]) / 5), fd[1]))[0]["線ID"].append(s["id"])
        else:
            cx, cy = _ctr(s); orphans.append({"id": s["id"], "t": s["t"], "中心": [round(cx, 3), round(cy, 3)]})
    by = {s["id"]: s for s in strokes}
    for f in frames:
        ss = [by[i] for i in f["線ID"]]; f["本数"] = len(ss)
        f["t"] = round(min(s["t"] for s in ss), 2) if ss else None
        f["t_end"] = round(max((s.get("t_end") or s["t"]) for s in ss), 2) if ss else None
    return frames, orphans

def yomu_ichimai(strokes, outdir, size=(1600, 1200)):
    """線 → 1枚の画像 → 読み取り（AI）。戻り：(readings, 画像パス, 費用)"""
    os.makedirs(outdir, exist_ok=True); p = os.path.join(outdir, "ichimai.png")
    ita_yomu.shashin(strokes, None, size, p)
    d = ita_yomu.yomu(p, only_dark=False)
    rd = []
    for kind in ("式", "図", "言葉"):
        for it in d.get(kind, []): rd.append({**it, "種類": kind})
    return rd, p, (d.get("_rec") or {}).get("cost_usd")

# ── ③ 単語の時刻で声をかけらに切る ─────────────────────────────────────
GAP = 0.3; PUNCT_MIN = 5; LOW_C = 0.8      # 怪しい印の基準＝AI校正係と同じ（確からしさ<0.8＋その先生のクセ帳の語）。12/13 13:25まで 0.6
def kakera_ni(utts, gap=GAP, punct_min=PUNCT_MIN, low_c=LOW_C, wrong=()):
    """AmiVoice の単語（w・c・t_start・t_end）→ かけら [{id,t,e,tx,mark}]。
    切る所＝単語の間が gap 秒以上、または句読点（、。！？）の後で、そこまでが punct_min 字以上たまっている時（短い「はい。」は次へつなぐ）。
    mark＝確からしさ low_c 未満の語を【 】で囲んだ文（AIに「ここは怪しい」と伝える）。"""
    words = [w for u in utts for w in u.get("words", []) if w["w"] != "_"]
    out = []; cur = []
    for i, w in enumerate(words):
        cur.append(w); nxt = words[i + 1] if i + 1 < len(words) else None
        tx = "".join(x["w"] for x in cur)
        if nxt is None or nxt["t_start"] - w["t_end"] >= gap or (re.search(r"[、。！？]$", w["w"]) and len(tx) >= punct_min):
            mark = "".join(("【" + x["w"] + "】") if (((x.get("c") is not None and x["c"] < low_c) or x["w"] in wrong) and re.search(r"[ぁ-んァ-ン一-龥0-9]", x["w"])) else x["w"] for x in cur)
            out.append({"id": f"C{len(out) + 1:02d}", "t": round(cur[0]["t_start"], 2), "e": round(cur[-1]["t_end"], 2), "tx": tx, "mark": mark}); cur = []
    return out

# ── ④ かけら → どの板書の説明か（AI）＋ 聞き違いの案（AI） ─────────────────────────
def _span(f): return f"{round(f['t'])}〜{round(f['t_end'])}秒" if f.get("t") is not None else "（線なし）"

def _kuse_bun(kuse):
    if not kuse: return ""
    return "【この先生のクセ帳（音声認識がいつも間違える語→正しい語）】声にこの『間違える語』が出たら、聞き違いの疑いが強い：\n" + kuse + "\n\n"

def _shita_bun(shita):
    if not shita: return ""
    return "【下線】先生が前に書いた式の下に線を引いた時刻です（その式を指して話す合図。次に別の式を書き始めるか別の下線を引くまで、その式の話として扱う）：\n" + "\n".join(
        f"・{round(u['から'], 1)}秒に {u['板書']} の下に線（{round(u['から'], 1)}秒〜{(str(round(u['まで'], 1)) + '秒') if u['まで'] < 1e8 else '次まで'}）" for u in shita) + "\n\n"

def tanomi_bun(frames, kakera, reidai="", shita=(), kuse=""):
    """AIへの頼み文。板書（枠・時刻）と声（かけら・時刻）を見せ、(1)どの板書の説明か (2)聞き違いの案 を JSON で返させる。"""
    ban = "\n".join(f"{f['id']} {f['text']}　書いた時刻 {_span(f)}" for f in frames)
    koe = "\n".join(f"{k['id']} {k['t']}〜{k['e']}秒 {k['mark']}" for k in kakera)
    return ("数学の授業の記録です。\n【板書】は先生が書き上げた物と、書いた時刻（秒）。【声】は音声認識の結果を短いかけらに切った物で、時刻（秒）つき。"
            "【 】で囲んだ語は認識の確からしさが低い語です。\n先生は「書きながら／書いたあとで」その板書を説明します。次に書く物の前置きを先に言うこともあります。\n\n"
            "やること2つ：\n(1) 各かけらが、どの板書の説明かを K1〜 で決める。次に書く板書へ話を運ぶつなぎの一言（「ではまず、」「次に、」「その後、」「続けていくと」など）は、次に書く板書の説明として、その板書に結ぶ。授業の導入・あいさつ・雑談など、どの板書へも話が向かわない物だけを「なし」とする。時刻と意味の両方で判断する。"
            "1つの文を途中で別の板書に割らない（「次に〜」と話題が変わる所は割ってよい）。\n"
            "(2) 音声認識の聞き違い・言い直し・脱落だけを直す。直してよいのは、板書・前後の文・数学の内容から「こう言ったはず」と言える所だけ。"
            "言い回しを整えたり要約したりしない。根拠が弱い所は直さず kakushin を「低」にして挙げる。\n\n"
            "出力はJSONだけ（前置き・説明の文は書かない）：\n"
            '{"kakera":[{"id":"C01","k":"K1","naoshi":[{"moto":"元の語句","ato":"直した語句","konkyo":"板書|前後|数学|言い直し","kakushin":"高|中|低","riyuu":"20字以内"}]}]}\n'
            "k は板書のID か「なし」。naoshi は直す所が無ければ空の配列。全部のかけらを出す。\n\n"
            f"{reidai}{_kuse_bun(kuse)}{_shita_bun(shita)}【板書】\n{ban}\n\n【声】\n{koe}\n")

def ai_ask(prompt, model="sonnet", timeout=600):
    """claude -p で1回。戻り：(答えの文字, 費用$)。鍵・CLI が無ければ例外（試験では --replay の保存済みを使う）"""
    import subprocess
    r = subprocess.run(["claude", "-p", "--model", model, "--output-format", "json", "--tools", "", "--no-session-persistence", "--disable-slash-commands",
                        "--setting-sources", "", "--strict-mcp-config", "--system-prompt", "答えは指定のJSONだけ。"], input=prompt, capture_output=True, text=True, timeout=timeout, cwd=ita_yomu.SCRATCH)
    j = json.loads(r.stdout); return j.get("result", ""), j.get("total_cost_usd")

def parse_kimeru(txt):
    m = re.search(r"\{.*\}", txt or "", re.S)
    if not m: raise ValueError("AIの答えがJSONでない: " + (txt or "")[:120])
    d = json.loads(m.group(0)); return d["kakera"]

# ── ⑤ 聞き違い直し 3段 ───────────────────────────────────────────────
def _num(t):
    t = (t or "").replace("−", "-").replace("マイナス", "-").replace("プラス", "+").replace("イコール", "=").replace("＝", "=")
    return re.findall(r"\d+", t)

def dan_b(n, frame, frames):
    """(b) 板書に書いてある形・数字で裏が取れた直しだけ機械が採用。ato にある数字が、元の語句に無く、結んだ板書（なければ全板書）の文字に全部ある時。"""
    ban = "".join(f["text"] for f in ([frame] if frame else frames)) + "".join(f["text"] for f in frames if f["種類"] == "図")
    nb = _num(ban)
    new = [d for d in _num(n["ato"]) if d not in _num(n["moto"])]
    if new and all(d in nb for d in new) and _nz(re.sub(r"\d", "", n["ato"])) == _nz(n["moto"]): return True      # 数字を足しただけの直し（マイナスに→マイナス2に）。語が変わる案（このあたり→この1）は機械では直さない
    # 座標：声が「21」と数字を並べた物 → 板書の (2,1)
    m = re.search(r"\(\s*(\d)\s*,\s*(\d)\s*\)", n["ato"].replace("，", ","))
    return bool(m and (m.group(1) + m.group(2)) in "".join(_num(n["moto"])) and re.search(r"\(\s*%s\s*,\s*%s\s*\)" % (m.group(1), m.group(2)), ban))

def _nz(t):
    t = (t or "").replace("−", "-").replace("マイナス", "-").replace("プラス", "+").replace("＝", "=")
    return re.sub(r"[\s、。，,.　]", "", t)

def apple_text(apple, t0, t1, pad=0.5):
    """2つ目の耳（Macの音声認識）の、t0〜t1秒ぶんの文字"""
    return "".join(s["w"] for s in apple.get("segments", []) if t0 - pad <= s["t_start"] <= t1 + pad)

def dan_c(n, k, apple):
    """(c) 2つ目の耳と突き合わせ。戻り：'採用'（AIの案と同じ）｜'外れ'（元の語句と同じ＝AIの案は外れ）｜'決まらない'"""
    if not apple: return "決まらない"
    a = _nz(apple_text(apple, k["t"], k["e"])); ato = _nz(n["ato"]); moto = _nz(n["moto"])
    if ato and ato in a: return "採用"
    if moto and moto in a: return "外れ"
    return "決まらない"

def naoshi_san_dan(kakera, ans, frames, apple=None):
    """AIの案(a) → 機械で裏が取れたら直す(b) → 2つ目の耳(c)。戻り：[{かけら,moto,ato,段,状態,…}]。状態＝機械が直した／2つ目の耳で決まった／元のまま（案が外れ）／人へ回す"""
    byk = {k["id"]: k for k in kakera}; fr = {f["id"]: f for f in frames}; out = []
    for a in ans:
        for n in a.get("naoshi", []):
            k = byk.get(a["id"])
            if not k or _nz(n.get("moto")) == _nz(n.get("ato")): continue          # かけらが無い／直しになっていない案は数えない
            rec = {"かけら": a["id"], "t": k["t"], "元": n["moto"], "案": n["ato"], "AIの根拠": n.get("konkyo"), "AIの確信": n.get("kakushin"), "板書": a.get("k")}
            if dan_b(n, fr.get(a.get("k")), frames): rec.update(段="b", 状態="機械が直した")
            else:
                c = dan_c(n, k, apple)
                rec.update(段="c", 状態={"採用": "2つ目の耳で決まった", "外れ": "元のまま（AIの案が外れ）", "決まらない": "人へ回す"}[c])
            out.append(rec)
    out += dan_e(kakera, frames, apple, out)
    return out

def dan_e(kakera, frames, apple, have=()):
    """2つ目の耳との食い違い（AIの案が無くても）：かけらと Apple の聞き取りが、前後4字以上同じで間の1〜2字だけ違い、
    Apple 側に板書に出てくる数字があり、AmiVoice 側には数字が無い時、その数字に直す（例『マイナスに、そのマイナス2』→『マイナス2、そのマイナス2』）。戻り：[{かけら,t,元,案,段:"e",状態:"機械が直した"}]"""
    import difflib
    at = (apple or {}).get("text") if isinstance(apple, dict) else apple
    if not at: return []
    nb = set(re.findall(r"\d", _nz(" ".join(f.get("text", "") for f in frames)))); out = []
    at = at.replace("−", "マイナス").replace("-", "マイナス")
    for k in kakera:
        x = (k.get("tx") or "").replace("【", "").replace("】", "").replace("−", "マイナス")
        if len(x) < 6 or any(h["かけら"] == k["id"] for h in have): continue
        sm = difflib.SequenceMatcher(None, x, at, autojunk=False); m = sm.find_longest_match(0, len(x), 0, len(at))
        if m.size < 6: continue
        lo = max(0, m.b - m.a - 6); w = at[lo: m.b - m.a + len(x) + 6]
        ops = difflib.SequenceMatcher(None, x, w, autojunk=False).get_opcodes()
        nxt = next((y.get("tx", "").replace("【", "").replace("】", "") for y in kakera if y["t"] > k["t"]), "")      # 次のかけら（かけらの終わりで切れた時の右側の確かめ）
        for i, (tag, i1, i2, j1, j2) in enumerate(ops):
            if tag != "replace" or i2 - i1 > 2 or i == 0: continue
            if ops[i - 1][0] != "equal" or ops[i - 1][2] - ops[i - 1][1] < 4: continue
            if i == len(ops) - 1:                                   # かけらの終わりの1〜2字：Apple の同じ長さの所が数字で、その後ろが次のかけらの頭と同じ
                a_ = x[i1:i2]; b_ = w[j1:j1 + (i2 - i1)]
                if not (nxt and w[j1 + len(a_):].startswith(nxt[:3])): continue
            else:
                if j2 - j1 > 2 or ops[i + 1][0] != "equal" or ops[i + 1][2] - ops[i + 1][1] < 4: continue
                a_, b_ = x[i1:i2], w[j1:j2]
            if re.search(r"[一二三四五六七八九]", a_): continue                 # 漢数字(一番)とアラビア数字(1番)は同じ意味＝直さない
            if re.search(r"\d", _nz(a_)) or not re.search(r"\d", _nz(b_)) or not all(d in nb for d in re.findall(r"\d", _nz(b_))): continue
            L = x[max(0, i1 - 3):i1]; R = x[i2:i2 + 3]
            out.append({"かけら": k["id"], "t": k["t"], "元": L + a_ + R, "案": L + b_ + R, "AIの根拠": "2つ目の耳の聞き取りと食い違い（板書に出る数字）", "AIの確信": None, "板書": None, "段": "e", "状態": "機械が直した"})
    return out

# ── 採点：声の行 → どの板書か ───────────────────────────────────────────
def gyo_no_ban(lines, kakera, ans):
    """声の行（[{行ID,t,t_end}]）ごとに、その時間に入るかけらの板書の多数決（「なし」は数えない）。戻り：{行ID: 板書ID|None}"""
    ak = {a["id"]: a.get("k") for a in ans}; out = {}
    for ln in lines:
        cnt = {}
        for k in kakera:
            mid = (k["t"] + k["e"]) / 2
            if ln["t"] <= mid < ln["t_end"] and ak.get(k["id"]) not in (None, "なし"): cnt[ak[k["id"]]] = cnt.get(ak[k["id"]], 0) + (k["e"] - k["t"])
        out[ln["行ID"]] = max(cnt, key=cnt.get) if cnt else None
    return out

def hazusu(frames):
    """線が1本も入らない枠（読みの幻）を外す。戻り：(残す枠, 外した枠)。外した物は michi が結果に記録する。"""
    return [f for f in frames if f.get("本数", 0) > 0], [f for f in frames if f.get("本数", 0) == 0]

def mukeru(truth, frames):
    """採点の正解を『その時刻に書かれた板書』で当てる。truth の値が数（その板書を書き始めた秒）なら、書き始めが一番近い（線のある）枠の id に直す。
    文字（'K3' など）ならそのまま。読みの回ごとに枠の番号がずれても（線0本の枠が増える等）採点が狂わないようにする。"""
    fr = [f for f in frames if f.get("t") is not None and f.get("本数", 1) > 0]
    out = {}
    for k, v in truth.items():
        out[k] = (min(fr, key=lambda f: abs(f["t"] - v))["id"] if fr else None) if isinstance(v, (int, float)) else v
    return out

def saiten(got, truth):
    ok = sum(1 for k, v in truth.items() if got.get(k) == v); none = sum(1 for k in truth if got.get(k) is None)
    return {"正": ok, "誤": len(truth) - ok - none, "未": none}

# ── 端から端まで1本の道 ──────────────────────────────────────────────────
def sec(t):
    if isinstance(t, (int, float)): return float(t)
    p = [float(x) for x in str(t).split(":")]; return sum(v * 60 ** i for i, v in enumerate(reversed(p)))

def _save(p, o): json.dump(o, open(p, "w", encoding="utf-8"), ensure_ascii=False, indent=1)

# ── 下線：先生が『前に書いた式を指して話す』時に、その式の下へ引く線（林さん12/13 12:55の工夫）。素直な形で始めた＝実物が来てから直す
SHITA_MIN_W = 0.05; SHITA_STRAIGHT = 1.2; SHITA_SLOPE = 0.12; SHITA_DOWN = 0.07; SHITA_OVERLAP = 0.5; SHITA_AFTER = 0.5
def _bb(s):
    xs = [p[0] for p in s["pts"]]; ys = [p[1] for p in s["pts"]]; return min(xs), min(ys), max(xs), max(ys)
def _yoko_sen(s):
    """横長でほぼまっすぐな1本の線か。"""
    if len(s["pts"]) < 2: return False
    x0, y0, x1, y1 = _bb(s); w = x1 - x0
    if w < SHITA_MIN_W or (y1 - y0) > max(0.012, w * SHITA_SLOPE): return False
    L = sum(((a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2) ** 0.5 for a, b in zip(s["pts"], s["pts"][1:])); ch = ((s["pts"][0][0] - s["pts"][-1][0]) ** 2 + (s["pts"][0][1] - s["pts"][-1][1]) ** 2) ** 0.5
    return ch > 0     # 道のりの比は見ない：iPadは同じ点を重ねて再送する(実物で1本が730点・道のりが数倍になり、まっすぐな赤線が落ちた)。平らな箱に収まっていれば十分
def _akai(s):
    """赤い線か（佐々木さんは下線を『文字と区別するために』赤で引く＝12/13 15:22の答え）。#d00 などの赤。"""
    c = str(s.get("color") or "").lstrip("#").lower()
    if len(c) == 3: c = "".join(ch * 2 for ch in c)
    try: r, g, b = int(c[0:2], 16), int(c[2:4], 16), int(c[4:6], 16)
    except Exception: return False
    return r >= 0xB0 and g <= 0x70 and b <= 0x70
def _akai_yoko(s):
    """赤い横長の水平線か（幅は短くてよい＝実物で0.036の下線があった）。"""
    if len(s["pts"]) < 2 or not _akai(s): return False
    x0, y0, x1, y1 = _bb(s); w = x1 - x0
    return w >= 0.02 and (y1 - y0) <= max(0.012, w * SHITA_SLOPE)
def _kyori(b, c):
    """2つの箱(x0,y0,x1,y1)の隔たり(重なっていれば0)。"""
    dx = max(c[0] - b[2], b[0] - c[2], 0); dy = max(c[1] - b[3], b[1] - c[3], 0); return (dx * dx + dy * dy) ** 0.5

def shita_sen(strokes):
    """下線を見分ける。下線＝すでに書き終えた式(かたまり)の真下・近くに、後から引かれた横長のまっすぐな線で、その式の横幅の半分以上にかかる物。
    戻り：(下線[{id,t,t_end,線ID(対象の式の線)}], 下線を除いた線)。式の中の分数の線・図の軸は、下線にしない（かたまりの時間の中・式の下でない）。"""
    cand = [s for s in strokes if _yoko_sen(s) or _akai_yoko(s)]; cid = {s["id"] for s in cand}; rest = [s for s in strokes if s["id"] not in cid]
    clusters = []
    for seg in ita_yomu.kugiru(rest):
        if len(seg) < 3: continue
        bb = [_bb(x) for x in seg]; clusters.append({"ids": [x["id"] for x in seg], "t1": max((x.get("t_end") or x["t"]) for x in seg), "bb": (min(b[0] for b in bb), min(b[1] for b in bb), max(b[2] for b in bb), max(b[3] for b in bb))})
    out = []; gone = set()
    for s in sorted(cand, key=lambda s: s["t"]):
        x0, y0, x1, y1 = _bb(s); w = x1 - x0; best = None
        if _akai_yoko(s):                      # 赤い横線＝下線（色が先・幅と真下の条件は見ない）。結ぶ先＝書き終えた式のうち線に一番近い物（上でも下でも）
            cs = [c for c in clusters if c["t1"] <= s["t"] - SHITA_AFTER]
            if cs:
                c = min(cs, key=lambda c: (_kyori((x0, y0, x1, y1), c["bb"]), -max(0, min(x1, c["bb"][2]) - max(x0, c["bb"][0]))))
                out.append({"id": s["id"], "t": s["t"], "t_end": s.get("t_end") or s["t"], "線ID": c["ids"], "赤": True}); gone.add(s["id"])
            continue
        for c in clusters:
            if c["t1"] > s["t"] - SHITA_AFTER: continue                          # その式の書き終わりより後
            cx0, cy0, cx1, cy1 = c["bb"]; ov = min(x1, cx1) - max(x0, cx0); dy = (y0 + y1) / 2 - cy1
            if ov < SHITA_OVERLAP * w or ov < SHITA_OVERLAP * (cx1 - cx0) or not (-0.02 <= dy <= SHITA_DOWN): continue
            if best is None or dy < best[0]: best = (dy, c)
        if best: out.append({"id": s["id"], "t": s["t"], "t_end": s.get("t_end") or s["t"], "線ID": best[1]["ids"]}); gone.add(s["id"])
    return out, [x for x in strokes if x["id"] not in gone]

def shita_kukan(shita, frames):
    """下線ごとに『どの板書の下か』と『その式の話とする間（から〜まで）』を決める。間＝下線の時刻から、次に（別の式を書き始める／別の下線を引く）まで。
    下線を引いた時に別の式を書いている最中なら、その式を書き終えるまで（そのあとの話は書いた式のほう）。"""
    fr = [f for f in frames if f.get("t") is not None]; out = []; shita = sorted(shita, key=lambda u: u["t"])
    for i, u in enumerate(shita):
        tgt = max(fr, key=lambda f: len(set(f.get("線ID") or []) & set(u["線ID"])), default=None)
        if not tgt or not set(tgt.get("線ID") or []) & set(u["線ID"]): continue
        ends = [x["t"] for x in shita[i + 1:]] + [f["t"] for f in fr if f["t"] > u["t"] and f["id"] != tgt["id"]] + [f["t_end"] for f in fr if f["t"] <= u["t"] <= f["t_end"] and f["id"] != tgt["id"]]
        out.append({"t": u["t"], "板書": tgt["id"], "から": u["t"], "まで": min(ends) if ends else 1e9, "線": u["id"]})
    return out
def shita_kime(k, shita):
    """かけら k の始めが、下線の『から〜まで』に入っていれば、その板書ID。"""
    r = None
    for u in shita or []:
        if u["から"] <= k["t"] < u["まで"]: r = u["板書"]
    return r

def michi(ita_events, words, out, apple=None, lines=None, truth=None, replay=False, model="sonnet", reuse_read=False, tries=3, reidai="", teacher=None):
    """手なしの道。ita_events＝板書の出来事、words＝AmiVoice の単語の時刻(utts)、apple＝2つ目の耳、lines＝採点用の声の行、truth＝{行ID:板書ID}
    replay=True なら、out の保存済みのAIの返事を使う（鍵なし・0円）。戻り：結果 dict（out/結果.json にも保存）"""
    os.makedirs(out, exist_ok=True); cost = 0.0; res = {"段": {}}
    strokes = ita_yomu.merge_strokes(ita_events, []); pages = [e for e in ita_events if e.get("type") in ("page", "problem")]
    shita_raw, strokes = shita_sen(strokes)       # 下線は、板書のかたまりにしない（枠を作る前に外す）
    bans = kiri_ban(strokes, pages); frames = []; orphans = []
    tries_log = []
    for b in bans:
        rp = os.path.join(out, f"読み_p{b['ページ']}.json"); best = None
        for n in range(1, (1 if (replay or reuse_read) else tries) + 1):
            if replay or (reuse_read and os.path.exists(rp)): rd = json.load(open(rp, encoding="utf-8"))
            else: rd, _, c = yomu_ichimai(b["線"], out); cost += c or 0; _save(os.path.join(out, f"読み_p{b['ページ']}_試{n}.json"), rd)
            fr = waku_dasu(rd)
            for f in fr: f["ページ"] = b["ページ"]; f["id"] = f["id"] if b["ページ"] == 1 else f"p{b['ページ']}{f['id']}"
            fr, orph = atsumeru(b["線"], fr); q = shitsu(fr, orph); tries_log.append({"ページ": b["ページ"], "試": n, "悪い点": q})
            if best is None or q < best[0]: best = (q, rd, fr, orph)
            if q == 0: break                      # 線の入らない枠・入らない線が無ければ、この読みで決める。あれば読み直す（上限 tries 回）
        _save(rp, best[1]); frames += best[2]; orphans += best[3]
    frames, gost = hazusu(frames)          # 線が1本も入らない枠（読みの幻）は結ぶ前に外す＝生徒の画面に空の場面が出ない。外した物は記録する
    res["段"]["①板書を1枚で読む"] = {"取った枚数": len(bans), "読んだ回数と出来": tries_log, "板書の枠": len(frames), "読めた式": sum(1 for f in frames if f["種類"] == "式"), "読めた図": sum(1 for f in frames if f["種類"] == "図")}
    res["段"]["②枠に線を集める"] = {"線": len(strokes), "枠に入った線": sum(f["本数"] for f in frames), "枠に入らない線": len(orphans), "入らない線の一覧": orphans,
                              "線0本の枠を外した": [{"id": f["id"], "text": f.get("text")} for f in gost],
                              "枠": [{k: f[k] for k in ("id", "種類", "text", "本数", "t", "t_end")} for f in frames]}
    shita = shita_kukan(shita_raw, frames); res["段"]["下線"] = {"見つけた": len(shita_raw), "式に結んだ": len(shita), "一覧": shita}
    # 12/14 林さんの正解で比べた結果、下線を『結び先の決め・AIへの頼み文の一行』に使うと当たりが下がった(1本目 22/22→15/22・2本目 29/31→26/31・3本目 変わらず/初期値−1・正解が下線の式だったのは17件中0)。足した決めを戻す＝既定は使わない。
    # 下線の見分け(赤い横線)と記録(本数・時刻・どの式の下か)は残す。比べる試験の時だけ ARE_下線を使う=1 で結びに使える。
    shita_rec = shita; res["段"]["下線"]["結びに使う"] = (os.environ.get("ARE_下線を使う") == "1")
    if not res["段"]["下線"]["結びに使う"]: shita = []
    kuse_txt = ""; wr = ()
    if teacher is not None:                  # 先生が分かっている時（空文字＝先生が空：校正は走らせず、その旨を記録）。None＝校正の道を使わない（試験など）
        try:
            import kosei, kikichigai
            words, kr = kosei.atokara(words, teacher, frames, out, {"kind": "lesson", "id": os.path.basename(os.path.dirname(os.path.abspath(out)))})
            if teacher:
                wr = kikichigai.wrongs(teacher); kz = kikichigai._load(teacher).get("組", [])
                kuse_txt = "\n".join(f"・{e['誤']}→{e['正']}（{e['回数']}回{'・確認済み' if e['状態'] == '有効' else ''}）" for e in kz)
        except Exception as e: kr = {"状態": "校正でエラー：" + type(e).__name__ + " " + str(e)[:80]}
        res["段"]["校正"] = kr
    kakera = kakera_ni(words, wrong=wr); _save(os.path.join(out, "kakera.json"), kakera)
    res["段"]["③声をかけらに切る"] = {"かけら": len(kakera)}
    prompt = tanomi_bun([f for f in frames if f["t"] is not None], kakera, reidai, shita, kuse_txt); open(os.path.join(out, "頼み文.txt"), "w", encoding="utf-8").write(prompt)
    ap = os.path.join(out, "AIの答え.json")
    if replay: raw = open(ap, encoding="utf-8").read()
    else:
        raw, c = ai_ask(prompt, model); cost += c or 0
        if os.path.exists(ap):                       # 取り込みをやり直した時：前の答えを残し、前の答えとの違いを記録する
            try:
                old = {a["id"]: a.get("k") for a in parse_kimeru(open(ap, encoding="utf-8").read())}; new = {a["id"]: a.get("k") for a in parse_kimeru(raw)}
                diff = [{"かけら": i, "前": old.get(i), "今": new.get(i)} for i in sorted(set(old) | set(new)) if old.get(i) != new.get(i)]
                import shutil; stamp = time.strftime("%Y%m%d_%H%M%S"); shutil.copy2(ap, ap + ".前_" + stamp)
                _save(os.path.join(out, "AIの答え_やり直しの違い.json"), {"いつ": stamp, "違い": diff, "件数": len(diff)})
            except Exception: pass
        open(ap, "w", encoding="utf-8").write(raw)
    ans = parse_kimeru(raw)
    res["段"]["④板書を決める"] = {"決めたかけら": len(ans), "板書に結んだ": sum(1 for a in ans if a.get("k") not in (None, "なし"))}
    nao = naoshi_san_dan(kakera, ans, frames, apple); _save(os.path.join(out, "聞き違い.json"), nao)
    cnt = {}
    for n in nao: cnt[n["状態"]] = cnt.get(n["状態"], 0) + 1
    res["段"]["⑤聞き違い直し"] = {"AIの案": len(nao), **cnt, "一覧": nao}
    if lines and truth:
        truth = mukeru(truth, frames)
        got = gyo_no_ban(lines, kakera, ans); res["段"]["採点"] = {**saiten(got, truth), "行ごと": {k: [truth[k], got.get(k)] for k in truth}}
    hh = hata(kakera, ans, frames, nao, orphans, min((x["悪い点"] for x in tries_log), default=0) if tries_log and not any(x["悪い点"] == 0 for x in tries_log[-1:]) else 0)
    res["段"]["門番の旗"] = {"旗のかけら": len(hh["かけら"]), "かけら全部": len(kakera), "人へ回す聞き違い": len(hh["聞き違い"]), "読みの旗": hh["読み"]}
    res["内部"] = {"下線": shita, "下線の記録": shita_rec, "枠": frames, "かけら": kakera, "AIの板書決め": ans, "聞き違い": nao, "旗": hh, "枠に入らない線": orphans}
    res["費用$"] = round(cost, 4); _save(os.path.join(out, "結果.json"), res); return res

# ── 人の門番：機械が「怪しい」と分かる所（正解は使わない） ─────────────────────────
MAE = 4.0
JIKOKU_LIMIT = 30.0; JIKOKU_FUTURE = 2.5
def jikoku_dake(kakera, frames, limit=JIKOKU_LIMIT, future=JIKOKU_FUTURE):
    """AIを使わない『時刻だけの決まり』：かけらを、書いた時刻が一番近い板書へ（これから書く板書は遠く数える・limit秒を超えたら「なし」）。戻り：{かけらID: 板書ID|'なし'}"""
    out = {}
    for k in kakera:
        best = None
        for f in frames:
            if f.get("t") is None: continue
            if k["e"] >= f["t"] and k["t"] <= f["t_end"]: d = 0.0                      # 書いている間
            elif k["t"] > f["t_end"]: d = k["t"] - f["t_end"]                            # 書いたあとの説明
            else: d = (f["t"] - k["e"]) * future                                       # 書く前の前置き
            if best is None or d < best[0]: best = (d, f["id"])
        out[k["id"]] = best[1] if best and best[0] <= limit else "なし"
    return out

def hata(kakera, ans, frames, naoshi, orphans=(), ban_shitsu=0):
    """旗を立てる。(a)時刻だけの決まりとAIの判断が食い違う (b)読みの出来が悪い（線が入らない枠・入らない線）→読み全体に旗 (c)聞き違いで『人へ回す』。
    戻り：{'かけら':{id:[理由…]}, '聞き違い':[…人へ回す], '読み':理由|None, '時刻だけ':{id:板書}}"""
    jd = jikoku_dake(kakera, frames); ak = {a["id"]: a.get("k") for a in ans}; fl = {}
    for k in kakera:
        if ak.get(k["id"]) != jd[k["id"]]: fl.setdefault(k["id"], []).append(f"時刻だけの決まりは{jd[k['id']]}・AIは{ak.get(k['id'])}")
    for k in kakera:            # (d) 次の板書を書き始める直前(MAE秒以内)に終わるかけら＝前置きかもしれない（「続けていくと」など）。今の結び先がその板書でなければ旗
        for f in frames:
            if f.get("t") is not None and 0 <= f["t"] - k["e"] <= MAE and ak.get(k["id"]) != f["id"]:
                fl.setdefault(k["id"], []).append(f"次の板書{f['id']}を書き始める{round(f['t'] - k['e'], 1)}秒前に終わる＝前置きかも（AIは{ak.get(k['id'])}・時刻だけは{jd[k['id']]}）")
    return {"かけら": fl, "聞き違い": [n for n in naoshi if n["状態"] == "人へ回す"],
            "読み": (f"読みの悪い点{ban_shitsu}（線が入らない枠・枠に入らない線）" if ban_shitsu else None), "時刻だけ": jd}


# ── 先生の確かめ（人の門番）と、本体への反映 ─────────────────────────────────
def kakunin_load(dirp):
    p = os.path.join(dirp, "確かめ.json")
    return json.load(open(p, encoding="utf-8")) if os.path.exists(p) else {"かけら": {}, "聞き違い": {}, "確かめた": []}

def kakunin_save(dirp, d): _save(os.path.join(dirp, "確かめ.json"), d)

def _apply(tx, moto, ato):
    return tx.replace(moto, ato, 1) if moto and moto in tx else tx

def saishuu(res, kakunin=None, teacher=None, lid=None, kuse=None, ng_lid=None):
    """最終の結び先と本文。優先：先生の決め ＞ 先生の帳で同じ決めを重ねた形 ＞ AIの答え（授業ごとに保存した物・読み直しても同じ） ＞ 時刻だけの決まり（AIが答えを返さなかった・板書を選べなかった行の落ち先）。旗はAIと時刻が割れた行（今まで通り）。
    聞き違い：機械が直した・2つ目の耳で決まったは直す／人へ回す・元のまま は直さない／先生が決めたらそれが勝つ。
    戻り：[{id,t,e,板書,本文,元,旗:[…],先生が決めた:bool}]"""
    kk = kakunin or {"かけら": {}, "聞き違い": {}}; I = res["内部"]; jd = I["旗"]["時刻だけ"]; out = []
    ai_map = {a["id"]: a.get("k") for a in I.get("AIの板書決め", [])}; fids = {f["id"] for f in I["枠"] if f.get("t") is not None}
    nao = {}
    for n in I["聞き違い"]: nao.setdefault(n["かけら"], []).append(n)
    for k in I["かけら"]:
        t = k["tx"]; dec = kk["かけら"].get(k["id"])
        for n in nao.get(k["id"], []):
            d = (kk["聞き違い"].get(f"{k['id']}:{n['元']}") or {})
            if d.get("決め") == "元のまま": continue
            if d.get("決め") == "採用": t = _apply(t, n["元"], n["案"]); continue
            if d.get("決め") == "直す": t = _apply(t, n["元"], d.get("text") or n["元"]); continue
            if n["状態"] in ("機械が直した", "2つ目の耳で決まった"): t = _apply(t, n["元"], n["案"])
        sh_b = None if dec else shita_kime(k, I.get("下線"))
        ai_b = ai_map.get(k["id"]); ai_ok = ai_b == "なし" or ai_b in fids                         # AIが答えを返さなかった・板書でない物を選んだ行は、時刻だけの決まりに落とす
        ban = (dec or {}).get("板書") or (ai_b if ai_ok else jd[k["id"]]); moto = "先生の決め" if dec else ("AIの答え" if ai_ok else "時刻だけ（AIの答えなし）")
        hata_ = list(I["旗"]["かけら"].get(k["id"], [])); tomo = False
        if sh_b and sh_b in fids:                                                       # 先生の下線：先生の決めの次・帳やAIの前
            ban = sh_b; moto = "下線"; tomo = False
            if sh_b != ai_b: hata_.append(f"先生の下線に合わせました（{sh_b}の下に線が引かれた間の話）")
        elif teacher and not dec and k["id"] not in kk.get("確かめた", []):       # 先生の帳：同じ形で同じ向きに2回以上決めていたら、機械が先にその向きで結ぶ（旗は立てたまま・1タップで済む）
            import musubi_kuse
            y = musubi_kuse.yosoku(teacher, k, I["枠"], kuse, ng_lid)
            if y and y["板書"] != ban: ban = y["板書"]; tomo = True; moto = "先生の帳"; hata_.append(f"先生の前の決めに合わせました（同じ形で『{y['向き']}』と{y['件数']}回決めていた）")
        out.append({"id": k["id"], "t": k["t"], "e": k["e"], "板書": ban, "本文": t, "元": k["tx"],
                    "旗": hata_, "先生が決めた": bool(dec) or k["id"] in kk.get("確かめた", []), "帳で合わせた": tomo,
                    "AI": ai_b, "時刻": jd[k["id"]], "初期の選び": moto})
    return out

def _mmss(t): t = int(t); return f"{t // 60}:{t % 60:02d}"

def hanei_script(old_lesson, res, kakunin=None):
    """最終の結び先から、本体の台本（台本係チームの形）を作り直す：場面＝板書ごと（前置きは最初の場面）・行＝同じ板書にまとまった声・板書＝活字に直した式。"""
    fin = saishuu(res, kakunin, old_lesson.get("teacher_id") or old_lesson.get("先生"), old_lesson.get("lesson_id")); frames = [f for f in res["内部"]["枠"] if f.get("t") is not None]; fr = {f["id"]: f for f in frames}
    order = ["なし"] + [f["id"] for f in sorted(frames, key=lambda f: f["t"])]
    scene_of = {}; cur = "なし"
    for i, f in enumerate(fin):                      # 「なし」は直前の板書の場面に入れる（最初の前置きは前置きの場面）
        if f["板書"] != "なし": cur = f["板書"]
        scene_of[f["id"]] = cur if f["板書"] == "なし" else f["板書"]
    sc_nums = {b: f"S{n + 1:02d}" for n, b in enumerate(order) if any(scene_of[x["id"]] == b for x in fin)}
    sc_nums = {b: f"S{n + 1:02d}" for n, b in enumerate(b for b in order if b in sc_nums)}
    lines = []; scenes = {}
    for f in fin:
        b = scene_of[f["id"]]; n = sc_nums[b]
        if lines and lines[-1]["場面番号"] == n:
            lines[-1]["言葉"] += f["本文"]; lines[-1]["_ids"].append(f["id"]); continue
        ln = {"行ID": f"A{len(lines) + 1:03d}", "話す人": "先生", "言葉": f["本文"], "板書": [], "指す": None, "場面番号": n, "印": [], "t": _mmss(f["t"]), "_t": f["t"], "_b": f["板書"], "_ids": [f["id"]]}
        if b != "なし" and b in fr and b not in scenes:
            ln["板書"] = [{"する": "書く", "中身": fr[b]["text"] if fr[b]["種類"] == "式" else "（グラフ）" + fr[b]["text"].replace("（図）", ""), "前": None, "後": None, "名前": None}]
        scenes.setdefault(b, {"場面番号": n, "見出し": (fr[b]["text"] if b in fr else f["本文"])[:24], "教材": None, "問題": None, "_t0": f["t"], "_t1": f["e"]})
        lines.append(ln)
    for b, sc in scenes.items(): sc["_t1"] = max(x["e"] for x in fin if scene_of[x["id"]] == b); sc["_t0"] = min(x["t"] for x in fin if scene_of[x["id"]] == b)
    sl = sorted(scenes.values(), key=lambda s: s["_t0"])
    for i, sc in enumerate(sl): sc["始め"] = _mmss(sc["_t0"]); sc["終わり"] = _mmss(sl[i + 1]["_t0"] if i + 1 < len(sl) else sc["_t1"] + 1)
    for sc in sl:
        for k in ("_t0", "_t1"): sc.pop(k)
    for ln in lines:
        for k in ("_t", "_b", "_ids"): ln.pop(k)
    d = dict(old_lesson); d["場面"] = sl; d["行"] = lines; d["出どころ"] = "AmiVoice文字起こし＋あとから回す道（atokara）"
    return d, fin

def to_events_frames(res):
    """枠 → bunrui の board_events（式のみ・出どころ＝板書（読み取り・あとから））"""
    return [{"type": "stroke", "layer": "board", "id": f"waku{n}", "t": f["t"], "t_end": f["t_end"], "text": f["text"], "線ID": f.get("線ID"), "確か": 0.9, "出どころ": "板書（読み取り・あとから）"}
            for n, f in enumerate(res["内部"]["枠"]) if f["種類"] == "式" and f.get("t") is not None]

def frames_to_readings(res):
    """枠 → ita_yomu.zu_ura が読む readings（図は頂点・軸・向き・切片を持つ）"""
    out = []
    for f in res["内部"]["枠"]:
        if f.get("t") is None: continue
        if f["種類"] == "図": out.append({"種類": "図", **{k: f.get(k) for k in ("頂点", "軸", "向き", "切片", "点線あり", "色", "説明")}, "bbox": f["bbox"], "t": f["t"], "t_end": f["t_end"], "線ID": f.get("線ID"), "出どころ": "板書（読み取り・あとから）"})
        else: out.append({"種類": "式", "text": f["text"], "bbox": f["bbox"], "t": f["t"], "t_end": f["t_end"], "線ID": f.get("線ID"), "確か": 0.9, "出どころ": "板書（読み取り・あとから）"})
    return out
