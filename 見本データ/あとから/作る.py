#!/usr/bin/env python3
"""架空の授業1本（二次関数 y＝x²−6x+10）の「あとから回す道」用の見本データを作る。実在の先生・生徒・声・線は一切入っていない。
python3 作る.py で同じ物ができる（乱数なし）。出力：ita.jsonl（板書の線）／単語の時刻.json（AmiVoice形式）／Apple.json（2つ目の耳）／
読み_p1.json・AIの答え.json（AIの返事を保存した物＝鍵なしで回すため）／正解.json（採点用）"""
import json, os, math
H = os.path.dirname(os.path.abspath(__file__))
def dump(name, o): json.dump(o, open(os.path.join(H, name), "w", encoding="utf-8"), ensure_ascii=False, indent=1)

# ── 板書の線：(枠のbbox, 書いた時刻の区間[(t0,t1)…], 本数) ────────────────────────
BOARD = [([0.07, 0.20, 0.40, 0.25], [(4.0, 11.0)], 9),
         ([0.07, 0.30, 0.33, 0.35], [(24.0, 30.0), (36.0, 40.0)], 8),       # 書く途中で6秒止まる（割れた式）
         ([0.07, 0.40, 0.28, 0.45], [(58.0, 70.0)], 10),
         ([0.55, 0.20, 0.90, 0.50], [(80.0, 100.0)], 12)]
