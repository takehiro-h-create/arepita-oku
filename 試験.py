#!/usr/bin/env python3
"""1本で回す試験。  python3 試験.py [--質問数 N] [--声は保存済みで]
  ① 奥のサーバーを一時の場所で起こし、今年・去年の台本を登録して、30問を /ask に通して数字を出す
     （根拠の無い文・門番が落とした文・まだ無いと言えた数・探し落とし・当てはめの正解）
  ③ 部品の試験（試験_部品.py：式に戻す・クセ帳・一歩カード・質問の種類で探す・門番・板書を読む係・AIが直す・ちがうかも・長い授業）。鍵なし・架空データ
  ② 授業2分の合成音を声→文字にして、台本と比べる（読み直しの層の前・後）。
     AMIVOICE_APPKEY があれば AmiVoice へ120秒を1回だけ送る。無ければ 見本データ/保存済みの返し を使う（送信なし）。
AIの口（ANTHROPIC_API_KEY / claude / 試し口）は ai.py が選ぶ。試し口のときの①の数字は『AIの答えの質』ではなく配線の確認。"""
import functools, builtins
print = functools.partial(builtins.print, flush=True)
import json, os, re, subprocess, sys, tempfile, time, unicodedata, difflib, urllib.request, argparse
H = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, os.path.join(H, "コード"))
ap = argparse.ArgumentParser(); ap.add_argument("--質問数", type=int); ap.add_argument("--声は保存済みで", action="store_true"); a = ap.parse_args()
import ai, yomi
PORT = os.environ.get("ARE_PORT", "18790"); URL = f"http://127.0.0.1:{PORT}"; D = os.path.join(H, "見本データ")
print("=" * 60); print("AIの口:", ai.backend(), "／ 声の口:", "AmiVoice" if (os.environ.get("AMIVOICE_APPKEY") and not a.声は保存済みで) else "保存済みの返し(送信なし)"); print("=" * 60)

# ① 30問
tmp = tempfile.mkdtemp(prefix="arepita_shiken_")
env = dict(os.environ, ARE_PORT=PORT, ARE_DATA=os.path.join(tmp, "lessons"), ARE_CARDS=os.path.join(tmp, "cards"))
srv = subprocess.Popen([sys.executable, os.path.join(H, "コード", "server.py")], env=env, stdout=open(os.path.join(tmp, "server.log"), "w"), stderr=subprocess.STDOUT)
try:
    for _ in range(40):
        try: urllib.request.urlopen(URL + "/health", timeout=2); break
        except Exception: time.sleep(0.5)
    else: sys.exit("サーバーが起きませんでした。" + os.path.join(tmp, "server.log") + " を見てください")
    def post(path, body):
        r = urllib.request.Request(URL + path, json.dumps(body).encode(), {"Content-Type": "application/json"}); return json.loads(urllib.request.urlopen(r, timeout=300).read())
    for f in ("daihon_kotoshi.json", "daihon_kyonen.json"):
        r = post("/lesson", json.load(open(os.path.join(D, f), encoding="utf-8"))); print("登録", r["lesson_id"], "場面", r["scenes"], "教え帳", r["notebook_items"])
    cmd = [sys.executable, os.path.join(H, "コード", "kazoeru.py"), os.path.join(D, "質問30問.json"), "--kotoshi", "L-KOTOSHI", "--kyonen", "L-KYONEN", "--url", URL, "--force"]
    if a.質問数: cmd += ["--n", str(a.質問数)]
    print("\n■ ① 30問の数字（質問→答え→門番）")
    if ai.backend() == "sample": print("   ※試し口(AIではない)の数字です。配線が通ることの確認で、答えの質の数字ではありません。質を見るには ANTHROPIC_API_KEY か claude を使ってください。")
    subprocess.run(cmd, env=dict(os.environ, PYTHONIOENCODING="utf-8"), check=False)
finally:
    srv.terminate()

# ② 授業2分
def norm(s): return re.sub(r"[\s、。，．・,.!?！？「」]", "", unicodedata.normalize("NFKC", s)).replace("二次", "2次").replace("二乗", "2乗")
def ratio(x, y): return round(difflib.SequenceMatcher(None, norm(x), norm(y)).ratio(), 3)
ref = json.load(open(os.path.join(D, "保存済みの返し", "正解の行.json"), encoding="utf-8")); refraw = "".join(r["text"] for r in ref); reffix = yomi.fix(refraw)["text"]
if os.environ.get("AMIVOICE_APPKEY") and not a.声は保存済みで:
    import jugyo_koe
    utts, sent = jugyo_koe.transcribe(os.path.join(D, "合成音", "授業2分.wav"), os.environ["AMIVOICE_APPKEY"], "", 400.0)   # 上限400秒：この1回(約120秒)だけ送る
    src = f"AmiVoiceへ実際に {sent:.0f} 秒を送った"
    raw = "".join(u.get("text_raw", u["text"]) for u in utts); fixed = "".join(u["text"] for u in utts)
else:
    utts = json.load(open(os.path.join(D, "保存済みの返し", "結果_辞書なし.json"), encoding="utf-8"))["utts"]; src = "保存済みの返し(送信なし)"
    raws = ["".join(w["w"] or "" for w in u["words"]) for u in utts]; raw = "".join(raws); fixed = "".join(yomi.fix(t, u["words"])["text"] for t, u in zip(raws, utts))
print("\n■ ② 授業2分（先生の合成音・台本と比較）:", src)
print(f"文字の一致率  層なし {ratio(refraw, raw)}  →  読み直しの層あり {ratio(reffix, fixed)}   (台本にも同じ層をかけて比べる)")
print("式が記号になった数(層で直した箇所):", sum(yomi.fix(t)["記号化"] for t in [raw]))
# ③ 部品の試験（鍵なし・AIなし・架空データ）：記事の山場ごとに、その部品が動いていることを1つずつ
r3 = subprocess.run([sys.executable, os.path.join(H, "試験_部品.py")], env=dict(os.environ, PYTHONIOENCODING="utf-8"))
print("\n終わり。サーバーの記録:", os.path.join(tmp, "server.log"))
sys.exit(r3.returncode)
