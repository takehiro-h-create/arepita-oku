"""授業の声（先生）→ 時刻つきの文字 → 台本(JSON)。AmiVoiceを使う。
流れ：音声 → ffmpegで16kHzのwav → 無音で45秒以内に区切る → 区切りごとにAmiVoiceへ → 時刻を足し直す
      → 発話ごとに1行 → 合図の言葉と間で場面に切る → kiru が読める台本の形にする。
送る秒数は 測定回数.json に積み、合計が上限を超えるときは送らない（無料枠は月60分）。"""
import json, os, re, subprocess, tempfile, datetime
import koe

HERE = os.path.dirname(os.path.abspath(__file__)); LEDGER = os.path.join(HERE, "..", "測定回数.json")
CHUNK_MAX = 45.0

def duration(path):
    r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", path], capture_output=True, text=True)
    return float(r.stdout.strip())

def ledger():
    try: return json.load(open(LEDGER, encoding="utf-8"))
    except Exception: return {}

def ledger_add(sec, key="amivoice_sec"):
    d = ledger(); d[key] = round(d.get(key, 0) + sec, 1)
    day = datetime.date.today().isoformat(); d.setdefault(key + "_日別", {})[day] = round(d.get(key + "_日別", {}).get(day, 0) + sec, 1)
    json.dump(d, open(LEDGER, "w", encoding="utf-8"), ensure_ascii=False, indent=1)

def to_wav(src, dst):
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", src, "-ac", "1", "-ar", "16000", dst], check=True)

def cut_points(wav, total):
    """無音の真ん中で区切る。各区間が CHUNK_MAX 以内になるように。返す: [(開始,終了),...]"""
    r = subprocess.run(["ffmpeg", "-i", wav, "-af", "silencedetect=noise=-35dB:d=0.35", "-f", "null", "-"], capture_output=True, text=True)
    starts = [float(x) for x in re.findall(r"silence_start: ([0-9.]+)", r.stderr)]
    ends = [float(x) for x in re.findall(r"silence_end: ([0-9.]+)", r.stderr)]
    mids = [(a + b) / 2 for a, b in zip(starts, ends)]
    out, t0 = [], 0.0
    while total - t0 > CHUNK_MAX:
        cand = [m for m in mids if t0 + 5 < m <= t0 + CHUNK_MAX]
        cut = cand[-1] if cand else t0 + CHUNK_MAX
        out.append((t0, cut)); t0 = cut
    out.append((t0, total)); return out

def transcribe(audio_path, key, words="", max_total_sec=float(os.environ.get("ARE_AMIVOICE_MAX","2400"))):
    """戻り: (発話の列[{t_start,t_end,text,words}], 送った秒数)"""
    tmp = tempfile.mkdtemp(); wav = os.path.join(tmp, "a.wav"); to_wav(audio_path, wav)
    total = duration(wav)
    if ledger().get("amivoice_sec", 0) + total > max_total_sec:
        raise RuntimeError(f"AmiVoiceに送る秒数の上限({max_total_sec:.0f}秒)を超えるので送りません(いま積算{ledger().get('amivoice_sec',0):.0f}秒+今回{total:.0f}秒)")
    utts, sent = [], 0.0
    for i, (a, b) in enumerate(cut_points(wav, total)):
        piece = os.path.join(tmp, f"p{i}.wav")
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-ss", f"{a:.3f}", "-to", f"{b:.3f}", "-i", wav, piece], check=True)
        data = open(piece, "rb").read()
        j = koe._post(key, data, words); sent += b - a; ledger_add(b - a)
        e = koe.error_of(j)
        if e: raise RuntimeError("AmiVoiceのエラー: " + e)
        for res in j.get("results", []):
            toks = res.get("tokens", [])
            if not toks or not res.get("text"): continue
            utts.append({"t_start": a + toks[0].get("starttime", 0) / 1000, "t_end": a + toks[-1].get("endtime", 0) / 1000,
                         "text": res["text"], "words": [{"w": t.get("written"), "r": t.get("spoken"), "t_start": a + t.get("starttime", 0) / 1000, "t_end": a + t.get("endtime", 0) / 1000} for t in toks]})
    return split_utts(utts), sent

DIARIZE_MAX_SEC = 500.0   # 同期HTTPは16MiBまで＝16kHzモノラルで約520秒。話者ラベルはリクエストごとに独立なので、話者分離は1回で送れる長さに限る

