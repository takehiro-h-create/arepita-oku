#!/usr/bin/env python3
"""「あとから回す道」（atokara.py）の試験。鍵なし・AIなし・0円。python3 試験_あとから.py
AIの返事は 見本データ/あとから/ に保存した物を使う（replay）。実際のAIで回す時は michi(..., replay=False)。"""
import os, sys, json, tempfile, shutil
H = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, os.path.join(H, "コード")); D = os.path.join(H, "見本データ", "あとから")
os.environ.setdefault("ARE_SCRATCH", tempfile.mkdtemp(prefix="arepita_atokara_"))
import atokara, ita_yomu
OK = []; NG = []
def check(名前, cond, 詳しく=""):
    (OK if cond else NG).append(名前); print(("  ✓ " if cond else "  ✗ ") + 名前 + ("" if cond else f"   ← {詳しく}"))
L = lambda f: json.load(open(os.path.join(D, f), encoding="utf-8"))
ev = [json.loads(l) for l in open(os.path.join(D, "ita.jsonl"), encoding="utf-8") if l.strip()]
print("\n■ あとから回す道（鍵なし・保存済みのAIの返事）")
out = tempfile.mkdtemp(prefix="arepita_atokara_out_")
for f in ("読み_p1.json", "AIの答え.json"): shutil.copy(os.path.join(D, f), out)
z = L("正解.json")
r = atokara.michi(ev, L("単語の時刻.json")["utts"], out, apple=L("Apple.json"), lines=z["行"], truth=z["板書"], replay=True)
S = r["段"]
check("① 1枚の読みから板書の枠が4つ（式2・頂点(3,1)・図）", S["①板書を1枚で読む"]["板書の枠"] == 4, S["①板書を1枚で読む"])
check("   見出し『頂点』は右隣の式(3,1)と1つの枠になる", any(f["text"] == "頂点(3,1)" for f in S["②枠に線を集める"]["枠"]))
check("② 線39本が全部どれかの枠に入る（入らない線0）", S["②枠に線を集める"]["枠に入った線"] == 39 and S["②枠に線を集める"]["枠に入らない線"] == 0, S["②枠に線を集める"])
f2 = [f for f in S["②枠に線を集める"]["枠"] if f["text"] == "y＝(x−3)²+1"][0]
check("   途中で6秒止まって書いた式も、1つの枠で24〜40秒（割れた式をつなぐ処理は要らない）", f2["t"] == 24.0 and f2["t_end"] >= 40.0, f2)
check("③ 単語の時刻でかけらに切れる（15かけら・間0.3秒以上か句読点）", S["③声をかけらに切る"]["かけら"] == 15, S["③声をかけらに切る"])
check("④ 声4行→板書：正4・誤0・未0", {k: S["採点"][k] for k in ("正", "誤", "未")} == {"正": 4, "誤": 0, "未": 0}, S["採点"])
G = S["⑤聞き違い直し"]
check("⑤ (b) 板書で裏が取れた『31→(3,1)』は機械が直す", G.get("機械が直した") == 1)
check("⑤ (c) 2つ目の耳が同じ『変えて→書いて』は採用", G.get("2つ目の耳で決まった") == 1)
check("⑤ (c) 2つ目の耳が元と同じ『位置に→位置を』は元のまま（AIの案が外れ）", G.get("元のまま（AIの案が外れ）") == 1)
check("⑤ どちらでも決まらない『ですね→でしたね』だけ人へ回す", G.get("人へ回す") == 1)
check("AIを呼んでいない（費用0円）", r["費用$"] == 0)
# ── 壊れないこと
check("線が0本でも壊れない（取る1枚が無い）", atokara.kiri_ban([], []) == [])
st = ita_yomu.merge_strokes(ev, [])
two = atokara.kiri_ban(st, [{"type": "page", "t": 0.02}, {"type": "page", "t": 50.0}])
check("ページが替わる授業は、替わる直前ごとに1枚ずつ取る（2枚）", len(two) == 2 and two[0]["取る時刻"] < 50 < two[1]["取る時刻"], [(b["ページ"], len(b["線"])) for b in two])
fr = atokara.waku_dasu(L("読み_p1.json")); far = dict(st[0], id="far", pts=[[0.95, 0.95], [0.96, 0.96]])
_, orph = atokara.atsumeru(st + [far], fr)
check("どの枠にも入らない線は黙って捨てず、数と一覧に出す", len(orph) == 1 and orph[0]["id"] == "far", orph)
check("かけら：単語が無くても壊れない", atokara.kakera_ni([]) == [])
# ── AIの読みが不安定な時：機械で出来を測って読み直す（偽のAIで確かめる）
rd = L("読み_p1.json"); bad = rd + [dict(rd[0])]                            # 重複して返された式
check("同じ式が同じ場所に2回返されても、枠は増えない（重複は1つに）", len(atokara.waku_dasu(bad)) == 4)
ghost = [r for r in rd if r["種類"] != "図"] + [{"種類": "式", "text": "幻", "bbox": [0.5, 0.8, 0.6, 0.85]}]
fr, orph = atokara.atsumeru(st, atokara.waku_dasu(ghost))
check("線が1本も入らない枠（幻）と枠に入らない線を『悪い点』として数える", atokara.shitsu(fr, orph) >= 2, atokara.shitsu(fr, orph))
calls = []
def fake_read(strokes, outdir, size=(1600, 1200)):
    calls.append(1); return (ghost if len(calls) == 1 else rd), "", 0.0
