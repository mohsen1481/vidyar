"""The notes of the presenter, understood like an editor would: every instruction becomes an action on the timeline.

* show a file (the motion-graphics/demo video slot, or any image/video from the pool) where he talks about it:
  window (with the small face), full-screen, or an insert that plays with its own sound
* make motion graphics for a stretch ("at the start, while I talk about X, make motion graphics") - full-screen,
  no face, scenes written from what he says, word-synced; optionally in the style of a reference video / link
* files without any instruction are still placed where he talks about what they show (never silently dropped);
  a guess is marked "unsure" so the user sees it

With an AI (text) the meaning decides; without one, rules handle the common phrasings. Everything is reported in
plan["directives"].
"""
from __future__ import annotations

import json
import logging
import math
import re
from pathlib import Path

from .. import llm as llm_mod
from ..jobs import UserError
from ..persian import compare_key
from . import plan as P

log = logging.getLogger("vidyar.mt.directives")

MG_W = re.compile(r"(موشن|موشِن|motion|انیمیشن|گرافیک متحرک)", re.I)
SHOW_W = re.compile(r"(نشون|نشان|نمایش|پخش|بذار|بگذار|بیار|بیاور|play|show)", re.I)
START_W = re.compile(r"(اول ویدیو|اول فیلم|ابتدای ویدیو|ابتدای فیلم|اینترو|شروع ویدیو|اولش|اول کار|ابتدا|intro)", re.I)
FULL_W = re.compile(r"(تمام ?صفحه|فول ?اسکرین|full ?screen|کل صفحه)", re.I)
INSERT_W = re.compile(r"(با صدای خودش|صدای ویدیو|با صدا پخش)", re.I)
URL = re.compile(r"https?://\S+")
QUOTE = re.compile(r"[«\"“]([^»\"”]{6,})[»\"”]")
SKIP = {"درباره‌ی", "دربارهٔ", "درباره ی", "درمورد", "حرف‌ میزنم", "دارم", "اول", "ویدیو", "فیلم", "این", "اون", "که", "دارم", "میزنم", "می‌زنم", "حرف", "صحبت", "میکنم", "می‌کنم", "راجع", "درباره",
        "مورد", "نشون", "نشان", "بده", "بدید", "پخش", "کن", "کنید", "بساز", "بسازید", "موشن", "گرافیک", "تمام", "صفحه", "رو", "را",
        "به", "از", "با", "و", "یه", "یک", "است", "هست", "موضوع", "حرف‌هام", "حرفهام", "حرف‌های", "ویدیویی", "سبک", "بزن", "مثلا", "مثلاً", "وقتی", "موقعی", "هم", "باشه", "باشد", "چهره", "من", "نباشه", "فقط"}

SKIPK = {compare_key(x) for x in SKIP}

SYS = """You are the editor of a Persian tutorial video. You read the presenter's notes for this video and the transcript
(times are recording seconds; the recogniser misspells words, judge by meaning) and turn every instruction into exact
actions. Answer ONLY with JSON."""


def clauses(notes: str) -> list[str]:
    parts = re.split(r"[\n.؛;!؟?]+|(?<=\S)\s*،\s*(?=(?:و\s+)?(?:بعد|همچنین|یه|یک|اون|این)\b)", notes or "")
    return [x.strip(" ،,-•\t") for x in parts if len(x.strip()) > 6]


def is_instruction(c: str) -> bool:
    return bool(SHOW_W.search(c) or (MG_W.search(c) and re.search(r"(بساز|درست|بزن)", c)) or URL.search(c))


def content_notes(notes: str) -> str:
    """The notes without the editing instructions (what the video is about: names, topics), for titles and labels."""
    return " . ".join(c for c in clauses(notes) if not is_instruction(c))


def note_phrases(notes: str) -> list[str]:
    nt = [t for t in re.split(r"[\s،,.؛:«»\"]+", notes or "") if t and compare_key(t) not in SKIPK]
    return sorted({" ".join(nt[i:i + n]) for n in (2, 1) for i in range(len(nt) - n + 1) if len(compare_key(" ".join(nt[i:i + n])).replace(" ", "")) >= 4},
                  key=len, reverse=True)


