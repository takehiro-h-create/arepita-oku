#!/usr/bin/env python3
"""部品の試験（鍵なし・AIなし・架空データだけ）。python3 試験_部品.py   （試験.py の③としても呼ばれる）
記事の山場ごとに、その部品が動いていることを1つずつ確かめる。AIが要る所は ask の差し替え（偽のAI）で配線だけ確かめる。
どの部品が記事のどこか：README の対応表を見てください。"""
import os, sys, json, tempfile, wave, struct, math
H = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, os.path.join(H, "コード")); D = os.path.join(H, "見本データ")
TMP = tempfile.mkdtemp(prefix="arepita_buhin_")
os.environ.update(ARE_DATA=TMP + "/lessons", ARE_CARDS=TMP + "/cards", ARE_KUSE_DIR=TMP + "/クセ帳", ARE_AI="sample", ARE_MONBAN_NOCODEX="1",
                  ARE_SCRATCH=TMP + "/scratch", ARE_SHASHIN_UKE=TMP + "/写真の受け口", ARE_AMIVOICE_MAX="1e12")
import server, bunrui, ita_yomu, board, jugyo_koe, koe, kikichigai, shiki_hyouki, shiki_jissei, monban
bunrui.DATA = os.environ["ARE_DATA"]
C = server.app.test_client(); OK = []; NG = []
def check(山場, 名前, cond, 詳しく=""):
    (OK if cond else NG).append(名前); print(("  ✓ " if cond else "  ✗ ") + f"[{山場}] {名前}" + ("" if cond else f"   ← {詳しく}"))

print("\n■ ③ 部品の試験（鍵なし・架空データ）")
for f in ("daihon_kotoshi", "daihon_kyonen"):
    r = C.post("/lesson", json=json.load(open(os.path.join(D, f + ".json"), encoding="utf-8"))); assert r.status_code == 200, r.data
LID = "L-KOTOSHI"

# ── 式に戻す（shiki_hyouki・shiki_jissei・yomi）
h = shiki_hyouki.hyouji("y イコール x マイナス 2 の二乗 プラス 1 になります", [], ai=False)["表示"]
check("式に戻す", "話し言葉 → 式（イコール・マイナス・二乗）", h.startswith("y＝(x−2)²+1"), h)
j = shiki_jissei.naoshi("Xの事情+6X+1")
check("式に戻す", "AmiVoiceの実際の返り（Xの事情）→ y＝x²+6x+1", bool(j) and j["hyoji"] == "y＝x²+6x+1", j)
check("式に戻す", "式でない物（映画の事情）は元のまま", shiki_jissei.naoshi("映画の事情-6映画+4") is None)
r = C.post("/shiki_kakunin", json={"text": "(X-1)事情+2"}).json
check("式に戻す", "POST /shiki_kakunin が式を返す", r.get("hyoji") == "y＝(x−1)²+2" and r.get("kawatta") is True, r)
r = C.post("/shiki_kakunin", json={"text": "Xの事情+2X、Xは0以下3以上"}).json
check("式に戻す", "範囲の言い方は式にせず『読めない』と知らせる", r.get("範囲") == "読めない", r)

# ── 聞き取り校正係・クセ帳（kikichigai・kosei）
T = "T-見本"
kikichigai.learn("C-1", "Xの事情+4", "Xの二乗+4", T); kikichigai.learn("C-2", "Xの事情+9", "Xの二乗+9", T)
t2, 組 = kikichigai.fix("Xの事情+1 になります", T)
check("クセ帳", "先生が直した聞き違いが次から自動で直る（事情→二乗）", "事情" not in t2 and bool(組), (t2, 組))
check("クセ帳", "別の先生には効かない", kikichigai.fix("Xの事情+1", "T-別人")[0] == "Xの事情+1")
import kosei
utts = [{"t_start": 0, "t_end": 3, "text": "今日は頂点の座標を出します", "words": [{"w": "頂点", "r": "ちょうてん", "c": 0.9, "t_start": 0, "t_end": 1}]}]
out, rep = kosei.proofread(utts, T, call_ai=False)
check("クセ帳", "AI校正係：確かな文は触らず、AIを呼ばずに通る", out[0]["text"] == utts[0]["text"])