real_read, real_ask = atokara.yomu_ichimai, atokara.ai_ask
atokara.yomu_ichimai = fake_read; atokara.ai_ask = lambda prompt, model="sonnet", timeout=600: (open(os.path.join(D, "AIの答え.json"), encoding="utf-8").read(), 0.0)
try:
    out2 = tempfile.mkdtemp(prefix="arepita_atokara_out2_")
    r2 = atokara.michi(ev, L("単語の時刻.json")["utts"], out2, apple=L("Apple.json"), lines=z["行"], truth=z["板書"], tries=3)
finally: atokara.yomu_ichimai, atokara.ai_ask = real_read, real_ask
log = r2["段"]["①板書を1枚で読む"]["読んだ回数と出来"]
check("1回目の読みが悪いと読み直し、悪い点0の読みで決める（2回読んで終わる）", len(calls) == 2 and log[0]["悪い点"] > 0 and log[1]["悪い点"] == 0, log)
check("   読み直した後の採点：正4・誤0・未0", {k: r2["段"]["採点"][k] for k in ("正", "誤", "未")} == {"正": 4, "誤": 0, "未": 0})

# ── 採点を『その時刻に書かれた板書』で当てる／線0本の枠を外す（12/13 仕上げ）
fr_ = r["内部"]["枠"]
tm = atokara.mukeru(z["板書の時刻"], fr_)
check("採点の正解を、板書を書いた時刻で当てる（番号でなく時刻＝枠の番号がずれても狂わない）", tm == z["板書"], tm)
shifted = [dict(f, id="Z" + f["id"]) for f in fr_]                                   # 番号が全部ずれた読みでも
check("   枠の番号が全部ずれても、時刻で当てれば同じ板書を指す", atokara.mukeru(z["板書の時刻"], shifted) == {k: "Z" + v for k, v in z["板書"].items()})
check("   線0本の枠は当て先にしない", atokara.mukeru({"A": 24}, [{"id": "G", "本数": 0, "t": 24}, {"id": "X", "本数": 5, "t": 25}]) == {"A": "X"})
kept, gone = atokara.hazusu([{"id": "K1", "本数": 5, "t": 1}, {"id": "K2", "本数": 0, "t": None, "text": "幻"}])
check("線が1本も入らない枠（幻）は結ぶ前に外し、外した物を返す", [f["id"] for f in kept] == ["K1"] and [f["id"] for f in gone] == ["K2"])
check("   michi の結果に『線0本の枠を外した』が記録される（今回の見本は0）", S["②枠に線を集める"]["線0本の枠を外した"] == [])
r3 = atokara.michi(ev, L("単語の時刻.json")["utts"], out, apple=L("Apple.json"), lines=z["行"], truth=z["板書の時刻"], replay=True)
check("   時刻の正解で採点しても 正4・誤0・未0", {k: r3["段"]["採点"][k] for k in ("正", "誤", "未")} == {"正": 4, "誤": 0, "未": 0}, r3["段"]["採点"])
# ── 人の門番：旗・先生の確かめ・最終の結び先・本体への反映
I = r["内部"]; H = I["旗"]
check("旗：時刻だけの決まりが全かけらに付く（AIを使わない）", len(H["時刻だけ"]) == len(I["かけら"]))
fin = atokara.saishuu(r)
aiB = {a["id"]: a.get("k") for a in I["AIの板書決め"]}; okB = {f["id"] for f in I["枠"] if f.get("t") is not None} | {"なし"}
check("最終の結び先：かけらごとに1つ・初めの選びは『AIの答え』（AIが答えを返さない・板書でない物を選んだ行だけ時刻だけの決まり）・先生が決めていない", len(fin) == len(I["かけら"]) and all(f["板書"] == (aiB[f["id"]] if aiB.get(f["id"]) in okB else H["時刻だけ"][f["id"]]) and not f["先生が決めた"] for f in fin), [(f["id"], f["板書"], aiB.get(f["id"])) for f in fin][:3])
res_nb = {"内部": dict(I, **{"AIの板書決め": []})}
check("   AIの答えが無い行は時刻だけの決まりに落ちる（初めの選び＝『時刻だけ（AIの答えなし）』）", all(f["板書"] == H["時刻だけ"][f["id"]] and f["初期の選び"].startswith("時刻だけ") for f in atokara.saishuu(res_nb)))
check("   AIと時刻の両方を返す（確かめ画面で『AIはこちら・時刻ではこちら』を見せる用）", all("AI" in f and "時刻" in f for f in fin))
tgt = fin[0]["id"]; kk = {"かけら": {tgt: {"板書": "なし"}}, "聞き違い": {}, "確かめた": []}
fin2 = atokara.saishuu(r, kk)
check("先生の決めは時刻だけの決まりに勝つ（先生が『なし』と決めた）", fin2[0]["板書"] == "なし" and fin2[0]["先生が決めた"])
tmp = tempfile.mkdtemp(); atokara.kakunin_save(tmp, kk)
check("確かめの保存と読み戻し", atokara.kakunin_load(tmp) == kk and atokara.kakunin_load(tempfile.mkdtemp()) == {"かけら": {}, "聞き違い": {}, "確かめた": []})
old = {"lesson_id": "L-KIT", "teacher_id": "見本先生", "場面": [], "行": []}
d, fin3 = atokara.hanei_script(old, r)
check("本体への反映：台本が作り直され、先生の名前と授業は引き継ぐ", d["lesson_id"] == "L-KIT" and d["teacher_id"] == "見本先生" and len(d["行"]) >= 1 and len(d["場面"]) >= 1)
ts = [int(x["t"].split(":")[0]) * 60 + int(x["t"].split(":")[1]) for x in d["行"]]
check("   行の時刻が前から順・場面に空が無い", ts == sorted(ts) and all(any(l["場面番号"] == sc["場面番号"] for l in d["行"]) for sc in d["場面"]))
# ── 段e（dan_e）：2つ目の耳(Apple)と前後が同じで1〜2字だけ違い、板書に出る数字になる物を、AIの案が無くても直す
fr_e = [{"id": "K1", "種類": "式", "text": "y＝(x−2)²+1", "t": 0, "t_end": 5, "本数": 3}]
ka = [{"id": "C1", "t": 1.0, "e": 4.0, "tx": "するとマイナスにそのマイナスを二乗するとプラス4", "mark": ""}]
ap_ = {"text": "するとマイナス2そのマイナス2を2乗するとプラス4"}
e = atokara.dan_e(ka, fr_e, ap_)
check("段e：Apple が前後同じで1字だけ違い板書に出る数字（マイナスに→マイナス2）なら、AIの案が無くても直す", len(e) == 1 and "にそのマ" in e[0]["元"] and "2そのマ" in e[0]["案"] and e[0]["状態"] == "機械が直した", e)
check("段e：Apple が無い／食い違いが無い時は何もしない", atokara.dan_e(ka, fr_e, None) == [] and atokara.dan_e(ka, fr_e, {"text": "するとマイナスにそのマイナスを二乗するとプラス4"}) == [])
check("段e：漢数字(一番)とアラビア数字は直さない", atokara.dan_e([{"id": "C2", "t": 1, "e": 3, "tx": "これが一番右の式です", "mark": ""}], fr_e, {"text": "これが1番右の式です"}) == [])

