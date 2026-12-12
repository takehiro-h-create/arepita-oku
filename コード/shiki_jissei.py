#!/usr/bin/env python3
"""AmiVoiceが実際に返す形（X・事情・のにじょう・イコール先頭…）を式に直す（規則だけ・AIなし）。
直せたときだけ式を返す。数字と記号以外の言葉が残る（映画・事象・2条・は＝…）ときは None＝元のまま返す（確かめずに式にしない）。"""
import re, unicodedata
SQ = r"(?:の)?(?:手?事情|にじょう|二乗|2乗)"

def naoshi(text):
    """戻り: {"hyoji":式, "範囲":"読めない"|None} か None（直せない・式でない）"""
    t = unicodedata.normalize("NFKC", text).strip()
    if not re.search(r"(?<![A-Za-z])[Xx](?![A-Za-z])", t): return None
    rng = None
    m = re.search(r"[、,]?\s*[Xx]\s*は.+$", t)
    if m: rng = "読めない"; t = t[:m.start()]
    t = re.sub(r"\s*" + SQ, "²", t)
    t = re.sub(r"^\s*(?:イコール|＝|=)\s*", "", t)
    t = re.sub(r"(?<![A-Za-z])X(?![A-Za-z])", "x", t)
    t = re.sub(r"\s+", "", t).replace("-", "−")
    if re.search(r"[぀-ヿ一-鿿]", t): return None                 # 数字・記号以外が残る＝式にしない
    if not re.fullmatch(r"[0-9xy²+−*/().=＝ ]+", t) or "x" not in t: return None
    if "=" not in t and "＝" not in t: t = "y＝" + t
    else: t = t.replace("=", "＝")
    return {"hyoji": t, "範囲": rng}
