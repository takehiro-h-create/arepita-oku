#!/usr/bin/env python3
"""門番の数え方：試験の質問を /ask に通し、数字を出す。
使い方: python3 kazoeru.py 質問.json --kotoshi L-今年ID [--kyonen L-去年ID] [--hint L-今日ID] [--n 件数]
質問.json（データ担当チームの形に合わせて読む。鍵の名前は下の get で幾つか許す）:
  {"質問":[{"番号":1,"質問":"...","種類":"授業にある|授業に無い","年":"今年|去年",
            "根拠":[{"行ID":"K03","場面番号":2}], "当てはめ":false, "入れてはいけない":["..."]}]}
出す数字（設計書4章）:
  ①根拠の無い文＝「やり方」なのに場面が空/存在しない、「当てはめ」なのに from が無い/範囲外（機械で数える・分母=答えの全文）
  ②門番が落とした文＝AIの門番が結べないと判断して落とした文（分母=作られた全文）
  ③探し落とし＝授業にある質問なのに、根拠の場面を1つも引いていない（全部引けていない=「一部」も別に数える）
  ④取り違え＝去年/今年の場面を取り違えた（根拠と別の授業の場面だけを引いた）
  ⑤授業に無い質問に「まだ無い」と言えた数（分母=授業に無い質問）／あるのに「無い」と言った数
  ⑥入れてはいけない内容が答えに出た数（あれば）
1日2周までの印を 測定回数.json に残す。"""
sys_path_fix = None
import json, sys, os, argparse, datetime, urllib.request, urllib.error, time
HERE = os.path.dirname(os.path.abspath(__file__)); ROOT = os.path.join(HERE, "..")
def get(d, *keys, default=None):
    for k in keys:
        if k in d: return d[k]
    return default
def post(url, body):
    r = urllib.request.Request(url, json.dumps(body).encode(), {"Content-Type": "application/json"})
    try:
        return json.loads(urllib.request.urlopen(r, timeout=300).read())
    except urllib.error.HTTPError as e:           # 502など：その問いは「失敗」として数え、次へ進む
        try: return json.loads(e.read())
        except Exception: return {"error": f"HTTP {e.code}"}
    except Exception as e:
        return {"error": str(e)[:200]}

