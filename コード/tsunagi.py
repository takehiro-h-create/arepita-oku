#!/usr/bin/env python3
"""取り込みの最後のつなぎ（作業役）：授業を登録したあとに、カードの裏と板書の読み取りを本番の流れにつなぐ。
① bunrui.build_lesson で cards_ura.json（一歩カードなど）を作る（機械・速い）
② ita.jsonl の線があれば ita_yomu で区切って読み（AI・画像）→ 声と突き合わせ（naoshi_all・AIが判断して直し印）→ zu_ura.json →
   板書の読み取りを入れて bunrui.build_lesson をもう一度（cards_ura.json を作り直す）
各段は失敗しても次へ進み、生のエラーを データ/lessons/<id>/取り込み記録.json に残す（取り込みそのものは成功のまま）。"""
import os, sys, json, time, traceback, tempfile, threading
HERE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, HERE)

def _sec(t):
    if isinstance(t, (int, float)): return float(t)
    try:
        p = [float(x) for x in str(t).split(":")]; return p[0] * 60 + p[1] if len(p) == 2 else (p[0] * 3600 + p[1] * 60 + p[2] if len(p) == 3 else p[0])
    except Exception: return 0.0

def run(lid, data_dir):
    import bunrui, ita_yomu
    bunrui.DATA = data_dir
    dirp = os.path.join(data_dir, lid); rec = {"lesson_id": lid, "開始": time.strftime("%Y-%m-%dT%H:%M:%S"), "段": []}
    def step(name, fn):
        t0 = time.time()
        try: r = fn(); rec["段"].append({"段": name, "結果": "成功", "秒": round(time.time() - t0, 1), **(r or {})}); return r
        except Exception as e: rec["段"].append({"段": name, "結果": "失敗", "秒": round(time.time() - t0, 1), "生のエラー": type(e).__name__ + ": " + str(e)[:300], "トレース": traceback.format_exc()[-600:]}); return None
    step("一歩カード等を作る(bunrui.build_lesson)", lambda: {"カード数": len(bunrui.build_lesson(lid)["cards"])})
    ip = os.path.join(dirp, "ita.jsonl")
    if os.path.exists(ip):
        ev = [json.loads(l) for l in open(ip, encoding="utf-8") if l.strip()]
        state = {}
        def _read():
            strokes = ita_yomu.merge_strokes(ev, []); state["strokes"] = len(strokes)
            if not strokes: return {"線の数": 0, "メモ": "板書の線が無かった"}
            state["readings"] = ita_yomu.yomu_kugiri(strokes, page_events=[e for e in ev if e.get("type") in ("page", "problem")], outdir=tempfile.mkdtemp())
            return {"線の数": len(strokes), "読み取り": len(state["readings"]), "式": sum(1 for r in state["readings"] if r["種類"] == "式"), "図": sum(1 for r in state["readings"] if r["種類"] == "図")}
        step("線を区切って読む(ita_yomu.yomu_kugiri)", _read)
        rd = state.get("readings") or []
        d = json.load(open(os.path.join(dirp, "lesson.json"), encoding="utf-8"))
        vl = [{"行ID": l["行ID"], "t": _sec(l.get("t")), "text": l["言葉"]} for l in d["行"] if l.get("話す人") == "先生"]
        items = [{"text": r["text"], "t": r["t"], "線ID": r.get("線ID"), "確か": r.get("確か")} for r in rd if r["種類"] == "式" and r.get("text")]
        if rd:
            step("声と板書の突き合わせ(naoshi_all)", lambda: {"AIが直した": sum(1 for x in ita_yomu.naoshi_all(lid, vl, items) if x["状態"] == "AIが直した")})
            step("図を引けるように(zu_ura)", lambda: {"図": len(ita_yomu.zu_ura(lid, rd, vl))})
            step("カードを作り直す(bunrui.build_lesson・板書の読み取り入り)", lambda: {"カード数": len(bunrui.build_lesson(lid, board_events=ita_yomu.to_events(rd))["cards"])})
    rec["終わり"] = time.strftime("%Y-%m-%dT%H:%M:%S")
    json.dump(rec, open(os.path.join(dirp, "取り込み記録.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    return rec

def start(lid, data_dir):
    """裏で回す（取り込みの応答を待たせない）。"""
    threading.Thread(target=lambda: run(lid, data_dir), daemon=True).start()
