#!/usr/bin/env python3
"""保護者レポートをメールにする口：POST /report/<授業>/<生徒>/mail
いまの /report の4つの見出し・文をそのままプレーン文字の本文にし、最後に hogosha.html の住所を付ける。
自動では送らない：Mail.app に下書きを作るところまで（visible:true・差出人を明示・front では掴まない）。送信ボタンは人が押す。
送り先は データ/生徒名簿.json の保護者のメール（試しの間は開発者の社用アドレス・外のサービスには出さない）。
body {"下書き": false} で本文だけ返す（Mailを触らない）。"""
import json, os, re, subprocess
from flask import Blueprint, request
bp = Blueprint("mailer", __name__)
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
SENDER = os.environ.get("ARE_MAIL_SENDER", "noreply@example.com")
HOGOSHA = os.environ.get("ARE_HOGOSHA_URL", "http://127.0.0.1:8741/gamen/hogosha.html")
OK = lambda x: bool(re.fullmatch(r"[A-Za-z0-9_\-]{1,40}", x or ""))
_ctx = {}
def init(data_dir, get_report, get_teaching): _ctx["DATA"] = data_dir; _ctx["get_report"] = get_report; _ctx["get_teaching"] = get_teaching

def roster():
    try: return json.load(open(os.path.join(_ctx["DATA"], "..", "生徒名簿.json"), encoding="utf-8")).get("生徒", {})
    except Exception: return {}

def make_mail(lesson_id, student_id, r, teaching=None):
    d = json.load(open(os.path.join(_ctx["DATA"], lesson_id, "lesson.json"), encoding="utf-8"))
    name = (d.get("単元") or lesson_id); date = d.get("日付") or d.get("date") or ""
    subject = f"今日の授業のレポート（{name}・{date}）" if date else f"今日の授業のレポート（{name}）"
    out = []
    for sec in r.get("sections", []):
        out.append("■ " + sec["見出し"])
        out += ["・" + s["text"] for s in sec.get("文", [])]
        out.append("")
    if teaching and teaching.get("文"):                       # 詳細版：見出し「先生の教え方」
        out.append("■ " + teaching["見出し"]); out += ["・" + s["text"] for s in teaching["文"]]; out.append("")
    out.append("くわしい内容（授業の場面つき）はこちら：")
    out.append(f"{HOGOSHA}?lesson={lesson_id}&seito={student_id}")
    return subject, "\n".join(out)

APPLESCRIPT = '''on run argv
  set theSubject to item 1 of argv
  set theBody to item 2 of argv
  set theTo to item 3 of argv
  set theSender to item 4 of argv
  tell application "Mail"
    set m to make new outgoing message with properties {subject:theSubject, content:theBody, visible:true, sender:theSender}
    tell m to make new to recipient at end of to recipients with properties {address:theTo}
    return subject of m
  end tell
end run'''

@bp.route("/report/<lesson_id>/<student_id>/mail", methods=["POST", "OPTIONS"])
def report_mail(lesson_id, student_id):
    if request.method == "OPTIONS": return "", 204
    if not OK(lesson_id) or not OK(student_id): return {"error": "id は英数字と-_だけ"}, 400
    if not os.path.exists(os.path.join(_ctx["DATA"], lesson_id, "lesson.json")): return {"error": "その授業はありません"}, 404
    st = roster().get(student_id)
    if not st or not st.get("保護者のメール"): return {"error": "生徒名簿に保護者のメールがありません"}, 404
    q = request.get_json(force=True, silent=True) or {}
    try: r = _ctx["get_report"](lesson_id, student_id)
    except Exception as e: return {"error": "レポートを作れませんでした: " + str(e)[:200]}, 502
    ver = q.get("版", "簡易")
    if ver not in ("簡易", "詳細"): return {"error": "版は 簡易 か 詳細"}, 400
    teaching = None
    if ver == "詳細":
        try: teaching = _ctx["get_teaching"](lesson_id, bool(q.get("作り直す")))
        except Exception as e: return {"error": "先生の教え方を作れませんでした: " + str(e)[:200]}, 502
    subject, body = make_mail(lesson_id, student_id, r, teaching); to = st["保護者のメール"]; made = False; note = None
    if q.get("下書き", True):
        try:
            p = subprocess.run(["osascript", "-e", APPLESCRIPT, subject, body, to, SENDER], capture_output=True, text=True, timeout=40)
            made = p.returncode == 0 and bool(p.stdout.strip())
            if not made: note = (p.stderr or p.stdout)[:200]
        except Exception as e: note = type(e).__name__
    out = {"版": ver, "件名": subject, "本文": body, "宛先": to, "下書きを作った": made, "送信": "しない（Mail.appの下書きまで・送信ボタンは人が押す）"}
    if note: out["下書きの失敗"] = note
    return out
