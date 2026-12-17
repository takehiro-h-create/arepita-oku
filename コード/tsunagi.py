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
    if os.path.exists(ip) and os.path.exists(os.path.join(dirp, "単語の時刻.json")) and not os.environ.get("ARE_ATOKARA_OFF"):
        step("あとから回す道(atokara：1枚で読む→枠→時刻→声のまとまり→聞き違い→旗)", lambda: atokara_run(lid, data_dir))
        rec["終わり"] = time.strftime("%Y-%m-%dT%H:%M:%S")
        json.dump(rec, open(os.path.join(dirp, "取り込み記録.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
        return rec
    if not os.path.exists(ip): rec["メモ"] = "板書の線(ita.jsonl＝座標つき)が届いていないので、板書との結びは回していません（/lesson_board の座標なしの記録だけでは結べません）"
    elif not os.path.exists(os.path.join(dirp, "単語の時刻.json")): rec["メモ"] = "単語の時刻が無いので結びは回していません（/lesson_audio で声が文字になっていない）"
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


# ── あとから回す道（atokara）を本体に入れる：授業が終わったあと、板書の読み→枠→時刻→声のまとまり→聞き違い→旗 ──────────────
def _apply_lesson(lid, data_dir, res, make_nb=False):
    """先生の確かめ(確かめ.json)を入れた最終の結び先で、台本・場面・カード・図を作り直す（AIは教え帳だけ・make_nb の時だけ）。"""
    import atokara, bunrui, ita_yomu, kiru, shutil
    bunrui.DATA = data_dir; dirp = os.path.join(data_dir, lid)
    lp = os.path.join(dirp, "lesson.json"); bk = lp + ".あとから前"
    if not os.path.exists(bk): shutil.copy2(lp, bk)                      # 古い（割れた式・声16行）の台本は残す
    old = json.load(open(bk, encoding="utf-8"))
    d, fin = atokara.hanei_script(old, res, atokara.kakunin_load(dirp))
    try: cur = json.load(open(lp, encoding="utf-8"))                      # 今の台本に付いている先生は引き継ぐ（作り直しのたびに消えない）
    except Exception: cur = {}
    for k_ in ("teacher_id", "先生"):
        if cur.get(k_) and not d.get(k_): d[k_] = cur[k_]
    tch = os.environ.get("ARE_ATOKARA_TEACHER") or ""                    # 先生が付いていない授業に先生を付ける（iPad画面で録った授業は先生が空＝全部の授業が1つの池に混ざる穴）
    if tch and not (d.get("teacher_id") or d.get("先生")): d["teacher_id"] = tch; d["先生"] = tch
    try:                                                                 # 授業の名前が空なら、日付（録音の名前）と板書の最初の問題の式で埋める
        import re
        if not d.get("日付"):
            machi_ = os.path.join(os.path.dirname(data_dir), "授業の声_待ち")
            for x_ in sorted(os.listdir(machi_)) if os.path.isdir(machi_) else []:
                m_ = re.match(re.escape(lid) + r"_(\d{4})(\d{2})(\d{2})_", x_)
                if m_: d["日付"] = f"{m_.group(1)}-{m_.group(2)}-{m_.group(3)}"
        if not d.get("単元"):
            for f_ in (res.get("内部") or {}).get("枠", []):
                t_ = f_.get("text") or ""
                if f_.get("種類") == "式" and t_.startswith("y＝") and "x²" in t_ and not re.search(r"\(x[−+]|p", t_):
                    t_ = t_.replace("(", "").replace(")", "")
                    md_ = f"（{int(d['日付'][5:7])}/{int(d['日付'][8:10])}）" if d.get("日付") else ""
                    d["単元"] = f"二次関数 {t_}{md_}"; break
    except Exception: pass
    for ext in (".m4a", ".wav", ".mp3"):                                 # 本物の録音を、場面の声の元にする（無ければ AIの声になってしまう）
        if os.path.exists(os.path.join(dirp, "audio" + ext)): break
    else:
        machi = os.path.join(os.path.dirname(data_dir), "授業の声_待ち")
        cand = sorted(x for x in os.listdir(machi) if x.startswith(lid + "_")) if os.path.isdir(machi) else []
        if cand: shutil.copy2(os.path.join(machi, cand[-1]), os.path.join(dirp, "audio" + os.path.splitext(cand[-1])[1].lower()))
    scenes = kiru.kiru(d)
    json.dump(scenes, open(os.path.join(dirp, "scenes.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    if make_nb:
        from pipeline import make_notebook
        nb, _ = make_notebook(scenes); json.dump(nb, open(os.path.join(dirp, "notebook.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    json.dump(d, open(lp, "w", encoding="utf-8"), ensure_ascii=False, indent=1)     # 最後に書く
    try:
        import shiki_hyouki; shiki_hyouki.DATA = data_dir; shiki_hyouki.apply_lesson(lid, ai=False)
    except Exception: pass
    rd = atokara.frames_to_readings(res)
    vl = [{"行ID": l["行ID"], "t": atokara.sec(l["t"]), "text": l["言葉"]} for l in d["行"]]
    ita_yomu.zu_ura(lid, rd, vl)
    n = len(bunrui.build_lesson(lid, board_events=atokara.to_events_frames(res))["cards"])
    return {"場面": len(scenes), "行": len(d["行"]), "カード": n}

def _lockfile(dirp): return os.path.join(dirp, "あとから", ".結び走行中")
def _lock(dirp, stale=1800):
    """結びの走行中の札。同じ授業を同時に2つ回さない（本体の自動起動と、見張り・測りの道具が重ならない）。30分たった札は古いので奪う。"""
    p = _lockfile(dirp); os.makedirs(os.path.dirname(p), exist_ok=True)
    try:
        if os.path.exists(p) and time.time() - os.path.getmtime(p) > stale: os.remove(p)
        fd = os.open(p, os.O_CREAT | os.O_EXCL | os.O_WRONLY); os.write(fd, str(os.getpid()).encode()); os.close(fd); return True
    except FileExistsError: return False
def _unlock(dirp):
    try: os.remove(_lockfile(dirp))
    except OSError: pass

_RUN = set(); _RLOCK = threading.Lock()
def joutai(lid, data_dir):
    """この授業の『結び(板書と声を結ぶ)』の状態。戻り：{状態: 結んだ|結んでいる最中|まだ結んでいません|対象外, 理由}。黙って止まらないように、確かめ画面・授業の一覧に出す。"""
    dirp = os.path.join(data_dir, lid); ex = os.path.exists
    if ex(os.path.join(dirp, "あとから", "結果.json")): return {"状態": "結んだ", "理由": ""}
    if not ex(os.path.join(dirp, "ita.jsonl")) and not ex(os.path.join(dirp, "単語の時刻.json")): return {"状態": "対象外", "理由": "板書の線も声の時刻も届いていない授業"}
    lk = _lockfile(dirp)
    if lid in _RUN: return {"状態": "結んでいる最中", "理由": "本体が裏で回しています（数分）"}
    if ex(lk) and time.time() - os.path.getmtime(lk) <= 1800: return {"状態": "結んでいる最中", "理由": "裏で回しています（数分）"}
    miss = [n for n, f in (("板書の線(ita.jsonl)", "ita.jsonl"), ("声の時刻(単語の時刻.json)", "単語の時刻.json")) if not ex(os.path.join(dirp, f))]
    if miss: return {"状態": "まだ結んでいません", "理由": "まだ届いていない物：" + "・".join(miss)}
    why = "条件はそろっているが、結びがまだ回っていません"
    try:
        rec = json.load(open(os.path.join(dirp, "取り込み記録.json"), encoding="utf-8")); bad = [x for x in rec.get("段", []) if x.get("結果") == "失敗"]
        if bad: why = "結びが失敗：" + str(bad[-1].get("生のエラー") or "")[:120]
    except Exception: pass
    return {"状態": "まだ結んでいません", "理由": why}

def merge_machi(lid, data_dir, machi_dir):
    """授業の線の待ち置き場(授業の線_待ち/<授業ID>.ita.jsonl)に新しい出来事があれば、授業の ita.jsonl へ足す（登録のあとに届いた分も取りこぼさない）。"""
    mp = os.path.join(machi_dir, lid + ".ita.jsonl"); dirp = os.path.join(data_dir, lid)
    if os.path.exists(mp) and os.path.exists(os.path.join(dirp, "lesson.json")):
        import shutil
        with open(mp, "rb") as a_, open(os.path.join(dirp, "ita.jsonl"), "ab") as b_: shutil.copyfileobj(a_, b_)
        os.replace(mp, mp + ".写し済み." + time.strftime("%H%M%S"))

def ensure(lid, data_dir, machi_dir=None, retry_failed=True):
    """本体の側から結びを起動する（見張りが止まっていても動く）。板書の線と声の時刻がそろい、まだ結んでいなければ、裏で tsunagi.run を1つだけ起動。戻り：状態の辞書。"""
    try:
        if machi_dir: merge_machi(lid, data_dir, machi_dir)
    except Exception as e: return {"状態": "まだ結んでいません", "理由": "線の待ち置き場を写せなかった：" + type(e).__name__}
    j = joutai(lid, data_dir)
    if j["状態"] != "まだ結んでいません" or "届いていない" in j["理由"]: return j
    if not retry_failed and "結びが失敗" in j["理由"]: return j        # 起動時の見回りでは、失敗した授業を黙って何度もAIで回し直さない
    with _RLOCK:
        if lid in _RUN: return {"状態": "結んでいる最中", "理由": "起動済み"}
        _RUN.add(lid)
    def _go():
        try: run(lid, data_dir)
        except Exception as e: print("結びの自動起動で失敗", lid, type(e).__name__, str(e)[:200], file=sys.stderr, flush=True)
        finally:
            with _RLOCK: _RUN.discard(lid)
    threading.Thread(target=_go, daemon=True).start()
    return {"状態": "結んでいる最中", "理由": "本体が起動しました"}

def atokara_run(lid, data_dir, make_nb=True):
    """取り込みの中で呼ぶ（tsunagi.run から）。板書の線(ita.jsonl)と単語の時刻(単語の時刻.json)が揃っていれば回す。戻り：記録 dict／揃っていなければ None"""
    import atokara, ita_yomu
    dirp = os.path.join(data_dir, lid); ip = os.path.join(dirp, "ita.jsonl"); wp = os.path.join(dirp, "単語の時刻.json")
    if not (os.path.exists(ip) and os.path.exists(wp)): return None
    if not _lock(dirp): return {"メモ": "別の所でこの授業の結びを回している最中なので、ここでは回しません（同じ授業は1回）"}
    try: return _atokara_run(lid, data_dir, make_nb, dirp, ip, wp)
    finally: _unlock(dirp)

def _atokara_run(lid, data_dir, make_nb, dirp, ip, wp):
    import atokara, ita_yomu
    ev = [json.loads(l) for l in open(ip, encoding="utf-8") if l.strip()]
    words = json.load(open(wp, encoding="utf-8"))["utts"]
    ap = os.path.join(dirp, "Apple.json"); apple = json.load(open(ap, encoding="utf-8")) if os.path.exists(ap) else None
    out = os.path.join(dirp, "あとから")
    tch_ = ""
    try: import musubi_kuse; tch_ = json.load(open(os.path.join(dirp, "lesson.json"), encoding="utf-8")).get("teacher_id") or os.environ.get("ARE_ATOKARA_TEACHER") or ""; reidai = musubi_kuse.reidai(tch_) if tch_ else ""
    except Exception: reidai = ""                                      # その先生の帳があれば、AIへの頼み文に過去の直しを例として入れる
    res = atokara.michi(ev, words, out, apple=apple, reidai=reidai, teacher=tch_)
    res["_dir"] = out
    ap_r = _apply_lesson(lid, data_dir, res, make_nb)
    return {"あとから": {k: v for k, v in res["段"].items() if k in ("①板書を1枚で読む", "②枠に線を集める", "③声をかけらに切る", "⑤聞き違い直し", "門番の旗")}, "反映": ap_r, "費用$": res["費用$"]}

def kakunin_hanei(lid, data_dir):
    """先生が確かめた結果を入れて作り直す（AIなし・速い）。"""
    dirp = os.path.join(data_dir, lid); res = json.load(open(os.path.join(dirp, "あとから", "結果.json"), encoding="utf-8")); res["_dir"] = os.path.join(dirp, "あとから")
    return _apply_lesson(lid, data_dir, res, make_nb=False)