def spell_fix(tokens: list[str], notes: str) -> list[str]:
    """Replace recogniser misspellings with the spelling the presenter used in his notes (e.g. «کوان چهار» -> «کوئن چهار»)."""
    from difflib import SequenceMatcher
    nt = [t for t in re.split(r"[\s،,.؛:«»\"]+", notes or "") if t and compare_key(t) not in SKIPK]
    cands = sorted({" ".join(nt[i:i + n]) for n in (2, 1) for i in range(len(nt) - n + 1)}, key=len, reverse=True)
    out = list(tokens)
    for c in cands:
        n = len(c.split())
        ck = compare_key(c).replace(" ", "")
        if len(ck) < 4:
            continue
        def rat(i, m):
            seg = compare_key(" ".join(out[i:i + m])).replace(" ", "")
            if not seg or ck in seg or abs(len(seg) - len(ck)) > max(2, len(ck) // 4):   # already spelled right
                return 0.0
            return SequenceMatcher(None, seg, ck).ratio()
        i = 0
        while i <= len(out) - n:
            r1 = rat(i, n)
            r2 = rat(i, n + 1) if i + n + 1 <= len(out) else 0.0   # the recogniser may split one word in two
            if r1 >= 0.75 and r1 >= r2 - 0.1:
                out[i:i + n] = c.split()
            elif r2 >= 0.75:
                out[i:i + n + 1] = c.split()
            i += 1
    return out


def _files(p: dict) -> list[dict]:
    mt = P.ensure(p)
    pl = mt["plan"]
    out = []
    if pl.get("mg_file"):
        out.append({"id": "mgfile", "path": pl["mg_file"], "kind": "video", "dur": float(pl.get("mg_dur") or 0), "note": "",
                    "slot": "motion-graphics/demo video"})
    for it in mt.get("pool") or []:
        out.append(dict(it, slot="image/video to show"))
    return out


def _topic_time(words: list[dict], text: str, lo: float, hi: float) -> tuple[float | None, float]:
    """Where he talks about `text` (fuzzy, longest phrases first)."""
    from ..director import find_phrase_words
    toks = [t for t in re.split(r"[\s،,.؛:«»\"]+", text or "") if t and compare_key(t) not in SKIP and len(compare_key(t)) >= 2]
    ws = [w for w in words if lo <= w["s"] <= hi]
    best, bt = 0.0, None
    for n in (4, 3, 2, 1):
        for i in range(0, max(0, len(toks) - n + 1)):
            c = " ".join(toks[i:i + n])
            if len(compare_key(c).replace(" ", "")) < 4:
                continue
            wi, sc = find_phrase_words(ws, c)
            eff = sc + 0.05 * (n - 1)
            if wi >= 0 and sc >= 0.58 and eff > best:
                best, bt = eff, ws[wi]["s"]
    return bt, best


def _sent_at(sents: list[dict], t: float) -> dict | None:
    return next((s for s in sents if s["s"] - 0.3 <= t <= s["e"] + 0.3), None)


def _range_from_quotes(sents: list[dict], text: str) -> tuple[float, float] | None:
    from ..director import find_phrase
    qs = QUOTE.findall(text)
    if not qs:
        return None
    i, sc = find_phrase(sents, qs[0])
    if i < 0 or sc < 0.55:
        return None
    a = sents[i]["s"]
    if len(qs) > 1:
        j, sc2 = find_phrase(sents, qs[1])
        if j >= i and sc2 >= 0.55:
            return a, sents[j]["e"]
    if re.search(r"جمله(?:\u200c?ی)? بعد", text):
        return a, sents[min(len(sents) - 1, i + 1)]["e"]
    return a, sents[i]["e"]


# ------------------------------------------------------------------ rules

def rule_directives(p: dict, sents: list[dict]) -> list[dict]:
    mt = P.ensure(p)
    pl = mt["plan"]
    words = [w for s in sents for w in s["words"]]
    files = _files(p)
    used: set = set()
    out = []
    intro = (pl["start"], max(pl["intro_end"], pl["start"] + 6))
    for c in clauses(p.get("notes") or ""):
        is_mg, is_show = bool(MG_W.search(c)) and re.search(r"(بساز|درست|بزن|make|create)", c), bool(SHOW_W.search(c))
        if not (is_mg or is_show):
            continue
        rng = _range_from_quotes(sents, c)
        unsure = False
        if rng is None and START_W.search(c):
            t, _ = _topic_time(words, c, *intro)
            rng = (t if t is not None else intro[0], intro[1])
        if rng is None:
            t, sc = _topic_time(words, c, pl["start"], pl["end"])
            if t is not None:
                s = _sent_at(sents, t)
                rng = (t, max(t + 5, s["e"] if s else t + 6))
        if rng is None:
            rng, unsure = intro, True
        style = URL.search(c).group(0) if URL.search(c) else ""
        if is_mg and not (is_show and re.search(r"(ویدیو(یی)? که (دادم|فرستادم|گذاشتم))", c)):
            out.append({"text": c, "action": "motion_graphics", "s": rng[0], "e": rng[1], "style_ref": style, "unsure": unsure})
            continue
        f = next((x for x in files if x["id"] not in used and Path(x["path"]).stem.lower() in c.lower()), None) \
            or next((x for x in files if x["id"] not in used and x["kind"] == "video" and not x.get("note")), None) \
            or next((x for x in files if x["id"] not in used), None)
        if not f:
            out.append({"text": c, "action": "none", "why": "فایلی برای نمایش پیدا نشد", "unsure": True})
            continue
        used.add(f["id"])
        mode = "insert" if INSERT_W.search(c) else "full" if FULL_W.search(c) else "window"
        out.append({"text": c, "action": "show_file", "file": f["id"], "s": rng[0], "e": rng[1], "mode": mode, "unsure": unsure})
    # files nobody gave an instruction for: where he talks about what they show, or (last resort) in the intro
    for f in files:
        if f["id"] in used:
            continue
        t, sc = _topic_time(words, f.get("note") or Path(f["path"]).stem, pl["start"], pl["end"]) if (f.get("note") or f["id"] != "mgfile") else (None, 0)
        if t is None and f["id"] == "mgfile":   # the demo video slot: where he invites to watch, else the intro
            from .enhance import WATCH_W
            hit = next((s for s in sents if WATCH_W.search(s["text"])), None)
            if hit:
                out.append({"text": "", "action": "show_file", "file": f["id"], "s": hit["e"] + 0.1, "e": hit["e"] + 0.1 + f["dur"], "mode": "insert",
                            "unsure": False, "auto": True})
                continue
        if t is None:
            out.append({"text": "", "action": "show_file", "file": f["id"], "s": intro[0] + 7.0 if intro[1] - intro[0] > 12 else intro[0],
                        "e": intro[1], "mode": "window", "unsure": True, "auto": True})
        else:
            s = _sent_at(sents, t)
            out.append({"text": "", "action": "show_file", "file": f["id"], "s": t - 0.1, "e": max(t + 4, s["e"] + 0.8 if s else t + 5),
                        "mode": "window", "unsure": sc < 0.7, "auto": True})
    return out


# ------------------------------------------------------------------ AI

def ai_directives(p: dict, sents: list[dict], client) -> list[dict]:
    mt = P.ensure(p)
    pl = mt["plan"]
    files = [{"id": f["id"], "name": Path(f["path"]).name, "kind": f["kind"], "duration": round(f["dur"], 1), "description": f.get("note", ""),
              "slot": f["slot"]} for f in _files(p)]
    lines = "\n".join(f"[{s['s']:.1f}-{s['e']:.1f}] {s['text']}" for s in sents)
    if len(lines) > 60000:
        lines = "\n".join(f"[{s['s']:.1f}-{s['e']:.1f}] {' '.join(s['text'].split()[:14])}" for s in sents)
    user = (f"Presenter's notes for this video:\n{p.get('notes') or '(none)'}\n\nFiles he gave:\n{json.dumps(files, ensure_ascii=False)}\n\n"
            f"The intro is {pl['start']:.1f}-{pl['intro_end']:.1f}s, the video ends at {pl['end']:.1f}s.\n"
            "Turn EVERY instruction in the notes into an action, and give EVERY file a place even without an instruction (where he "
            "talks about what it shows; a file in the motion-graphics/demo slot that he did not mention goes where he talks about its "
            "subject or invites to watch). Find the exact stretch of the transcript by meaning (e.g. 'at the start, while I talk "
            "about this AI' = the intro sentences about that AI).\n"
            "Actions: show_file {file, s, e, mode: window (inside the screen window with the small face) | full (full-screen, muted) | "
            "insert (full-screen with its own sound, the recording pauses)}; motion_graphics {s, e, style_ref (a URL/file named in the "
            "notes as the style to imitate, else '')} = full-screen motion graphics built from his words for that stretch, his face not "
            "shown; none (instruction that is not about video, or impossible; say why).\n"
            "JSON: {\"directives\":[{\"text\":\"the instruction quoted from the notes, or '' for an automatic placement\",\"action\":\"\","
            "\"file\":\"id\",\"s\":sec,\"e\":sec,\"mode\":\"\",\"style_ref\":\"\",\"sure\":true,\"why\":\"short, Persian\"}]}\n\nTranscript:\n" + lines)
    res = client.chat_json(SYS, user, max_tokens=4000)
    out = []
    ids = {f["id"] for f in files}
    for d in (res.get("directives") or []) if isinstance(res, dict) else []:
        if not isinstance(d, dict):
            continue
        a = str(d.get("action", ""))
        try:
            s, e = float(d.get("s", 0)), float(d.get("e", 0))
        except Exception:
            s = e = 0.0
        item = {"text": str(d.get("text", ""))[:200], "action": a, "s": s, "e": e, "unsure": not d.get("sure", True), "why": str(d.get("why", ""))[:160]}
        if a == "show_file":
            if str(d.get("file")) not in ids:
                continue
            item.update(file=str(d["file"]), mode=d.get("mode") if d.get("mode") in ("window", "full", "insert") else "window")
        elif a == "motion_graphics":
            item["style_ref"] = str(d.get("style_ref") or "")
        elif a != "none":
            continue
        out.append(item)
    placed = {d.get("file") for d in out if d["action"] == "show_file"}
    if any(f["id"] not in placed for f in files):   # the AI forgot a file: the rules place it
        out += [d for d in rule_directives(p, sents) if d.get("action") == "show_file" and d.get("file") not in placed and d.get("auto")]
    return out


# ------------------------------------------------------------------ motion-graphics script

PACE = {"fast": (2.5, 4.0), "medium": (3.5, 6.0), "slow": (5.0, 8.0)}


def mg_script(client, sents: list[dict], a: float, b: float, pace: str = "medium", notes: str = "") -> list[dict]:
    from .. import motion
    part = [s for s in sents if s["e"] > a and s["s"] < b]
    lo, hi = PACE.get(pace, PACE["medium"])
    raw = []
    if client is not None and part:
        lines = "\n".join(f"[{s['s']:.1f}-{s['e']:.1f}] {s['text']}" for s in part)
        schema = ("title{title,subtitle?,icon?,highlight?:[word]} words{phrases:[1-3 key phrases from the speech],highlight?:[word]} "
                  "keyword{text,sub?} bullets{title?,items:[{text,icon}] 2-4} checklist{title?,items 2-5} cards{items:[{title,icon,text?}] 2-4} "
                  "compare{right:{title,items},left:{title,items}} stat{value,label} bars{title?,items:[{label,value:number}]} "
                  "flow{steps 2-4} timeline{items 2-5} icon{icon,label} quote{text} tool{name,tagline?,icon?}")
        user = (f"Write full-screen motion graphics for {a:.1f}-{b:.1f}s (recording seconds) that illustrate EXACTLY what he says, word "
                f"for word in time. Scenes {lo}-{hi}s each, change at sentence boundaries, cover the whole stretch, never the same type twice "
                "in a row, richest fitting type (numbers -> stat/bars, steps -> flow/checklist, features -> cards/bullets, A vs B -> compare, "
                "a product -> tool), short Persian text copied from the speech (product names in Latin as officially written), never invent "
                f"facts.\nTypes: {schema}\nIcons: {', '.join(motion.ICONS[:80])}\n"
                "JSON: {\"scenes\":[{\"type\":\"\",\"s\":sec,\"e\":sec,\"data\":{}}]}\n\nSpeech:\n" + lines)
        try:
            res = client.chat_json(SYS, user, max_tokens=4000)
            raw = res.get("scenes", []) if isinstance(res, dict) else []
        except UserError as e:
            log.warning("motion script failed: %s", e)
    scenes = []
    for sc in raw:
        try:
            s, e = float(sc.get("s")), float(sc.get("e"))
        except Exception:
            continue
        v = motion.validate(sc)
        if v and e - s >= 0.8:
            v["s"], v["e"] = max(a, s), min(b, e)
            scenes.append(v)
    if not scenes:
        scenes = fallback_scenes(part, a, b, lo, hi, notes)
    scenes.sort(key=lambda x: x["s"])
    scenes[0]["s"] = a          # no gaps: every scene lasts until the next one
    for x, y in zip(scenes, scenes[1:]):
        x["e"] = y["s"]
    scenes[-1]["e"] = b
    return [x for x in scenes if x["e"] - x["s"] >= 0.5]


def fallback_scenes(part: list[dict], a: float, b: float, lo: float, hi: float, notes: str = "") -> list[dict]:
    words = [w for s in part for w in s["words"] if a <= w["s"] < b]
    if not words:
        return [{"type": "title", "data": {"title": "…"}, "s": a, "e": b}]
    chunks, cur = [], []
    for w in words:   # chunks of lo..hi seconds, cut at pauses
        cur.append(w)
        if cur[-1]["e"] - cur[0]["s"] >= lo and (w["w"].endswith((".", "،", "؟")) or cur[-1]["e"] - cur[0]["s"] >= hi):
            chunks.append(cur)
            cur = []
    if cur:
        chunks.append(cur) if not chunks or cur[-1]["e"] - cur[0]["s"] > 1.5 else chunks[-1].extend(cur)
    out = []
    for k, ch in enumerate(chunks):
        txt = spell_fix([w["w"].strip("،,.") for w in ch], notes)
        latin = [t for t in txt if re.fullmatch(r"[A-Za-z][A-Za-z0-9.\-+]{2,}", t)]
        num = next((t for t in txt if re.fullmatch(r"[0-9۰-۹][0-9۰-۹.,٫]*[%٪x]?", t)), None)
        if k == 0:
            names = [c for c in note_phrases(notes) if c in " ".join(txt)]
            if names:   # the topic, spelled as in the notes, is the title; the spoken start is the subtitle
                sc = {"type": "title", "data": {"title": names[0], "subtitle": " ".join(t for t in txt[:6] if t not in names[0].split()), "icon": "auto_awesome"}}
            else:
                sc = {"type": "title", "data": {"title": " ".join(txt[:5]), "icon": "auto_awesome"}}
        elif num:
            sc = {"type": "stat", "data": {"value": num, "label": " ".join(t for t in txt[:7] if t != num)}}
        elif latin:
            sc = {"type": "keyword", "data": {"text": " ".join(latin[:3]), "sub": " ".join(txt[:7])}}
        else:
            n = 3 if len(txt) >= 9 else 2 if len(txt) >= 5 else 1
            step = math.ceil(len(txt[:12]) / n)
            sc = {"type": "words", "data": {"phrases": [" ".join(txt[q:q + step]) for q in range(0, len(txt[:12]), step)][:3]}}
        sc["s"], sc["e"] = ch[0]["s"] - 0.1, ch[-1]["e"] + 0.2
        out.append(sc)
    return out


# ------------------------------------------------------------------ apply

def apply(p: dict, sents: list[dict], job=None, use_ai: bool = True) -> list[dict]:
    mt = P.ensure(p)
    pl = mt["plan"]
    conf = llm_mod.configured()
    client = llm_mod.LLM() if (use_ai and conf.get("ok")) else None
    ds = None
    if client is not None and ((p.get("notes") or "").strip() or _files(p)):
        try:
            ds = ai_directives(p, sents, client)
        except Exception as e:  # noqa: BLE001
            log.warning("AI could not read the notes: %s", e)
    if ds is None:
        ds = rule_directives(p, sents)
    files = {f["id"]: f for f in _files(p)}
    keep_media = [m for m in pl.get("media") or [] if m.get("by") == "user"]
    keep_ins = [x for x in pl.get("inserts") or [] if x.get("by") == "user"]
    keep_mg = [x for x in pl.get("mg_segs") or [] if x.get("by") == "user"]
    media, ins, mgs, report = [], [], [], []
    _seen.clear()
    lo, hi = pl["start"], pl["end"]
    for d in ds:
        s, e = max(lo, float(d.get("s", lo))), min(hi, float(d.get("e", hi)))
        rep = {"text": d.get("text", ""), "action": d["action"], "unsure": bool(d.get("unsure")), "why": d.get("why", ""), "s": round(s, 2), "e": round(e, 2)}
        if d["action"] == "show_file":
            f = files.get(d.get("file"))
            if not f:
                continue
            rep["file"] = Path(f["path"]).name
            if any(m["id"] == f["id"] for m in keep_media):
                rep.update(done=True, what="جای این فایل را خودتان تعیین کرده‌اید")
            elif d.get("mode") == "insert" and f["kind"] == "video":
                if f["id"] == "mgfile":
                    ins.append({"id": P.uid(), "at": round(s, 3)})
                    rep.update(done=True, what="تمام‌صفحه با صدای خودش")
                else:
                    media.append(_media(f, s, e, "full"))
                    rep.update(done=True, what="تمام‌صفحه", s=media[-1]["s"], e=media[-1]["e"])
            else:
                mode = d.get("mode") if d.get("mode") in ("window", "full") else "window"
                media.append(_media(f, s, e, mode))
                rep["s"], rep["e"] = media[-1]["s"], media[-1]["e"]
                rep.update(done=True, what="تمام‌صفحه" if mode == "full" else "داخل پنجره با قاب صورت")
        elif d["action"] == "motion_graphics":
            if e - s < 2:
                rep.update(done=False, what="بازه‌ی خیلی کوتاه")
            else:
                style, serr = None, ""
                if d.get("style_ref") or mt.get("style_ref"):
                    try:
                        from .style import analyze
                        style = analyze(p, d.get("style_ref") or mt.get("style_ref"), client, job)
                    except Exception as ex:  # noqa: BLE001
                        serr = str(ex)[:160]
                scenes = mg_script(client, sents, s, e, (style or {}).get("pace", "medium"), p.get("notes") or "")
                mgs.append({"id": P.uid(), "s": round(s, 3), "e": round(e, 3), "scenes": scenes, "style": style or {}, "why": d.get("text", "")})
                rep.update(done=True, what=f"موشن‌گرافیک تمام‌صفحه، {len(scenes)} صحنه" + ("، با سبک نمونه" if style else "")
                           + (f" (سبک نمونه خوانده نشد: {serr})" if serr else ""))
        else:
            rep.update(done=False, what=d.get("why") or "دستور مربوط به ویدیو نبود")
        report.append(rep)
    pl["media"] = sorted(keep_media + media, key=lambda m: m["s"])
    pl["inserts"] = sorted(keep_ins + ins, key=lambda x: x["at"])
    pl["mg_segs"] = sorted(keep_mg + mgs, key=lambda x: x["s"])
    pl["directives"] = report
    return report


_seen: set = set()


def _media(f: dict, s: float, e: float, mode: str) -> dict:
    dur = float(f.get("dur") or 0)
    if f["kind"] == "video" and dur > 0:
        e = min(e, s + dur) if e - s > 1 else s + dur
    e = max(e, s + (min(dur, 4.0) if dur else 4.0))
    mid = f["id"] if f["id"] not in _seen else P.uid()
    _seen.add(mid)
    return {"id": mid, "s": round(s, 3), "e": round(e, 3), "path": f["path"], "kind": f["kind"], "note": f.get("note", ""),
            "label": f.get("label") or "", "mode": mode, "src": 0.0}