# ── 結びのクセ帳（先生ごとに積み、次の授業から機械が先に使う）
import musubi_kuse
musubi_kuse.init(tempfile.mkdtemp(prefix="arepita_kuse_") + "/lessons")
F = [{"id": "K1", "種類": "式", "text": "式1", "t": 10, "t_end": 18, "本数": 5}, {"id": "K2", "種類": "式", "text": "式2", "t": 30, "t_end": 38, "本数": 5}]
mk = lambda i, t, e: {"id": i, "t": t, "e": e, "tx": "次に2番目の式を書きます", "mark": ""}
k1 = mk("C1", 19.5, 28.5)
check("形：次の板書の書き始めまで何秒・前の板書の後何秒（粗い目盛り）", musubi_kuse.katachi(k1, F) == "次の板書まで2秒未満・前の板書の後2秒未満", musubi_kuse.katachi(k1, F))
check("向き：前／次／なし", (musubi_kuse.muki("K1", k1, F), musubi_kuse.muki("K2", k1, F), musubi_kuse.muki("なし", k1, F)) == ("前", "次", "なし"))
check("帳が空なら機械は先に結ばない", musubi_kuse.yosoku("見本先生", k1, F) is None)
musubi_kuse.tsumu("見本先生", "L-A", [k1], F, {"C1": "K1"}, {"C1": "K1"}, {"C1": "K2"})
check("先生の決めを帳に積む（1件では先に結ばない・事実だけ）", len(musubi_kuse.yomu("見本先生")) == 1 and musubi_kuse.yosoku("見本先生", k1, F) is None)
k2 = mk("C2", 19.8, 28.8); musubi_kuse.tsumu("見本先生", "L-B", [k2], F, {"C2": "K1"}, {"C2": "K1"}, {"C2": "K2"})
y = musubi_kuse.yosoku("見本先生", mk("C9", 19.6, 28.6), F)
check("同じ形で同じ向きに2回決めていれば、機械が先にその向き（次＝K2）で結ぶ", y and y["板書"] == "K2" and y["向き"] == "次" and y["件数"] == 2, y)
check("   別の先生の帳は使わない", musubi_kuse.yosoku("別の先生", mk("C9", 19.6, 28.6), F) is None)
musubi_kuse.tsumu("見本先生", "L-C", [mk("C3", 19.7, 28.7)], F, {"C3": "K1"}, {"C3": "K1"}, {"C3": "K1"})
check("   逆の向きの決めが混じると、先に結ばない", musubi_kuse.yosoku("見本先生", mk("C9", 19.6, 28.6), F) is None)
check("   同じ授業・同じかけらは最新の1件に置き換える（積みすぎない）", (musubi_kuse.tsumu("見本先生", "L-C", [mk("C3", 19.7, 28.7)], F, {"C3": "K1"}, {"C3": "K1"}, {"C3": "K2"}), len(musubi_kuse.yomu("見本先生")))[1] == 3)
check("   AIへの頼み文に入れる過去の直し（事実だけ）", "過去の直し" in musubi_kuse.reidai("見本先生") and musubi_kuse.reidai("別の先生") == "")
# saishuu：帳で合わせた物は旗を立てたまま『前の決めに合わせました』と出し、先生が決めた物は動かさない
kuse = [{"lesson_id": "L", "形": musubi_kuse.katachi(k1, F), "向き": "次", "区分": "直した"}] * 2
res_ = {"内部": {"かけら": [k1], "枠": F, "旗": {"時刻だけ": {"C1": "K1"}, "かけら": {"C1": ["x"]}}, "聞き違い": []}}
f1 = atokara.saishuu(res_, None, "見本先生", "L-Z", kuse)[0]
check("最終：帳で同じ向きに2回決めていれば K2 に結び・旗は残り・『先生の前の決めに合わせました』が付く", f1["板書"] == "K2" and f1["帳で合わせた"] and any("前の決めに合わせ" in x for x in f1["旗"]), f1)
f2 = atokara.saishuu(res_, {"かけら": {"C1": {"板書": "K1"}}, "聞き違い": {}, "確かめた": []}, "見本先生", "L-Z", kuse)[0]
check("   先生が決めた物は帳で動かさない", f2["板書"] == "K1" and not f2["帳で合わせた"])


