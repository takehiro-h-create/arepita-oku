"""授業中のiPad記録(板書・ノート・ページ・問題)を、授業の場面(音声の文字起こしや台本から切った場面)と時刻で結ぶ。
時計＝録音の0秒からの秒（音声の文字起こしの時刻と同じ物差し）。AIは使わない。"""
import json

TYPES = {"page", "problem", "stroke", "erase", "point"}

def validate(d):
    """記録の形の確認。返す: エラーの文の列（空なら合格）"""
    err = []
    if not isinstance(d, dict): return ["記録がJSONの辞書ではありません"]
    if not d.get("lesson_id"): err.append("lesson_id がありません")
    ev = d.get("events")
    if not isinstance(ev, list): return err + ["events が列ではありません"]
    for i, e in enumerate(ev):
        if not isinstance(e, dict) or e.get("type") not in TYPES: err.append(f"events[{i}]: type は page/problem/stroke/erase/point"); continue
        t = e.get("t")
        if not isinstance(t, (int, float)) or isinstance(t, bool) or t < 0: err.append(f"events[{i}]: t は0以上の秒")
        if e["type"] == "point":      # 先生が「指した」場所：pts は最大20点、各点 [x,y] は 0〜1 の割合
            pts = e.get("pts")
            if not isinstance(pts, list) or not (1 <= len(pts) <= 20): err.append(f"events[{i}]: point の pts は1〜20点の列")
            else:
                for j, q in enumerate(pts):
                    if not (isinstance(q, (list, tuple)) and len(q) == 2 and all(isinstance(v, (int, float)) and not isinstance(v, bool) and 0 <= v <= 1 for v in q)):
                        err.append(f"events[{i}]: pts[{j}] は [x,y]（各0〜1の割合）"); break
        if e["type"] in ("stroke", "point") and e.get("t_end") is not None and (not isinstance(e["t_end"], (int, float)) or e["t_end"] < (t or 0)): err.append(f"events[{i}]: t_end は t 以上の秒")
        if e["type"] == "page" and not (e.get("material_id") and isinstance(e.get("page"), int)): err.append(f"events[{i}]: page には material_id と整数の page")
        if e["type"] == "problem" and not e.get("problem_id"): err.append(f"events[{i}]: problem には problem_id")
        if len(err) >= 20: err.append("…（20件で打ち切り）"); break
    return err

def bind(scenes, board):
    """場面ごとに、そのとき出ていたページ・問題・板書/ノートの線を付ける。
    戻り: ({scene_id: {...}}, 範囲外の出来事の数)"""
    ev = sorted(board["events"], key=lambda e: e["t"])
    out = {}; used = 0
    for sc in scenes:
        a, b = sc["t_start"], sc["t_end"]
        page = None; prob = None
        for e in ev:                      # 場面の始まりの時点の状態
            if e["t"] > a: break
            if e["type"] == "page": page = {"material_id": e["material_id"], "page": e["page"]}
            elif e["type"] == "problem": prob = e["problem_id"]
        # 数え方：始まり <= t < 終わり（始まりちょうどの出来事はその場面の物）
        inside = [e for e in ev if a <= e["t"] < b]
        pages = [] if page is None else [page]; probs = [] if prob is None else [prob]
        strokes = [e for e in inside if e["type"] == "stroke"]
        for e in inside:
            if e["type"] == "page":
                p = {"material_id": e["material_id"], "page": e["page"]}
                if p not in pages: pages.append(p)
            elif e["type"] == "problem" and e["problem_id"] not in probs: probs.append(e["problem_id"])
        points = [{"t": e["t"], "t_end": e.get("t_end", e["t"]), "pts": e["pts"]} for e in inside if e["type"] == "point"]
        by = {}
        for s in strokes: by[s.get("by", "?")] = by.get(s.get("by", "?"), 0) + 1
        bd = [s for s in strokes if s.get("layer", "board") == "board"]
        out[sc["scene_id"]] = {"page_at_start": page, "problem_at_start": prob, "pages": pages, "problems": probs,
                               "board": {"strokes": len(bd), "ids": [s.get("id") for s in bd if s.get("id")], "texts": [s["text"] for s in bd if s.get("text")]},
                               "notes_by_student": {k: v for k, v in by.items() if k != "先生"}, "events": len(inside), "points": points}
        used += len(inside)
    return out, len(ev) - used