ev = [{"type": "kaishi", "t": 0.0}, {"type": "page", "page": 1, "t": 0.02}]; n = 0
for bb, spans, cnt in BOARD:
    ts = []
    per = max(1, cnt // len(spans))
    for k, (a, b) in enumerate(spans):
        m = cnt - per * (len(spans) - 1) if k == len(spans) - 1 else per
        ts += [a + (b - a) * i / max(1, m - 1) for i in range(m)]
    for i, t in enumerate(ts):
        n += 1; x0 = bb[0] + (bb[2] - bb[0]) * i / cnt; x1 = bb[0] + (bb[2] - bb[0]) * (i + 0.8) / cnt
        ev.append({"type": "stroke", "id": f"s{n}", "layer": "board", "color": "#1a2744", "w": 3, "by": "teacher",
                   "pts": [[round(x0, 4), round(bb[1] + 0.01, 4)], [round((x0 + x1) / 2, 4), round(bb[3] - 0.01, 4)], [round(x1, 4), round(bb[1] + 0.01, 4)]], "t": round(t, 2), "t_end": round(t + 0.4, 2)})
ev.append({"type": "owari", "t": 105.0})
with open(os.path.join(H, "ita.jsonl"), "w", encoding="utf-8") as f:
    for e in ev: f.write(json.dumps(e, ensure_ascii=False) + "\n")

# ── 声：AmiVoice 形式の単語の時刻（w・c・t_start・t_end）。わざと聞き違いを入れる ─────────
S = [(1.0, 3.8, "それでは、|この|式を|平方|完成|します|。"),
     (5.0, 11.5, "まず、|xの|二乗|マイナス|6x|のところを|見ます|。"),
     (14.0, 19.0, "6の|半分は|3、|それを|二乗して|9を|足して|引きます|。"),
     (24.0, 30.0, "括弧の|中を、|xマイナス|3の|二乗に|直すと、"),
     (36.0, 41.0, "あとは|足し算で、|プラス1|となり|ます|。"),
     (45.0, 50.0, "ここで|頂点を|求めます|。"),
     (58.0, 66.0, "頂点は|今回は|31|ということに|なります|。"),
     (70.0, 75.0, "ここから|グラフを|変えて|いきます|。"),
     (80.0, 86.0, "まず|頂点の|位置に|点を|打ちます|。"),
     (90.0, 96.0, "軸は|直線|xイコール|3|ですね|。"),
     (100.0, 104.0, "これで|完成|です|。")]
LOW = {"31": 0.45, "変えて": 0.4}
utts = []
for a, b, sent in S:
    toks = sent.split("|"); step = (b - a) / len(toks); ws = []
    for i, w in enumerate(toks):
        ws.append({"w": w, "r": w, "c": LOW.get(w, 1.0), "t_start": round(a + i * step, 3), "t_end": round(a + (i + 1) * step - 0.02, 3)})
    utts.append({"t_start": a, "t_end": b, "text": "".join(toks), "words": ws})
dump("単語の時刻.json", {"lesson_id": "L-SAMPLE-ATOKARA", "送った秒": 104.0, "utts": utts})

# ── 2つ目の耳（Macの音声認識の形）：「グラフを書いて」と聞いた＝AIの案と同じ。ほかは元と同じ ──────
seg = []
for u in utts:
    for w in u["words"]:
        txt = {"変えて": "書いて", "ですね": "ですよ"}.get(w["w"], w["w"]); seg.append({"w": txt, "t_start": w["t_start"], "dur": round(w["t_end"] - w["t_start"], 3), "conf": 0.9})
dump("Apple.json", {"text": "".join(s["w"] for s in seg), "segments": seg})

# ── AIの返事（保存）：1枚読み／板書決め＋聞き違いの案 ────────────────────────────
dump("読み_p1.json", [
    {"種類": "式", "text": "y＝x²−6x+10", "color": "黒", "bbox": [0.07, 0.20, 0.40, 0.25], "確か": 0.95},
    {"種類": "式", "text": "y＝(x−3)²+1", "color": "黒", "bbox": [0.07, 0.30, 0.33, 0.35], "確か": 0.9},
    {"種類": "言葉", "text": "頂点", "bbox": [0.07, 0.40, 0.17, 0.45]},
    {"種類": "式", "text": "(3,1)", "color": "黒", "bbox": [0.18, 0.40, 0.28, 0.45], "確か": 0.9},
    {"種類": "図", "頂点": [3, 1], "軸": "x=3", "向き": "下に凸", "切片": "10", "bbox": [0.55, 0.20, 0.90, 0.50]}])
ks = []
import sys
sys.path.insert(0, os.path.join(H, "..", "..", "コード")); import atokara
kk = atokara.kakera_ni(utts)
for k in kk:
    t = k["t"]; ns = []
    K_ = "なし" if t < 4 else "K1" if t < 22 else "K2" if t < 44 else "なし" if t < 57 else "K3" if t < 68 else "K4"
    if "31" in k["tx"]: ns.append({"moto": "31", "ato": "(3,1)", "konkyo": "板書", "kakushin": "高", "riyuu": "板書が(3,1)"})
    if "変えて" in k["tx"]: ns.append({"moto": "変えて", "ato": "書いて", "konkyo": "前後", "kakushin": "高", "riyuu": "グラフを書く"})
    if "位置に" in k["tx"]: ns.append({"moto": "位置に", "ato": "位置を", "konkyo": "前後", "kakushin": "中", "riyuu": "言い回し"})      # 2つ目の耳が元と同じ＝案が外れ
    if "ですね" in k["tx"]: ns.append({"moto": "ですね", "ato": "でしたね", "konkyo": "前後", "kakushin": "低", "riyuu": "不明"})        # 2つ目の耳にも無い＝人へ回す
    ks.append({"id": k["id"], "k": K_, "naoshi": ns})
dump("AIの答え.json", {"kakera": ks})
dump("正解.json", {"行": [{"行ID": "A001", "t": 4.0, "t_end": 22.0}, {"行ID": "A002", "t": 22.0, "t_end": 44.0}, {"行ID": "A003", "t": 57.0, "t_end": 68.0}, {"行ID": "A004", "t": 68.0, "t_end": 105.0}],
                  "板書": {"A001": "K1", "A002": "K2", "A003": "K3", "A004": "K4"}})
print("作った：", sorted(f for f in os.listdir(H) if f != "作る.py"))