# ── 下線（先生が前に書いた式を指して話す時に、その式の下へ引く線）
def _st(i, t, pts, te=None): return {"id": i, "t": t, "t_end": te or t + 0.5, "pts": pts}
def _moji(i0, t0, x0, x1, y, n=6):          # 式のつもりの短い線 n本（ばらばらの向き）
    return [_st(f"{i0}{j}", t0 + j * 0.4, [[x0 + (x1 - x0) * j / n, y - 0.02], [x0 + (x1 - x0) * (j + 0.6) / n, y + 0.01], [x0 + (x1 - x0) * (j + 0.9) / n, y - 0.015]]) for j in range(n)]
S1 = _moji("a", 10, 0.1, 0.3, 0.5); S2 = _moji("b", 40, 0.4, 0.6, 0.5)
UL = _st("ul", 70, [[0.1 + 0.2 * i / 10, 0.545] for i in range(11)], 71)
sh, rest = atokara.shita_sen(S1 + S2 + [UL])
check("下線：書き終えた式の真下に後から引いた横長の線を見分ける（式の線は下線にしない）", len(sh) == 1 and sh[0]["id"] == "ul" and set(sh[0]["線ID"]) == {x["id"] for x in S1} and len(rest) == 12, sh)
FAR = _st("far", 70, [[0.1 + 0.2 * i / 10, 0.9] for i in range(11)], 71); AX = _st("ax", 70, [[0.7 + 0.2 * i / 10, 0.5] for i in range(11)], 71)
check("   式から遠い横線・式の横にない横線は下線にしない（図の軸などの取り違え防止）", atokara.shita_sen(S1 + S2 + [FAR, AX])[0] == [])
FR = [{"id": "K1", "text": "式1", "t": 10, "t_end": 12.4, "線ID": [x["id"] for x in S1]}, {"id": "K2", "text": "式2", "t": 40, "t_end": 42.4, "線ID": [x["id"] for x in S2]}, {"id": "K3", "text": "式3", "t": 90, "t_end": 100, "線ID": ["zz"]}]
kk_ = atokara.shita_kukan(sh, FR)
check("   下線の話の間＝下線の時刻から、次に別の式を書き始める時まで（K1の下線・K3は90秒から）", len(kk_) == 1 and kk_[0]["板書"] == "K1" and kk_[0]["から"] == 70 and kk_[0]["まで"] == 90, kk_)
KK = lambda t: {"id": "C", "t": t, "e": t + 2, "tx": "x", "mark": ""}
check("   かけらの始めがその間に入れば K1・入らなければ何もしない", atokara.shita_kime(KK(75), kk_) == "K1" and atokara.shita_kime(KK(65), kk_) is None and atokara.shita_kime(KK(95), kk_) is None)
FR2 = FR[:2] + [{"id": "K3", "t": 60, "t_end": 80, "線ID": ["zz"]}]
check("   別の式を書いている最中に引いた下線は、その式を書き終えるまで（80秒まで）", atokara.shita_kukan(sh, FR2)[0]["まで"] == 80)
I_ = {"枠": FR, "かけら": [KK(75), dict(KK(95), id="D")], "旗": {"時刻だけ": {"C": "K3", "D": "K3"}, "かけら": {}}, "聞き違い": [], "AIの板書決め": [{"id": "C", "k": "K3"}, {"id": "D", "k": "K3"}], "下線": kk_}
f_ = atokara.saishuu({"内部": I_})
check("最終：優先は 先生の決め＞下線＞AI。下線の間のかけらは AI(K3)より下線(K1)・間の外はAIのまま・旗に『先生の下線に合わせました』", f_[0]["板書"] == "K1" and f_[0]["初期の選び"] == "下線" and any("下線に合わせ" in x for x in f_[0]["旗"]) and f_[1]["板書"] == "K3", f_)
f2_ = atokara.saishuu({"内部": I_}, {"かけら": {"C": {"板書": "K2"}}, "聞き違い": {}, "確かめた": []})
check("   先生が決めた物は下線でも動かさない", f2_[0]["板書"] == "K2")
check("   AIに渡す頼み文に『この秒に式Kの下に線が引かれた』が入る・下線が無ければ入らない", "70秒に K1 の下に線" in atokara.tanomi_bun(FR, [KK(75)], "", kk_) and "下線" not in atokara.tanomi_bun(FR, [KK(75)]))


