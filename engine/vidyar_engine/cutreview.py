"""AI cut decisions: the model reads the whole transcript (phrase by phrase, with word indices) and decides
what to remove - failed takes, false starts, wrong words that were corrected, repeated sentences, fillers -
the way a human editor reads a script. Rule-based detections are shown as suggestions only.

Safety: removals are word-index ranges, validated against the transcript; the model may not remove more
than a bounded share of a chunk, and an abandoned take may only be removed when a newer version follows.
"""
from __future__ import annotations

import logging
import uuid
from difflib import SequenceMatcher

from . import llm as llm_mod
from .jobs import UserError
from .persian import compare_key

log = logging.getLogger("vidyar.cutreview")

SYS = """You are a meticulous dialogue editor for Persian YouTube tutorials. The speaker records in one take and
repeats sentences when he makes a mistake. Your job: decide which words must be REMOVED so the final video sounds
like one clean, natural delivery. Remove: failed/abandoned takes (keep only the LAST complete version), false
starts, words said wrong and immediately corrected, stutters, hesitation fillers (اِ، اوم، امم، هوم...), and
asides to himself (e.g. "wait", "let me do that again", "کات", "دوباره بگم"). NEVER remove content that is
said only once, never rephrase, never reorder, keep explanations complete. If unsure, keep.
Answer ONLY with JSON."""


def phrases(words: list[dict], gap: float = 0.35) -> list[tuple[int, int]]:
    out, a = [], 0
    for i in range(1, len(words) + 1):
        if i == len(words) or words[i]["s"] - words[i - 1]["e"] > gap or words[i - 1]["w"].endswith((".", "؟", "?", "!")) or i - a >= 18:
            out.append((a, i - 1))
            a = i
    return out


def removed_mask(words: list[dict], removals: list[dict]) -> list[bool]:
    en = [r for r in removals if r.get("enabled", True)]
    return [any(r["s"] <= (w["s"] + w["e"]) / 2 <= r["e"] for r in en) for w in words]


def has_later_version(words: list[dict], a: int, b: int) -> bool:
    """True when the removed words are repeated (similarly) shortly afterwards = there is a better take."""
    seg = " ".join(compare_key(w["w"]) for w in words[a:b + 1])
    if not seg:
        return True
    after = " ".join(compare_key(w["w"]) for w in words[b + 1:min(len(words), b + 1 + (b - a + 1) * 3 + 10)])
    if not after:
        return False
    head = seg.split()[: max(2, min(5, len(seg.split())))]
    if " ".join(head) in after:
        return True
    return SequenceMatcher(None, seg, after[: len(seg) + 30]).ratio() > 0.55


def review(p: dict, job, chunk_words: int | None = None) -> dict:
    conf = llm_mod.configured()
    if not conf.get("ok"):
        raise UserError("هوش مصنوعی تنظیم نشده است.")
    client = llm_mod.LLM()
    words = (p.get("transcript") or {}).get("words", [])
    if not words:
        return {"removed_words": 0, "ranges": 0}
    removals = p["cuts"]["removals"]
    rem = removed_mask(words, removals)
    phr = phrases(words)
    size = chunk_words or (600 if client.small else 1800)
    chunks, cur, n = [], [], 0
    for ph in phr:
        cur.append(ph)
        n += ph[1] - ph[0] + 1
        if n >= size:
            chunks.append(cur)
            cur = cur[-3:]  # overlap so retakes that cross a chunk boundary are seen
            n = sum(b - a + 1 for a, b in cur)
    if cur and (not chunks or cur[-1] != chunks[-1][-1]):
        chunks.append(cur)
    decided: dict[int, str] = {}
    for ci, ch in enumerate(chunks):
        job.update(ci / max(1, len(chunks)), f"هوش مصنوعی متن را برای کات می‌خواند ({ci + 1}/{len(chunks)})")
        lines = []
        for a, b in ch:
            gap = words[a]["s"] - words[a - 1]["e"] if a else 0
            mark = "*" if all(rem[a:b + 1]) else ("~" if any(rem[a:b + 1]) else " ")
            lines.append(f"{mark} w{a}-w{b} (+{gap:.1f}s) " + " ".join(w["w"] for w in words[a:b + 1]))
        user = ("Transcript phrases. Format: mark, word-index range, pause before the phrase, text. Mark '*' = the "
                "automatic detector wants to remove it, '~' = partly. The k-th word of phrase wA-wB has index A+k.\n"
                "Return the FINAL list of word ranges to remove (confirm, extend, shorten or reject the automatic "
                "suggestions). JSON: {\"remove\":[{\"from\":wordIndex,\"to\":wordIndex,\"reason\":\"retake|false_start|"
                "correction|stutter|filler|aside\"}],\"keep_suggested\":[wordIndex,...]}\n\n" + "\n".join(lines))
        try:
            res = client.chat_json(SYS, user, max_tokens=3000)
        except UserError as e:
            log.warning("cut review chunk failed: %s", e)
            continue
        lo, hi = ch[0][0], ch[-1][1]
        budget = max(4, int((hi - lo + 1) * 0.35))
        used = 0
        for r in (res.get("remove") or []) if isinstance(res, dict) else []:
            try:
                a, b = int(r["from"]), int(r["to"])
            except Exception:
                continue
            if b < a:
                a, b = b, a
            if a < lo or b > hi or b - a > 120:
                continue
            reason = str(r.get("reason", "retake"))[:20]
            if reason in ("retake", "false_start", "correction") and b - a >= 4 and not has_later_version(words, a, b):
                continue  # never drop the only version of something
            if used + (b - a + 1) > budget:
                continue
            used += b - a + 1
            for i in range(a, b + 1):
                decided[i] = reason
        for k in (res.get("keep_suggested") or []) if isinstance(res, dict) else []:
            try:
                k = int(k)
            except Exception:
                continue
            if lo <= k <= hi and k not in decided:
                decided[k] = "keep"
    keep_old = [r for r in removals if r.get("reason") not in ("retake", "stutter", "filler")]
    ai_ranges = []
    i = 0
    while i < len(words):
        if decided.get(i, "keep") != "keep":
            j = i
            while j + 1 < len(words) and decided.get(j + 1, "keep") != "keep" and words[j + 1]["s"] - words[j]["e"] < 1.5:
                j += 1
            prev_e = words[i - 1]["e"] if i else max(0.0, words[i]["s"] - 0.3)
            next_s = words[j + 1]["s"] if j + 1 < len(words) else words[j]["e"] + 0.3
            s = max(prev_e + 0.03, words[i]["s"] - 0.04)
            e = min(next_s - 0.03, words[j]["e"] + 0.04)
            reason = decided[i] if decided[i] in ("filler", "stutter") else "retake"
            ai_ranges.append({"id": uuid.uuid4().hex[:8], "s": round(s, 3), "e": round(e, 3), "reason": reason, "enabled": True,
                              "ai": True, "text": " ".join(w["w"] for w in words[i:j + 1])[:120]})
            i = j + 1
        else:
            i += 1
    from .cutter import merge_ranges
    merged = merge_ranges(keep_old + ai_ranges)
    for r in merged:
        r.setdefault("id", uuid.uuid4().hex[:8])
        r.setdefault("enabled", True)
    p["cuts"]["removals"] = merged
    p["cuts"]["ai_review"] = {"engine": f"{conf['provider']}:{conf['model']}",
                              "removed_words": sum(1 for v in decided.values() if v != "keep"),
                              "ranges": len(ai_ranges), "cost": client.cost()}
    return p["cuts"]["ai_review"]