# ── カードの裏・一歩カード・質問の種類で探す（bunrui・cards）
b = bunrui.build_lesson(LID)
ichi = [c for c in b["cards"] if c["種類"] == "計算の一歩"]
check("カードの裏", f"一歩カードができる（{len(ichi)}枚）", len(ichi) >= 1)
hit = bunrui.hiku("なんで y＝(x−2)²−4+5 になるの？", limit=2)
check("質問の種類で探す", "式で引く：その式が『後の式』の一歩カードが1位", bool(hit) and hit[0]["種類"] == "計算の一歩" and "式で引いた" in hit[0]["出どころ"], hit[:1])
check("質問の種類で探す", "板書の前後の式と先生の原文・声の区間が返る", bool(hit) and bool(hit[0].get("板書")) and bool(hit[0].get("原文")) and bool(hit[0].get("声の区間")))
hit2 = bunrui.hiku("頂点って何？", limit=3)
check("質問の種類で探す", "言葉で引く：先生の原文が返る（AIの言い換えは返さない）", bool(hit2) and bool(hit2[0].get("原文")))

# ── 門番5段（monban・pipeline）
S = [{"text": "y＝x²−4x+5 を平方完成すると y＝(x−2)²+1 です。", "kind": "やり方", "scene_ids": ["L-KOTOSHI#S05"]},
     {"text": "だから頂点は (2, 3) です。", "kind": "やり方", "scene_ids": ["L-KOTOSHI#S05"]}]
r = C.post("/monban/shiraberu", json={"質問": "頂点は？", "sentences": S, "lesson_hint": LID, "mode": "new", "codex": False}).json
check("門番", "わざと間違えた頂点（2,3）を計算で落とす", any("(2, 3)" in d["text"] and d["by"] == "計算" for d in r.get("落とした", [])), r.get("落とした"))
check("門番", "正しい文は通す（誤って落とさない）", any("平方完成すると" in t for t in r.get("通した", [])))
check("門番", "⑥一歩の飛ばしを、先生の原文（▶授業 何分何秒）で補う", any("▶授業" in t for t in r.get("通した", [])), r.get("通した"))

# ── 板書を読む係・突き合わせ・AIが直す（ita_yomu・board）
def stroke(i, t, x0, color="#111"):
    return {"type": "stroke", "id": f"s{i}", "by": "先生", "layer": "board", "color": color, "w": 3, "t": t, "t_end": t + 0.5, "pts": [[x0 + 0.02 * k, 0.5 + 0.05 * math.sin(k)] for k in range(12)]}
strokes = [stroke(1, 10, 0.1), stroke(2, 11, 0.3), stroke(3, 30, 0.5)]
segs = ita_yomu.kugiru(strokes, [], 3.0)
check("板書を読む係", "3秒以上の間で線を区切る（3本→2区切り）", len(segs) == 2, len(segs))
png = os.path.join(TMP, "ban.png"); ita_yomu.shashin(strokes, {"s3"}, (800, 600), png)
check("板書を読む係", "線を画像に描き直す（新しい線だけ濃く）", os.path.getsize(png) > 500)
vl = [{"行ID": "V1", "t": 11.0, "text": "頂点の式は y イコール x マイナス 2 の二乗 プラス 1 です"}]
bi = [{"text": "y＝(x−3)²+1", "t": 12.0, "線ID": ["s1"], "確か": 0.9}]
ts = ita_yomu.tsukiawase(vl, bi, 10.0)
check("板書を読む係", "声と板書の式が両方はっきり違うと検出", bool(ts) and ts[0]["結果"] == "両方はっきり違う", ts)
fake = lambda s, u, l: ('{"判断":"板書が正しい","理由":"次の式に合う"}', {})
bi2 = bi + [{"text": "y＝(x−3)²+1", "t": 14, "線ID": ["s2"]}]
recs = ita_yomu.naoshi_all(LID, vl, bi, 10.0, ask=fake, save=True)
check("AIが判断して直す", "AI（偽）の判断で直し、『AIが直した』印と元の声・元の板書を残す", bool(recs) and recs[0]["状態"] == "AIが直した" and recs[0]["元の声の式"], recs)
r = C.get("/naoshi?lesson_id=" + LID).json
check("AIが判断して直す", "先生の画面の一覧 GET /naoshi に並ぶ", r.get("件数") == 1, r)
r = C.post("/naoshi/" + recs[0]["id"] + "/modosu", json={}).json
check("AIが判断して直す", "1タップで戻せ、戻した判断がクセ帳に入る", r.get("ok") and ita_yomu.kuse_load(LID)["戻された"], r)
check("AIが判断して直す", "戻した後は一覧から消える", C.get("/naoshi?lesson_id=" + LID).json.get("件数") == 0)