# ── 校正（あとから回す道）：怪しい印の基準＝確からしさ<0.8＋クセ帳の語・直しは単語にも反映・元の語は残す・先生が空なら走らせず理由を記録
import kosei
WS = [{"w": w_, "c": c_, "t_start": i_ * 0.2, "t_end": i_ * 0.2 + 0.2} for i_, (w_, c_) in enumerate([("する", 1.0), ("と", 1.0), ("マイナス", 0.76), ("に", 0.71), ("なる", 1.0), ("二乗", 0.95)])]
mk = atokara.kakera_ni([{"words": WS}])[0]["mark"]
check("怪しい印：確からしさ0.8未満(0.76・0.71)に付く・0.95には付かない", mk == "する と【マイナス】【に】なる二乗".replace(" ", ""), mk)
check("   クセ帳の語は確からしさが高くても印が付く", "【二乗】" in atokara.kakera_ni([{"words": WS}], wrong={"二乗"})[0]["mark"])
W2 = [dict(w) for w in WS]; kosei._edit_words(W2, 3, 3, "2")
check("   校正の直しは単語に反映(w＝2・元はw_raw・確からしさは1.0・元は c_raw)", W2[3]["w"] == "2" and W2[3]["w_raw"] == "に" and W2[3]["c"] == 1.0 and W2[3]["c_raw"] == 0.71)
W3 = [dict(w) for w in WS]; kosei._edit_words(W3, 2, 3, "-2"); kosei._edit_words(W3, 2, 3, "XX")
check("   2語にまたがる直し＝先頭に直し・残りは『_』(読み飛ばし)・2回当てても二重にならない", W3[2]["w"] == "-2" and W3[3]["w"] == "_" and W3[2]["w_raw"] == "マイナスに")
tmp_ = tempfile.mkdtemp()
u_, r_ = kosei.atokara([{"words": W2, "text": "x"}], "", [], tmp_)
check("   先生が空なら走らせず『先生が空です』と記録(黙って止まらない)・直しも無し", "先生が空" in r_["状態"] and u_[0]["words"] is W2)
json.dump({"先生": "T", "items": [{"処理": "自動で直した", "ui": 0, "a": 3, "b": 3, "直": "2", "元": "に"}, {"処理": "先生に聞く", "ui": 0, "a": 2, "b": 2, "直": "プラス", "元": "マイナス"}], "疑わしい所": 2, "自動": 1, "聞く": 1}, open(os.path.join(tmp_, "校正.json"), "w", encoding="utf-8"))
u2_, r2_ = kosei.atokara([{"words": [dict(w) for w in WS], "text": "x"}], "T", [], tmp_)
check("   同じ先生で2回目は保存した物を使う(AIを呼ばない)・自動の直しだけ単語に入る・『先生に聞く』は直さない", "二重に走らない" in r2_["状態"] and u2_[0]["words"][3]["w"] == "2" and u2_[0]["words"][2]["w"] == "マイナス", r2_)