def transcribe_diarized(audio_path, key, words="", max_total_sec=float(os.environ.get("ARE_AMIVOICE_MAX", "2400"))):
    """話者分離つき(同期HTTP・1回で送る)。戻り: (発話の列[{t_start,t_end,text,words,label}], 送った秒数)。
    ARE_DIARIZE_FAKE=返しのJSONのパス があれば、AmiVoiceへ送らずその返しを使う(配線の試験用・0秒)。"""
    tmp = tempfile.mkdtemp(); wav = os.path.join(tmp, "a.wav"); to_wav(audio_path, wav); total = duration(wav)
    if total > DIARIZE_MAX_SEC: raise RuntimeError(f"話者分離つきで1回に送れるのは約{DIARIZE_MAX_SEC:.0f}秒までです(今回{total:.0f}秒)。話者ラベルは送るたびに別物になるため、分けて送りません")
    fake = os.environ.get("ARE_DIARIZE_FAKE")
    if fake: j = json.load(open(fake, encoding="utf-8")); sent = 0.0
    else:
        if ledger().get("amivoice_sec", 0) + total > max_total_sec:
            raise RuntimeError(f"AmiVoiceに送る秒数の上限({max_total_sec:.0f}秒)を超えるので送りません(いま積算{ledger().get('amivoice_sec',0):.0f}秒+今回{total:.0f}秒)")
        j = koe._post(key, open(wav, "rb").read(), words, diarize=True); sent = total; ledger_add(total)
        e = koe.error_of(j)
        if e: raise RuntimeError("AmiVoiceのエラー: " + e)
    utts = []
    for res in j.get("results", []):
        cur, lab = [], None
        for t in res.get("tokens", []):
            lb = t.get("label") or lab                      # ラベルが付かない単語は直前の話者
            if cur and lb != lab: utts.append((lab, cur)); cur = []
            lab = lb; cur.append(t)
        if cur: utts.append((lab, cur))
    out = []
    for lab, ts in utts:
        ws = [{"w": t.get("written"), "r": t.get("spoken"), "t_start": t.get("starttime", 0) / 1000, "t_end": t.get("endtime", 0) / 1000} for t in ts]
        for u in split_utts([{"words": ws}]): u["label"] = lab; out.append(u)
    return out, sent

def assign_roles(utts):
    """仮の決め方：一番長く話したラベル＝先生。ほかは話し始めた順に 生徒1・生徒2…（名前は声から特定しない）。"""
    dur = {}; first = {}
    for u in utts:
        lb = u.get("label") or "?"; dur[lb] = dur.get(lb, 0) + (u["t_end"] - u["t_start"]); first.setdefault(lb, u["t_start"])
    if not dur: return {}
    teacher = max(dur, key=dur.get); roles = {teacher: "先生"}
    for i, lb in enumerate(sorted((l for l in dur if l != teacher), key=lambda l: first[l]), 1): roles[lb] = f"生徒{i}"
    return roles

def split_utts(utts, gap=1.0):
    """AmiVoiceは区切りの中の発話をひとかたまりで返すことがある。単語の時刻の間が gap 秒以上あれば行を分ける。"""
    out = []
    for u in utts:
        cur = []
        for w in u["words"]:
            if cur and w["t_start"] - cur[-1]["t_end"] >= gap:
                out.append(cur); cur = []
            cur.append(w)
        if cur: out.append(cur)
    res = []
    for ws in out:
        raw = "".join(x["w"] or "" for x in ws); u = {"t_start": ws[0]["t_start"], "t_end": ws[-1]["t_end"], "text": raw, "words": ws}
        if os.environ.get("ARE_YOMI", "1") == "1":            # 読み直しの層：式の記号に直す（元の文字は text_raw に残す）
            import yomi
            y = yomi.fix(raw, ws); u.update({"text": y["text"], "text_raw": y["text_raw"], "読み直し": y["applied"], "記号化": y["記号化"]})
        res.append(u)
    return res

CUE = re.compile(r"(例|0)\s*[0-9０-９一二三四五六七八九]")   # 「例1」が「01」と聞こえることがある
LEAD = re.compile(r"^(最初は|次は|では|それでは)")      # 話の切り出しの合図（「次に」「最後に」は説明の途中でも使うので入れない）
def mmss(t): return f"{int(t)//60}:{int(t)%60:02d}"

def to_script(utts, lesson_id, nen, teacher, end_t=None, gap_cut=15.0):
    """発話の列 → 台本の形（行・場面）。板書は音声からは取れない(空)。
    場面の切り方(AIなし)：行の頭12文字以内に『例N』／行頭が『最初は・次は・では・それでは』なら新しい場面／発話の間が gap_cut(15)秒以上でも新しい場面。"""
    lines, scenes, cur = [], [], None
    for i, u in enumerate(utts):
        teach = u.get("who", "先生") == "先生"          # 生徒の発話では新しい場面を始めない(先生の切り出しだけで切る)
        new = cur is None or (teach and (bool(CUE.search(u["text"][:12])) or bool(LEAD.search(u["text"])) or (u["t_start"] - utts[i - 1]["t_end"] >= gap_cut)))
        if new:
            cur = {"場面番号": f"S{len(scenes)+1:02d}", "見出し": u["text"][:14], "教材": None, "問題": None, "始め": mmss(u["t_start"]), "終わり": None}
            scenes.append(cur)
        cur["終わり"] = mmss(u["t_end"])
        lines.append({"行ID": f"A{i+1:03d}", "話す人": u.get("who", "先生"), "言葉": u["text"], "板書": [], "指す": None, "場面番号": cur["場面番号"], "印": [], "t": mmss(u["t_start"])})
    for k in range(len(scenes) - 1): scenes[k]["終わり"] = scenes[k + 1]["始め"]
    if end_t is not None and scenes: scenes[-1]["終わり"] = mmss(end_t)
    return {"lesson_id": lesson_id, "id": lesson_id, "年": nen, "先生": teacher, "teacher_id": teacher, "場面": scenes, "行": lines, "出どころ": "AmiVoice文字起こし"}
