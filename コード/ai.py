#!/usr/bin/env python3
"""AIの呼び口。3通り（上から順に、使えるものを選ぶ。ARE_AI=api|claude|sample で固定もできる）：
  1. api    : 環境変数 ANTHROPIC_API_KEY があれば Anthropic API（Messages API）を直接呼ぶ
  2. claude : 無ければ、手元に Claude Code（claude コマンド）があれば claude -p で呼ぶ（そのログインを使う）
  3. sample : どちらも無ければ「試し口」。AIではなく、授業の文面を機械で拾うだけの見本の答えで動く
              （つなぎの確認・配線の試験用。答えの質の数字は意味を持たない）
呼ぶたびに 呼び出し記録.jsonl へ1行（時間・量・使った口）。鍵の値は記録にも出力にも書かない。"""
import json, subprocess, time, os, sys, datetime, re, shutil, tempfile, urllib.request, urllib.error
HERE = os.path.dirname(os.path.abspath(__file__))
LOG = os.path.join(HERE, "..", "呼び出し記録.jsonl")
MODELS = {"sonnet": "claude-sonnet-5-5", "opus": "claude-opus-5-5", "haiku": "claude-haiku-5-5"}   # 名前は公式の一覧で確認。ARE_API_MODEL で全部差し替え可

def backend():
    b = os.environ.get("ARE_AI", "").strip().lower()
    if b in ("api", "claude", "sample"): return b
    if os.environ.get("ANTHROPIC_API_KEY"): return "api"
    if shutil.which("claude"): return "claude"
    return "sample"

def _api(system, user, model, timeout):
    body = json.dumps({"model": os.environ.get("ARE_API_MODEL") or MODELS.get(model, model), "max_tokens": 4096,
                       "system": system, "messages": [{"role": "user", "content": user}]}).encode()
    req = urllib.request.Request("https://api.anthropic.com/v1/messages", body,
                                 {"content-type": "application/json", "anthropic-version": "2023-06-01", "x-api-key": os.environ["ANTHROPIC_API_KEY"]})
    try:
        j = json.loads(urllib.request.urlopen(req, timeout=timeout).read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        return {"result": "", "error": f"HTTP {e.code} " + e.read().decode("utf-8", "replace")[:200]}
    except Exception as e:
        return {"result": "", "error": type(e).__name__}
    u = j.get("usage", {})
    return {"result": "".join(c.get("text", "") for c in j.get("content", []) if c.get("type") == "text"),
            "usage": {"input_tokens": u.get("input_tokens"), "output_tokens": u.get("output_tokens")}}

def _claude(system, user, model, timeout):
    cmd = ["claude", "-p", "--model", model, "--output-format", "json", "--system-prompt", system, "--tools", "", "--no-session-persistence",
           "--disable-slash-commands", "--setting-sources", "", "--strict-mcp-config"]
    r = subprocess.run(cmd, input=user, capture_output=True, text=True, timeout=timeout, cwd=tempfile.mkdtemp(prefix="arepita_"))   # 作業場所は毎回その場の一時フォルダ
    try: return json.loads(r.stdout)
    except Exception: return {"result": "", "error": (r.stdout + r.stderr)[:300]}

# ---- 試し口（AIではない） ------------------------------------------------------------
_STOP = ["教えて", "ください", "やり方", "どうやって", "どう", "ですか", "とは", "って", "何", "について", "方法", "を", "は", "の", "に", "が", "で", "と", "も"]
def _grams(s):
    for w in _STOP: s = s.replace(w, " ")
    s = re.sub(r"[\s、。？?！!「」（）()]", "", s); return {s[i:i + 2] for i in range(len(s) - 1)}
def _scenes(user):
    """前置き（場面の文字列）から [(scene_id, 見出し, [先生の行…])] を読み戻す。"""
    out = []
    for blk in re.split(r"(?=【場面 )", user):
        m = re.match(r"【場面 (\S+?)】(.*?)\(", blk)
        if not m: continue
        lines = [l.split("先生:", 1)[1].strip() for l in blk.splitlines() if l.strip().startswith("先生:")]
        out.append((m.group(1), m.group(2).strip(), [re.sub(r"\s*←指す:.*$", "", l) for l in lines]))
    return out
def _sample(system, user, label):
    sc = _scenes(user)
    if label == "教え帳":
        items = [{"kind": "解き方", "text": ls[0][:80], "scene_ids": [sid]} for sid, _h, ls in sc if ls]
        return json.dumps({"items": items}, ensure_ascii=False)
    if label == "答える":
        q = re.search(r"生徒の質問: (.*)", user).group(1); qg = _grams(q)
        best = max(sc, key=lambda s: len(qg & _grams(s[1] + "".join(s[2]))), default=None)
        if not best or len(qg & _grams(best[1] + "".join(best[2]))) < 2:
            return json.dumps({"no_material": True, "sentences": []}, ensure_ascii=False)
        return json.dumps({"no_material": False, "sentences": [{"text": t, "kind": "やり方", "scene_ids": [best[0]]} for t in best[2][:2]]}, ensure_ascii=False)
    if label == "門番": return json.dumps({"ng": []})
    if label == "当てはめ採点": return json.dumps({"ok": False})
    return "{}"

def ask(system, user, label, model="sonnet", timeout=300):
    b = backend(); t0 = time.time()
    if b == "api": j = _api(system, user, model, timeout)
    elif b == "claude": j = _claude(system, user, model, timeout)
    else: j = {"result": _sample(system, user, label), "usage": {}}
    dt = time.time() - t0; u = j.get("usage", {})
    rec = {"at": datetime.datetime.now().isoformat(timespec="seconds"), "label": label, "backend": b, "model": model if b != "sample" else None,
           "sec": round(dt, 1), "cost_usd": j.get("total_cost_usd"), "in": u.get("input_tokens"), "out": u.get("output_tokens"),
           "error": j.get("error") or (j.get("is_error") and j.get("result"))}
    try:
        with open(LOG, "a", encoding="utf-8") as f: f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    except OSError: pass
    return j.get("result", ""), rec

def count_today():
    n = 0; today = datetime.date.today().isoformat()
    if os.path.exists(LOG):
        for l in open(LOG, encoding="utf-8"):
            if json.loads(l)["at"].startswith(today): n += 1
    return n

if __name__ == "__main__":
    print("使う口:", backend())
    out, rec = ask("あなたは短く答える。", sys.argv[1] if len(sys.argv) > 1 else "「はい」とだけ答えて", "ping")
    print(out, rec)