# ── 本体の側から結びを起動する（見張りが止まっていても動く）・状態を黙らない・同じ授業は1回
import tsunagi, threading as _th, time as _tm
D_ = tempfile.mkdtemp(); M_ = os.path.join(D_, "_待ち"); os.makedirs(M_); os.makedirs(os.path.join(D_, "LX"))
open(os.path.join(D_, "LX", "lesson.json"), "w").write("{}")
check("結びの状態：声の時刻も線も無い授業(従来の台本だけ)は対象外＝一覧にノイズを出さない", tsunagi.joutai("LX", D_)["状態"] == "対象外")
open(os.path.join(D_, "LX", "単語の時刻.json"), "w").write("{}")
j_ = tsunagi.joutai("LX", D_); check("   声の時刻だけ届いている→『まだ結んでいません・板書の線がまだ』と理由つき", j_["状態"] == "まだ結んでいません" and "板書の線" in j_["理由"], j_)
open(os.path.join(M_, "LX.ita.jsonl"), "w").write('{"type":"stroke","id":"a","t":1}\n')
CALLS_ = []; _orig = tsunagi.run
tsunagi.run = lambda lid, dd: (CALLS_.append(lid), _tm.sleep(0.6))
r1_ = tsunagi.ensure("LX", D_, M_); r2_ = tsunagi.ensure("LX", D_, M_); _tm.sleep(1.0)
check("   線の待ち置き場にあった線を授業に写し・そろったので本体が結びを起動・同時に2回呼んでも走るのは1回", os.path.exists(os.path.join(D_, "LX", "ita.jsonl")) and CALLS_ == ["LX"] and r1_["状態"] == "結んでいる最中", (CALLS_, r1_, r2_))
tsunagi.run = _orig
os.makedirs(os.path.join(D_, "LX", "あとから"), exist_ok=True); open(os.path.join(D_, "LX", "あとから", "結果.json"), "w").write("{}")
check("   結果ができたら『結んだ』・もう起動しない", tsunagi.joutai("LX", D_)["状態"] == "結んだ")
os.remove(os.path.join(D_, "LX", "あとから", "結果.json")); check("   走行中の札があれば他の所(見張り・測り)は回さない(同じ授業は1回)", tsunagi._lock(os.path.join(D_, "LX")) and not tsunagi._lock(os.path.join(D_, "LX")) and tsunagi.joutai("LX", D_)["状態"] == "結んでいる最中")
tsunagi._unlock(os.path.join(D_, "LX"))