def main():
    ap = argparse.ArgumentParser(); ap.add_argument("file"); ap.add_argument("--kotoshi", required=True)
    ap.add_argument("--kyonen"); ap.add_argument("--hint"); ap.add_argument("--n", type=int)
    ap.add_argument("--url", default="http://127.0.0.1:8790"); ap.add_argument("--force", action="store_true")
    a = ap.parse_args()
    cnt_path = os.path.join(ROOT, "測定回数.json"); today = datetime.date.today().isoformat()
    cnt = json.load(open(cnt_path)) if os.path.exists(cnt_path) else {}
    if False:   # 12/10 23:35 開発者の指示→司令塔：1日2周の上限は外した（回数の記録だけ続ける）
        print("止め：今日は30問の測定を2周済み（開発者12/10 23:27の条件）。司令塔へ。"); sys.exit(2)
    Q = json.load(open(a.file, encoding="utf-8")); Q = Q["質問"] if isinstance(Q, dict) else Q
    if a.n: Q = Q[:a.n]
    life = {"今年": a.kotoshi, "去年": a.kyonen}
    rows = []; M = dict(sent=0, no_ground=0, gate_drop=0, ar=0, miss_all=0, miss_part=0, mixup=0,
                        nasi=0, nasi_ok=0, ari=0, ari_false_none=0, forbid=0, secs=[], made=0, no_ground_made=0, kept=0, fail=0, cross=0, extra=0)
    for q in Q:
        text = get(q, "質問", "text"); kind = get(q, "種類", default="授業にある"); yr = get(q, "年", default="今年")
        want = {f'{life.get("去年" if g.get("台本") == "kyonen" else "今年" if g.get("台本") == "kotoshi" else yr)}#{g.get("場面番号")}' for g in (get(q, "根拠", default=[]) or [])}
        res = post(a.url + "/ask", {"student_id": "S-TEST", "text": text, "lesson_hint": a.hint or a.kotoshi})
        if res.get("error"):
            M["fail"] += 1; rows.append({"番号": get(q, "番号", "id"), "質問": text, "失敗": res["error"]}); continue
        sents = res.get("sentences", []); cited = {s for x in sents for s in x.get("scene_ids", [])}
        st = res.get("stats", {}); M["secs"].append(res.get("sec", 0))
        M["gate_drop"] += st.get("gate_dropped", 0); M["sent"] += st.get("made", 0); M["no_ground_made"] += st.get("no_ground_made", 0); M["kept"] += len(sents)
        have = {x["scene_id"] for x in res.get("scenes", [])}
        ng = 0                                   # 配る答えに残った「根拠の無い文」（0であるべき・別に確かめる）
        for i, x in enumerate(sents):
            if x["kind"] == "やり方" and not (x.get("scene_ids") and all(c in have for c in x["scene_ids"])): ng += 1
            elif x["kind"] == "当てはめ" and not (isinstance(x.get("from"), int) and 0 <= x["from"] < len(sents) and sents[x["from"]]["kind"] == "やり方"): ng += 1
        M["no_ground"] += ng
        row = {"番号": get(q, "番号", "id"), "質問": text, "種類": kind, "崩れ方": q.get("崩れ方"), "無いの内訳": q.get("無いの内訳"), "答えた文": len(sents), "根拠なし": ng,
               "引いた場面": sorted(cited), "正解の場面": sorted(want), "card": bool(res.get("card"))}
        if "無い" in kind:
            M["nasi"] += 1; ok = bool(res.get("card")) and not sents; M["nasi_ok"] += ok; row["まだ無いと言えた"] = ok
        else:
            M["ar"] += 1
            if res.get("card"): M["ari_false_none"] += 1; row["あるのに無いと言った"] = True
            if want:
                hit = cited & want
                if not hit:
                    M["miss_all"] += 1; row["探し落とし"] = "全部"
                    if cited and not any(c.split("#")[0] == next(iter(want)).split("#")[0] for c in cited): M["mixup"] += 1; row["取り違え"] = True
                elif hit != want: M["miss_part"] += 1; row["探し落とし"] = "一部"
        if want and cited:
            wl = next(iter(want)).split("#")[0]
            if any(c.split("#")[0] != wl for c in cited): M["cross"] += 1; row["別の授業の場面も引いた"] = True   # 参考：取り違えの疑い
        if want and cited:
            ex = len(cited - want); M["extra"] += ex; row["余計に引いた場面数"] = ex
        alltext = "".join(x["text"] for x in sents)
        ap_ = q.get("当てはめ")
        if ap_ and sents:                       # 当てはめ問題：答えの数式が正しい答えと一致するか（別のAI呼び出しで判定）
            sys.path.insert(0, HERE); from ai import ask as _ask
            o, _ = _ask("あなたは数学の採点者。JSONのみで答える。", f"質問: {text}\n生徒への答え: {alltext}\n正しい答え（平方完成した形）: {ap_.get('正しい答え')}\n"
                        "答えの中の最終の式が正しい答えと数学的に同じなら true。出力: {\"ok\": true|false}", "当てはめ採点")
            try: row["当てはめ正解"] = bool(json.loads(o[o.index("{"):o.rindex("}") + 1])["ok"])
            except Exception: row["当てはめ正解"] = None
            M["ap"] = M.get("ap", 0) + 1; M["ap_ok"] = M.get("ap_ok", 0) + (1 if row["当てはめ正解"] else 0)
        elif ap_: M["ap"] = M.get("ap", 0) + 1; row["当てはめ正解"] = False
        bad = [w for w in (get(q, "入れてはいけない", default=[]) or []) if w and w in alltext]
        if bad: M["forbid"] += 1; row["入れてはいけない"] = bad
        rows.append(row)
    ts = datetime.datetime.now().strftime("%Y%m%d_%H%M")
    avg = round(sum(M["secs"]) / max(1, len(M["secs"])), 1)
    
    ok_n = len(Q) - M["fail"]
    sumry = (f'質問{len(Q)}問（授業にある{M["ar"]}・無い{M["nasi"]}）／AIの失敗で数えられなかった問 {M["fail"]}\n'
             f'作られた答えの全文 {M["sent"]}\n'
             f'①作られた時点の根拠の無い文（機械で確認・落とす前） {M["no_ground_made"]}/{M["sent"]}\n'
             f'②門番AIが落とした文 {M["gate_drop"]}/{M["sent"]}\n'
             f'③配る答えに残った根拠の無い文（0であるべき） {M["no_ground"]}/{M["kept"]}\n'
             f'参考：期待と別の授業の場面も引いた問 {M["cross"]}/{M["ar"]}\n'
             f'参考：余計に引いた場面（1問あたり平均） {round(M["extra"]/max(1,M["ar"]),2)}\n'
             f'探し落とし 全部{M["miss_all"]}/{M["ar"]}・一部{M["miss_part"]}/{M["ar"]}\n去年今年の取り違え {M["mixup"]}\n'
             f'「まだ無い」と言えた {M["nasi_ok"]}/{M["nasi"]}・あるのに無いと言った {M["ari_false_none"]}/{M["ar"]}\n'
             f'当てはめ問題の正解 {M.get("ap_ok", 0)}/{M.get("ap", 0)}\n'
             f'入れてはいけない内容が出た {M["forbid"]}問\n1問の平均 {avg}秒')
    out = os.path.join(ROOT, "測定", f"{ts}_結果"); os.makedirs(os.path.dirname(out), exist_ok=True)
    json.dump({"数字": {k: v for k, v in M.items() if k != "secs"}, "平均秒": avg, "行": rows}, open(out + ".json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    open(out + ".md", "w", encoding="utf-8").write("# 門番の数字 " + ts + "\n\n" + sumry.replace("\n", "  \n") + "\n")
    if a.n is None: cnt[today] = cnt.get(today, 0) + 1; json.dump(cnt, open(cnt_path, "w"))
    print(sumry); print("→", out + ".md")
if __name__ == "__main__": main()
