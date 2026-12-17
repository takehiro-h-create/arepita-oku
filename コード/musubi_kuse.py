"""結びのクセ帳（先生ごと）。先生が確かめ画面で決めた『このかけらはどの板書か』の事実を、先生ごとの帳に積み、次の授業から機械が先に使う。
積むのは事実だけ（かけらの言葉・その形（次の板書の書き始めまで何秒／前の板書の終わりから何秒）・機械の2つの答え・先生の決め）。規則は人が書き足さない。
使い方：①AIへの頼み文に『この先生の過去の直し』を例として数件入れる（reidai）②同じ形で先生が同じ向きに2回以上決めていたら、機械が先にその向きで結び、旗は立てたまま『先生の前の決めに合わせました』と出す（yosoku）。
向き＝先生が決めた板書が、そのかけらの『前（かけらの始めまでに書き始めた最後の板書）』か『次（かけらの始めより後に書き始める最初の板書）』か『なし』か。"""
import os, json, time, threading

_ctx = {}; LOCK = threading.Lock()
def init(data_dir): _ctx["DATA"] = data_dir
def _dir():
    if "DATA" not in _ctx: return None                  # 初期化前（帳の置き場が決まっていない）＝帳は無い物として扱う
    d = os.path.join(os.path.dirname(_ctx["DATA"].rstrip("/")), "結びクセ帳"); os.makedirs(d, exist_ok=True); return d
def _path(teacher): return os.path.join(_dir(), (teacher or "").replace("/", "_") + ".jsonl") if _dir() else None

def _fr(frames): return sorted((f for f in frames if f.get("t") is not None and f.get("本数", 1) > 0), key=lambda f: f["t"])
def mae_tsugi(k, frames):
    """そのかけらの『前』と『次』の板書（前＝かけらの始めまでに書き始めた最後の板書／次＝かけらの始めより後に書き始める最初の板書）。"""
    fr = _fr(frames); mae = [f for f in fr if f["t"] <= k["t"]]; tsugi = [f for f in fr if f["t"] > k["t"]]
    return (mae[-1] if mae else None), (tsugi[0] if tsugi else None)

def _b(x, edges):
    for e in edges:
        if x < e: return f"{e}秒未満"
    return f"{edges[-1]}秒以上"
def katachi(k, frames):
    """かけらの『形』＝次の板書の書き始めまで何秒（かけらの終わりから）・前の板書の書き終わりから何秒（かけらの始めまで）。数字は粗い目盛りに丸める。"""
    mae, tsugi = mae_tsugi(k, frames)
    s = _b(max(0.0, tsugi["t"] - k["e"]), [2, 5, 10]) if tsugi else "次なし"
    a = _b(max(0.0, k["t"] - (mae.get("t_end") or mae["t"])), [2, 5, 10]) if mae else "前なし"
    return f"次の板書まで{s}・前の板書の後{a}"

def muki(board, k, frames):
    if board in (None, "なし"): return "なし"
    mae, tsugi = mae_tsugi(k, frames)
    if mae and board == mae["id"]: return "前"
    if tsugi and board == tsugi["id"]: return "次"
    return "他"

def yomu(teacher):
    if not _path(teacher): return []
    try: return [json.loads(l) for l in open(_path(teacher), encoding="utf-8") if l.strip()]
    except FileNotFoundError: return []

def tsumu(teacher, lid, kakera, frames, jikoku, ai, kimeta):
    """先生の決めを帳に積む。kakera=[かけら]・jikoku={id:時刻だけの板書}・ai={id:AIの板書}・kimeta={id:先生が決めた板書}（これでよい＝その時の最終）。同じ授業・同じかけらは最新の1件に置き換える。戻り：積んだ件数。"""
    if not teacher or not kimeta or not _path(teacher): return 0
    with LOCK:
        rs = [r for r in yomu(teacher) if not (r["lesson_id"] == lid and r["かけら"] in kimeta)]; n = 0
        kd = {k["id"]: k for k in kakera}
        for kid, b in kimeta.items():
            k = kd.get(kid)
            if not k: continue
            rs.append({"at": time.strftime("%Y-%m-%dT%H:%M:%S"), "lesson_id": lid, "かけら": kid, "言葉": (k.get("tx") or "")[:60], "t": k["t"], "形": katachi(k, frames),
                       "機械(時刻だけ)": jikoku.get(kid), "機械(AI)": ai.get(kid), "先生の決め": b, "向き": muki(b, k, frames),
                       "区分": "これでよい" if b == jikoku.get(kid) else "直した"}); n += 1
        with open(_path(teacher), "w", encoding="utf-8") as f:
            for r in rs: f.write(json.dumps(r, ensure_ascii=False) + "\n")
    return n

def yosoku(teacher, k, frames, kuse=None, ng_lid=None, min_n=2):
    """同じ形で、先生が同じ向きに min_n 回以上決めていて、逆の向きの決めが無ければ、その向きの板書。戻り：{向き, 板書, 件数} or None。ng_lid の授業の決めは使わない（測定用）。"""
    rs = [r for r in (kuse if kuse is not None else yomu(teacher)) if r["形"] == katachi(k, frames) and r["lesson_id"] != ng_lid]
    if not rs: return None
    cnt = {}
    for r in rs: cnt[r["向き"]] = cnt.get(r["向き"], 0) + 1
    mk, n = max(cnt.items(), key=lambda x: x[1])
    if n < min_n or len(cnt) > 1 or mk == "他": return None
    mae, tsugi = mae_tsugi(k, frames)
    b = "なし" if mk == "なし" else (mae["id"] if mk == "前" and mae else (tsugi["id"] if mk == "次" and tsugi else None))
    return {"向き": mk, "板書": b, "件数": n} if b else None

def reidai(teacher, n=4, kuse=None):
    """AIへの頼み文に足す、この先生の過去の直し（事実だけ・直した物を新しい順に n 件）。kuse を渡すとその一覧から（測定用）。"""
    rs = [r for r in (kuse if kuse is not None else yomu(teacher)) if r["区分"] == "直した"][-n:]
    if not rs: return ""
    return "【この先生の過去の直し（参考・事実だけ）】\n" + "\n".join(
        f"・「{r['言葉']}」（{r['形']}）→ 先生は『{r['向き']}』の板書に結んだ（機械は{r['機械(時刻だけ)']}と答えていた）" for r in rs) + "\n\n"