# ── 赤い横線＝下線（佐々木さん12/13：下線は文字と区別するため赤）。短くても・式の上端でも・一番近い式に結ぶ
import atokara as _A
def _mk(i, t, pts, col="#1d2a44"): return {"id": i, "t": t, "pts": pts, "color": col}
_blk = [_mk("a%d" % k, 1 + k * .1, [[.1 + k * .02, .5], [.1 + k * .02 + .015, .52], [.1 + k * .02 + .03, .5]]) for k in range(5)]
_r1 = _mk("r1", 20, [[.12, .56], [.16, .561]], "#d00")                      # 短い(幅0.04)赤い線・式のすぐ下
_k1, _ = _A.shita_sen(_blk + [_r1]); check("赤い短い横線(幅0.04)も下線と見分ける・一番近い式に結ぶ", len(_k1) == 1 and set(_k1[0]["線ID"]) == {b["id"] for b in _blk}, _k1)
_r2 = _mk("r2", 20, [[.12, .49], [.2, .491]], "#d00")                       # 式の上の端に引いた赤い線
_k2, _ = _A.shita_sen(_blk + [_r2]); check("   式の上端の赤い線も、一番近い式に結ぶ(上でも下でも)", len(_k2) == 1, _k2)
_k3, _ = _A.shita_sen(_blk + [_mk("k1", 20, [[.12, .56], [.16, .561]])]); check("   黒い短い線は下線にしない(赤が合図・黒は従来の形の決め)", _k3 == [], _k3)

print(f"\n{len(OK)}／{len(OK) + len(NG)} 通った"); sys.exit(1 if NG else 0)
