#!/usr/bin/env python3
"""台本json(データ担当チームの形) → 場面(scenes)に切る。AIは使わない（機械で切る）。
使い方: python3 kiru.py 台本.json > scenes.json
場面 = 台本の「場面番号」が同じ行のまとまり。scene_id = <lesson_id>#<場面番号>"""
import json, sys

def sec(t):
    m, s = t.split(":"); return int(m) * 60 + int(s)

def kiru_honma(d):
    """データ担当チーム二次関数版の台本（場面[]・行[]・場面番号=S01…）を場面に切る。"""
    lid = d["lesson_id"]; out = []
    for sc in d["場面"]:
        n = sc["場面番号"]
        lines = [l for l in d["行"] if l["場面番号"] == n]
        board = []
        for l in lines:
            for b in l.get("板書", []):
                board.append({"種類": b["する"], "内容": b.get("中身", ""), "前": b.get("前"), "後": b.get("後"), "名前": b.get("名前")})
        out.append({"scene_id": f"{lid}#{n}", "lesson_id": lid, "見出し": sc.get("見出し"),
                    "t_start": sec(sc["始め"]), "t_end": sec(sc["終わり"]),
                    "lines": [{"行ID": l["行ID"], "t": sec(l["t"]), "text": l["言葉"], "who": l["話す人"],
                               "指す": l.get("指す"), "印": l.get("印", []), "表示": l.get("表示")} for l in lines],
                    "board": board, "problems": [sc["問題"]] if sc.get("問題") else []})
    return out

def kiru(d):
    if "場面" in d and d["行"] and isinstance(d["行"][0].get("場面番号"), str):
        return kiru_honma(d)
    lines = d["行"]
    end = sec(d.get("終了", lines[-1]["t"])) 
    scenes = {}
    for i, ln in enumerate(lines):
        nxt = sec(lines[i + 1]["t"]) if i + 1 < len(lines) else end
        n = ln["場面番号"]
        sc = scenes.setdefault(n, {
            "scene_id": f'{d["lesson_id"]}#{n}', "lesson_id": d["lesson_id"],
            "t_start": sec(ln["t"]), "t_end": nxt, "lines": [], "board": [], "problems": []})
        sc["t_end"] = nxt
        sc["lines"].append({"行ID": ln["行ID"], "t": sec(ln["t"]), "text": ln["言葉"]})
        sc["board"].append(ln["板書"])
        p = (ln.get("指す") or {}).get("問題")
        if p and p not in sc["problems"]:
            sc["problems"].append(p)
    return [scenes[k] for k in sorted(scenes)]

if __name__ == "__main__":
    print(json.dumps(kiru(json.load(open(sys.argv[1], encoding="utf-8"))), ensure_ascii=False, indent=1))


def kiru_cards(d, lesson_id=None, marks=None, board_events=None):
    """場面（kiru の結果）に加え、3段のカード（場面／説明のかたまり／一歩）も返す。kiru() 自体は変えない。"""
    import bunrui
    scenes = kiru(d)
    return scenes, bunrui.build_cards(d, scenes, marks, board_events, lesson_id=lesson_id)