# ── 指す・写真・ちがうかも（board・server）
ev = {"lesson_id": "L-X", "events": [{"type": "point", "t": 1, "t_end": 2, "pts": [[0.1, 0.2], [0.3, 0.4]]}]}
check("板書を読む係", "『指す』の記録(type:point)を受ける", board.validate(ev) == [])
ev["events"][0]["pts"] = [[1.5, 0.2]]
check("板書を読む係", "範囲外の点は断る", board.validate(ev) != [])
r = C.post("/chigau_kamo", json={"seito": "S-見本", "question": "q", "answer_sentences": ["a"]}).json
cid = r.get("id"); r2 = C.post("/chigau_kamo/torikeshi", json={"id": cid, "seito": "S-見本"}).json
row = [x for x in C.get("/chigau_kamo").json["一覧"] if x["id"] == cid]
check("ちがうかも", "生徒の『ちがうかも』を記録→取り消し（元は消さず印を付ける）", r.get("ok") and r2.get("ok") and row and row[0].get("torikeshi"), (r, r2))
check("ちがうかも", "他の生徒は取り消せない（403）", C.post("/chigau_kamo/torikeshi", json={"id": cid, "seito": "S-他"}).status_code == 403)

# ── 長い授業の区切り・code=o を飛ばす（jugyo_koe）
import shutil
if not (shutil.which("ffmpeg") and shutil.which("ffprobe")): print("  － [長い授業] ffmpeg が無いので、この4項目は飛ばしました")
else:
    wav = os.path.join(D, "合成音", "授業2分.wav"); total = jugyo_koe.duration(wav); cps = jugyo_koe.cut_points(wav, total)
    check("長い授業", f"長い授業を約45秒以内に区切る（{total:.0f}秒→{len(cps)}区間）", len(cps) >= 3 and all(b - a <= jugyo_koe.CHUNK_MAX + 1 for a, b in cps), cps)
    n = {"i": 0}
    def fake_post(key, audio, words, diarize=False, teacher=""):
        n["i"] += 1
        if n["i"] == len(cps): return {"code": "o", "message": "recognition result is rejected because confidence is below the threshold", "text": ""}   # 最後の区間：ほぼ無音
        return {"code": "", "message": "", "text": "", "results": []}
    koe_post = koe._post; koe._post = fake_post; led = jugyo_koe.ledger_add; jugyo_koe.ledger_add = lambda *a, **k: None
    try:
        utts, sent = jugyo_koe.transcribe(wav, "dummy-key", "", 1e12); ok = True
    except Exception as e: ok = False; err = e
    finally: koe._post = koe_post; jugyo_koe.ledger_add = led
    check("長い授業", "AmiVoiceがcode=o（確かさ不足）を返した区間は空として飛ばし、授業全体は止めない", ok, locals().get("err"))
    check("長い授業", "円の止め：無料3600秒を超えた分×0.05円", abs(jugyo_koe.yen_of(3700) - 5.0) < 1e-6)
    r = C.post("/lesson_audio", data={"lesson_id": "L-NOKEY", "audio": (open(wav, "rb"), "a.wav")}, content_type="multipart/form-data")
    check("長い授業", "鍵が無ければ503で断り、声は先に保存してある", r.status_code == 503 and r.json.get("保存した"), r.json)


print(f"\n部品の試験：{len(OK)}／{len(OK) + len(NG)} 通った" + ("" if not NG else "　通らなかった: " + "・".join(NG)))
sys.exit(1 if NG else 0)
