"""AI director: turns the transcript + the edit recipe + per-video notes into a concrete edit plan.

The model never touches media. It answers a few small, strictly-shaped JSON questions; the engine validates
every answer, snaps it to word timings and renders. Every step has a rule-based fallback, so the edit always
completes (simpler) even without an AI or when a small local model answers badly.

Steps
 1. plan      intro / outro boundaries, sections, motion-graphics ranges, example moments for teasers
 2. notes     per-video instructions anchored to exact sentences (fuzzy text match, verified)
 3. sections  purposeful zooms and keyword highlights per section (limited per minute)
 4. targets   exact zoom target: vision model box on the frame, else on-screen activity centre
 5. motion    scene script for every motion-graphics range (code-rendered later)
"""
from __future__ import annotations

import json
import math
import logging
import re
import uuid
from difflib import SequenceMatcher

import numpy as np

from . import config, cutter, graphics, llm as llm_mod, motion, project, recipe as recipe_mod, render
from .jobs import UserError
from .persian import compare_key, normalize

log = logging.getLogger("vidyar.director")

CLOSING = re.compile(r"(لای[کدگ]|سابس|ساب‌?سکرا|زنگول|زنبول|خدا ?حافظ|خدا ?نه? ?گه?دار|خدا ?نگه|ممنون که|مرسی که|تا ویدیوی? بعد|"
                     r"ویدیوی بعدی|subscribe|like the video|bye|see you|thanks for watching)", re.I)
LIKE_W = re.compile(r"(لای[کدگ]|like)", re.I)
SUB_W = re.compile(r"(سابس|ساب|عضو|subscribe)", re.I)
BELL_W = re.compile(r"(زنگ|زنبول|نوتیف|اعلان|bell|notification)", re.I)

SYSTEM = """You are the senior editor (director) of a Persian YouTube channel about AI tools. You plan edits for a
desktop app that executes your decisions exactly. You only see the transcript (numbered sentences with times in
seconds of the FINAL, already-cut video) and sometimes frames. Follow the user's editing guide and the notes for
this specific video. Be purposeful: every zoom, highlight or graphic must help understanding or attention; never
overload. Keep the speaker's content and order untouched. Answer ONLY with valid JSON in the requested shape.
On-screen text must be short and in the transcript's language (technical names may stay Latin)."""


def _uid() -> str:
    return uuid.uuid4().hex[:8]


# ------------------------------------------------------------------ helpers

def _digest(sents: list[dict], budget: int) -> str:
    def line(s, n=None):
        words = s["text"].split()
        txt = " ".join(words[:n]) + (" …" if n and len(words) > n else "")
        return f"{s['i']}: [{s['os']:.0f}s] {txt}"
    full = "\n".join(line(s) for s in sents)
    if len(full) <= budget:
        return full
    for n in (24, 16, 10, 7, 5):
        txt = "\n".join(line(s, n) for s in sents)
        if len(txt) <= budget:
            return txt
    step = max(1, int(len(full) / budget) + 1)
    return "\n".join(line(s, 5) for s in sents[::step])


def _guide(r: dict, small: bool) -> str:
    text = r.get("text", "")
    limit = 2500 if small else 9000
    return text if len(text) <= limit else text[:limit] + "\n…"


NOTE_SKIP = {"مثال", "مثالهای", "مثال‌های", "اینترو", "نشان", "بده", "بدهید", "جمله", "موشن", "گرافیک", "تمام", "صفحه", "تمام‌صفحه",
             "بساز", "بسازید", "ویدیو", "آخر", "بعدی", "بعد", "را", "رو", "از", "تا", "در", "و", "که", "این", "اون", "هم", "با", "برای",
             "یکی", "نظر", "زوم", "کات", "اوترو", "نمونه", "بخش", "قسمت", "اول", "شروع", "کن", "کنید", "بزن", "بذار", "بگذار",
             "اینجا", "اونجا", "وقتی", "چون", "باید", "خیلی", "یه", "یک", "دو", "سه"}


def callout_candidates(notes: str, extra: list[str]) -> list[str]:
    """Correctly spelled key phrases: from the notes (1-2 word phrases), the vocabulary and the brand name."""
    toks = [t for t in re.split(r"[\s،,.؛:«»\"]+", notes or "") if t]
    cands = []
    for i, t in enumerate(toks):
        if compare_key(t) in NOTE_SKIP or len(compare_key(t)) < 3:
            continue
        cands.append(t)
        if i + 1 < len(toks) and compare_key(toks[i + 1]) not in NOTE_SKIP and len(compare_key(toks[i + 1])) >= 2:
            cands.append(f"{t} {toks[i + 1]}")
    cands += [x.strip() for x in extra if x and x.strip()]
    seen, out = set(), []
    for c in sorted(cands, key=len, reverse=True):
        k = compare_key(c)
        if k not in seen:
            seen.add(k)
            out.append(c)
    return out


def place_callouts(p: dict, pl: dict, sents: list[dict], notes: str, intro_end: int, in_motion) -> None:
    """Callouts during the intro while the presenter is full screen (rules + AI suggestions)."""
    from . import motion
    face_rng = [f for f in p["layout"].get("face_ranges", []) if f.get("director")]
    intro_t1 = sents[min(intro_end, len(sents) - 1)]["e"] if sents else 0
    words = [w for s in sents[: intro_end + 1] if not in_motion(s["i"]) for w in s.get("words", [])]
    if not words:
        return
    items = []
    for cl in pl.get("callouts", []):  # AI suggestions: locate the words in its sentence
        s = sents[cl["i"]] if cl["i"] < len(sents) else None
        if not s or s["s"] > intro_t1 + 0.5:
            continue
        wi, sc = find_phrase_words(s.get("words", []), cl["text"])
        t = s["words"][wi]["s"] if wi >= 0 and sc >= 0.5 else s["s"] + 0.3
        items.append((t, cl["text"]))
    if not items:
        extra = [config.get("brand.name") or ""] + [v for v in re.split(r"[,،]", config.get("transcription.vocabulary") or "")]
        for c in callout_candidates(notes, extra):
            key = compare_key(c).replace(" ", "")
            if len(key) < 4:
                continue
            wi, sc = find_phrase_words(words, c)
            if wi >= 0 and sc >= (0.58 if " " in c else 0.75):
                t = words[wi]["s"]
                if all(abs(t - x) > 1.2 for x, _ in items):
                    items.append((t, c))
        for w in words:  # Latin names / numbers are always worth showing (correct spelling as spoken)
            if re.fullmatch(r"[A-Za-z][A-Za-z0-9.\-+]{2,}|[0-9۰-۹][0-9۰-۹.,٫]*[%٪]?", w["w"].strip("،,.")) and all(abs(w["s"] - x) > 1.2 for x, _ in items):
                items.append((w["s"], w["w"].strip("،,.")))
        if len(items) < 2:  # still nothing: the strongest content word of each intro sentence (confident words only)
            for s in sents[: intro_end + 1]:
                if in_motion(s["i"]):
                    continue
                cand = [w for w in s.get("words", []) if len(compare_key(w["w"])) >= 5 and compare_key(w["w"]) not in NOTE_SKIP
                        and w.get("p", 1.0) >= 0.75 and "‌" not in w["w"][:1]]
                if cand:
                    w = max(cand, key=lambda w_: (w_.get("p", 1.0) > 0.9, len(compare_key(w_["w"]))))
                    if all(abs(w["s"] - x) > 1.2 for x, _ in items):
                        items.append((w["s"], w["w"].strip("،,.!؟")))
    items.sort()
    chosen = []
    for t, txt in items:
        if chosen and t - chosen[-1][0] < 1.1:
            continue
        chosen.append((t, txt))
    chosen = chosen[:5]
    pos = motion.callout_positions(len(chosen))
    low = [(0.3, 0.86), (0.56, 0.86)]   # over the screen: lower-left, clear of the clip label (top) and the camera (right)
    for k, (t, txt) in enumerate(chosen):
        on_face = any(f["s"] - 0.1 <= t <= f["e"] for f in face_rng) or any(f.get("open") and t <= f["e"] for f in face_rng)
        x, y = pos[k] if on_face else low[k % 2]
        p["overlays"].append({"id": _uid(), "type": "callout", "s": round(t - 0.05, 3), "e": round(t + 2.4, 3), "text": txt,
                              "style": motion.CALLOUT_STYLES[k % len(motion.CALLOUT_STYLES)], "x": x, "y": y,
                              "enabled": True, "director": True})


def note_label(notes: str, text: str) -> str:
    """A short, correctly spelled label for an example: the phrase from the user's notes that the spoken text
    mentions (Whisper may misspell it), else a generic label."""
    if not notes:
        return "نمونه"
    toks = [t for t in re.split(r"[\s،,.؛:«»\"]+", notes) if t]
    tkeys = compare_key(text).replace(" ", "")

    def score(phrase: str) -> float:
        k = compare_key(phrase).replace(" ", "")
        if len(k) < 3 or len(tkeys) < 3:
            return 0.0
        return max(SequenceMatcher(None, k, tkeys[i:i + len(k)]).ratio() for i in range(0, max(1, len(tkeys) - len(k) + 1)))
    best_i, sc, wsc = -1, 0.0, 0.0
    for i, t in enumerate(toks):
        if compare_key(t) in NOTE_SKIP or len(compare_key(t)) < 3:
            continue
        s1 = score(t)
        w1 = s1 * min(1.0, len(compare_key(t).replace(" ", "")) / 7)  # specific (longer) words beat short common ones
        if s1 >= 0.72 and w1 > wsc:
            best_i, sc, wsc = i, s1, w1
    if best_i < 0:
        return "نمونه"
    best = toks[best_i]
    prev = toks[best_i - 1] if best_i else ""
    nxt = toks[best_i + 1] if best_i + 1 < len(toks) else ""
    if nxt and compare_key(nxt) not in NOTE_SKIP and len(compare_key(nxt)) >= 3 and score(nxt) >= 0.72:
        best = f"{best} {nxt}"
    elif prev and compare_key(prev) not in NOTE_SKIP and len(compare_key(prev)) >= 3:
        best = f"{prev} {best}"
    return best if sc >= 0.72 else "نمونه"


def find_phrase_words(words: list[dict], phrase: str) -> tuple[int, float]:
    """Best matching word position for a phrase, tolerant to recognition errors (Qwen -> قوان, letters merged/split):
    compares character sequences without spaces over a sliding window of words."""
    key = compare_key(phrase).replace(" ", "")
    if len(key) < 6:
        return -1, 0.0
    keys = [compare_key(w["w"]).replace(" ", "") for w in words]
    best, score, second = -1, 0.0, 0.0
    for i in range(len(words)):
        txt = ""
        j = i
        while j < len(words) and len(txt) < len(key) * 1.15:
            txt += keys[j]
            j += 1
        r = SequenceMatcher(None, key, txt, autojunk=False).ratio()
        if r > score:
            best, second, score = i, max(second, score) if abs(i - best) > 3 else second, r
        elif r > second and abs(i - best) > 3:
            second = r
    return (best, score) if score >= 0.5 and score - second >= 0.08 else (-1, score)


def find_phrase(sents: list[dict], phrase: str) -> tuple[int, float]:
    """Best matching sentence index for a phrase (fuzzy, normalised Persian)."""
    key = compare_key(phrase)
    if len(key) < 6:
        return -1, 0.0
    best, score = -1, 0.0
    for k, s in enumerate(sents):
        sk = compare_key(s["text"])
        joined = sk + " " + (compare_key(sents[k + 1]["text"]) if k + 1 < len(sents) else "")
        r = SequenceMatcher(None, key, sk[: len(key) + 20]).ratio()
        r = max(r, SequenceMatcher(None, key, joined[: len(key) + 20]).ratio() * 0.9)
        if key[:20] in sk:
            r = max(r, 0.95)
        elif key[:20] in joined:
            r = max(r, 0.7)
        if r > score:
            best, score = k, r
    return best, score


def note_anchors(notes: str, sents: list[dict]) -> list[dict]:
    """Quoted text or long phrases in the notes that match a spoken sentence."""
    if not notes:
        return []
    cands = re.findall(r"[«\"“']([^»\"”']{8,200})[»\"”']", notes)
    for part in re.split(r"[\n.؛;:،]", notes):
        part = part.strip()
        if len(part.split()) >= 5:
            cands.append(part)
    out, seen = [], set()
    for c in cands:
        i, sc = find_phrase(sents, c)
        if not (i >= 0 and sc >= 0.62):
            # word-level fallback, robust to recognition errors; map the word to its sentence
            allw = [w for s in sents for w in s.get("words", [])]
            wi, wsc = find_phrase_words(allw, c)
            if wi >= 0:
                t = allw[wi]["s"]
                i = next((s["i"] for s in sents if s["s"] - 0.05 <= t <= s["e"] + 0.05), -1)
                sc = wsc
        else:
            allw = [w for s in sents for w in s.get("words", [])]
            wi, _ = find_phrase_words(allw, c)
            t = allw[wi]["s"] if wi >= 0 else None
        if i >= 0 and sc >= 0.5 and i not in seen:
            seen.add(i)
            out.append({"i": i, "score": round(sc, 2), "phrase": c[:80], "t": t if wi >= 0 else None})
    return out


def _sentences(p: dict):
    from .smart import _output_sentences
    sents, tm = _output_sentences(p)
    for k, s in enumerate(sents):
        s["i"] = k
    return sents, tm


def _limit(items: list, n: int) -> list:
    return items[: max(0, int(n))]


# ------------------------------------------------------------------ step 1: plan

def plan(client, sents, tm, notes, r, hints) -> dict:
    budget = 12000 if client.small else 60000
    user = (f"Final video length: {tm.duration:.0f}s, {len(sents)} sentences.\n"
            f"Notes for THIS video from the user (highest priority):\n{notes or '-'}\n"
            f"Hints: {json.dumps(hints, ensure_ascii=False)}\n\n"
            "Return JSON:\n{\"intro_end\": last sentence index of the intro (hook part, usually < 40s),\n"
            " \"outro_start\": first sentence index of the closing part (thanks/like/subscribe/goodbye) or null,\n"
            " \"sections\": [{\"start\": i, \"title\": \"2-5 words\"}],\n"
            " \"motion_ranges\": [{\"start\": i, \"end\": j, \"why\": \"\"}]  // sentences to cover with FULL-SCREEN motion graphics "
            "(only when the notes ask for it, or when the speaker explains a concept while the screen shows nothing useful); keep it rare,\n"
            " \"examples\": [{\"start\": i, \"end\": j, \"label\": \"2-3 words\"}]  // moments where an impressive RESULT is shown on "
            "screen (e.g. a generated game, a simulation), usable as short teaser clips in the intro,\n"
            " \"callouts\": [{\"sentence\": i, \"text\": \"1-3 important words exactly as spoken (correct spelling)\"}]  // 2-5 key words of the "
            "INTRO to write on screen beside the presenter in stylish boxes,\n"
            " \"intro_style\": \"motion\"|\"teaser\"|\"face\"}\n\nTranscript:\n" + _digest(sents, budget))
    return client.chat_json(SYSTEM + "\n\nUser's editing guide:\n" + _guide(r, client.small), user, max_tokens=2500)


def _clean_plan(raw: dict, sents: list[dict]) -> dict:
    n = len(sents)

    def idx(v, default=None):
        try:
            v = int(v)
            return v if 0 <= v < n else default
        except Exception:
            return default

    out = {"intro_end": idx(raw.get("intro_end"), None), "outro_start": idx(raw.get("outro_start"), None),
           "sections": [], "motion_ranges": [], "examples": [], "intro_style": raw.get("intro_style") or "teaser", "callouts": []}
    for cl in raw.get("callouts") or []:
        i = idx(cl.get("sentence"))
        if i is not None and str(cl.get("text", "")).strip():
            out["callouts"].append({"i": i, "text": str(cl["text"]).strip()[:32]})
    for s in raw.get("sections") or []:
        i = idx(s.get("start"))
        if i is not None:
            out["sections"].append({"start": i, "title": str(s.get("title", ""))[:40]})
    for key in ("motion_ranges", "examples"):
        for s in raw.get(key) or []:
            a, b = idx(s.get("start")), idx(s.get("end"))
            if a is None:
                continue
            b = b if b is not None and b >= a else a
            item = {"start": a, "end": b}
            if key == "examples":
                item["label"] = str(s.get("label", ""))[:30]
            else:
                item["why"] = str(s.get("why", ""))[:80]
            out[key].append(item)
    out["sections"].sort(key=lambda x: x["start"])
    return out


def fallback_plan(sents: list[dict], tm) -> dict:
    n = len(sents)
    intro_end = 0
    for s in sents:
        if s["oe"] <= min(30.0, max(10.0, tm.duration * 0.08)):
            intro_end = s["i"]
    outro = None
    for s in sents[int(n * 0.7):]:
        if CLOSING.search(s["text"]):
            outro = s["i"]
            break
    secs, step = [], max(1, n // max(1, int(tm.duration // 150) + 1))
    for k in range(0, n, step):
        secs.append({"start": k, "title": " ".join(sents[k]["text"].split()[:4])})
    return {"intro_end": intro_end, "outro_start": outro, "sections": secs, "motion_ranges": [], "examples": [],
            "intro_style": "face", "callouts": []}


# ------------------------------------------------------------------ step 3: per-section highlights

def section_highlights(client, sents, a, b, r_params, minutes: float) -> dict:
    zmax = max(0, round(float(r_params.get("zoom_per_min", 1.5)) * minutes))
    kmax = max(0, round(float(r_params.get("keyword_per_min", 1.2)) * minutes))
    lines = "\n".join(f"{s['i']}: [{s['os']:.0f}s] {s['text']}" for s in sents[a:b + 1])
    user = (f"Sentences {a}-{b} of the tutorial (screen recording is visible during these).\n"
            f"Pick at most {zmax} zooms (only where a specific button/menu/text/option on screen is discussed) and at most "
            f"{kmax} keyword highlights (key concepts, 1-4 words, with an icon name from this list: {', '.join(motion.ICONS[:80])}).\n"
            "JSON: {\"zooms\":[{\"sentence\":i,\"target\":\"what exactly on screen\"}],"
            "\"keywords\":[{\"sentence\":i,\"text\":\"\",\"icon\":\"\"}]}\n\n" + lines)
    return client.chat_json(SYSTEM, user, max_tokens=1500)


def fallback_keywords(sents, a, b, per_min: float, minutes: float) -> list[dict]:
    out, seen = [], set()
    cap = max(0, round(per_min * minutes))
    for s in sents[a:b + 1]:
        for tok in re.findall(r"[A-Za-z][A-Za-z0-9.\-+]{2,}(?:\s?\d+(?:\.\d+)?)?", s["text"]):
            k = tok.lower()
            if k in seen or k in {"the", "and", "you", "for", "with", "this"}:
                continue
            seen.add(k)
            out.append({"sentence": s["i"], "text": tok, "icon": "auto_awesome"})
            break
        if len(out) >= cap:
            break
    return out


# ------------------------------------------------------------------ step 4: zoom targets

def zone_near(zones: list[dict], s: float, e: float) -> tuple[float, float, float, float, float] | None:
    """Best activity zone overlapping a spoken sentence (with 1.5 s tolerance): (cx, cy, size, t0, t1)."""
    best = None
    for z in zones:
        if z["t1"] < s - 1.5 or z["t0"] > e + 1.5:
            continue
        if best is None or z["score"] > best["score"]:
            best = z
    if not best:
        return None
    x0, y0, x1, y1 = best["box"]
    return (x0 + x1) / 2, (y0 + y1) / 2, max(x1 - x0, y1 - y0), best["t0"], best["t1"]


def activity_center(src: str, t: float, span: float = 3.0) -> tuple[float, float, float] | None:
    W, H = 256, 144
    prev, pts = None, []
    for _, fr in graphics.stream_frames(src, 4, W, H, gray=True, start=max(0, t - 0.5), duration=span):
        if prev is not None:
            d = np.abs(fr.astype(np.int16) - prev.astype(np.int16)) > 18
            if 0.0025 < d.mean() < 0.15:  # ignore cursor-only movement
                ys, xs = np.nonzero(d)
                pts.append((xs.mean() / W, ys.mean() / H, (xs.max() - xs.min() + 1) / W, (ys.max() - ys.min() + 1) / H))
        prev = fr
    if len(pts) < 2:
        return None
    a = np.array(pts)
    if a[:, 0].std() > 0.12 or a[:, 1].std() > 0.12:
        return None
    return float(np.median(a[:, 0])), float(np.median(a[:, 1])), float(max(np.median(a[:, 2]), np.median(a[:, 3])))


def vision_targets(client, src: str, items: list[dict]) -> dict:
    """items: [{"k", "t", "target"}] -> {k: (cx, cy, size)} normalised to the full frame."""
    import cv2
    out = {}
    for b in range(0, len(items), 6):
        batch = items[b:b + 6]
        frames = graphics.sample_frames(src, [x["t"] for x in batch], 768)
        imgs, used = [], []
        for x, f in zip(batch, frames):
            if f is not None:
                imgs.append(cv2.imencode(".jpg", f, [cv2.IMWRITE_JPEG_QUALITY, 72])[1].tobytes())
                used.append(x)
        if not imgs:
            continue
        desc = "\n".join(f"{n}: {x['target']}" for n, x in enumerate(used))
        try:
            res = client.chat_json(SYSTEM, "Screenshots of a screen recording, numbered in order. For each, return the bounding "
                                   "box of the element described, normalised 0..1 as [x0,y0,x1,y1]. If not visible, null.\n" + desc +
                                   "\nJSON: {\"boxes\":[{\"i\":0,\"box\":[x0,y0,x1,y1]}]}", images=imgs, max_tokens=600)
        except UserError:
            continue
        for bx in (res.get("boxes") or []) if isinstance(res, dict) else []:
            try:
                i = int(bx.get("i"))
                x0, y0, x1, y1 = [float(v) for v in bx.get("box")]
            except Exception:
                continue
            if 0 <= i < len(used) and 0 <= x0 < x1 <= 1 and 0 <= y0 < y1 <= 1:
                out[used[i]["k"]] = ((x0 + x1) / 2, (y0 + y1) / 2, max(x1 - x0, y1 - y0))
    return out


# ------------------------------------------------------------------ step 5: motion graphics script

def motion_script(client, sents, a, b, examples: list[dict], seg_start: float, seg_dur: float) -> list[dict]:
    lines = "\n".join(f"[{s['os'] - seg_start:.1f}-{s['oe'] - seg_start:.1f}s] {s['text']}" for s in sents[a:b + 1])
    ex = [{"id": k, "label": e["label"]} for k, e in enumerate(examples)]
    schema = ("Scene types and data (all text in the video's language, words copied from the speech so they appear exactly when "
              "spoken):\n"
              " title{title,subtitle?,icon?,highlight?:[word]}  opening of a topic\n"
              " words{phrases:[1-3 short key phrases from the speech],highlight?:[word]}  kinetic typography, each phrase in a different box\n"
              " keyword{text,sub?}  one term (names in Latin as written officially)\n"
              " bullets{title?,items:[{text,icon}] 2-4}   checklist{title?,items:[..] 2-5}   cards{items:[{title,icon,text?}] 2-4}\n"
              " compare{right:{title,items},left:{title,items}}   stat{value,label}  (value like '3.5x', '70%', '1,000,000')\n"
              " bars{title?,items:[{label,value:number}] 2-5}   flow{steps:[..] 2-4}   timeline{items:[..] 2-5}\n"
              " icon{icon,label}   quote{text,highlight?:[word]}   tool{name,tagline?,icon?}   example{example:id,label}")
    user = (f"Design full-screen motion graphics for a {seg_dur:.1f}s part of the video. The speaker is not shown; the "
            "graphics must illustrate EXACTLY what is being said at each moment (times relative to this part).\n"
            f"{schema}\nIcons: {', '.join(motion.ICONS)}\n"
            f"Example clips available from later in the video (show them with type 'example' when the speaker mentions "
            f"such results): {json.dumps(ex, ensure_ascii=False) if ex else 'none'}\n"
            "Rules: scenes cover the whole part without gaps, each 2.5-8s, change on sentence boundaries; never the same type "
            "twice in a row; prefer the richest fitting type (numbers -> stat/bars, steps -> flow/checklist, several features -> "
            "cards/bullets, A vs B -> compare); max 6 words per item; never invent facts that are not in the speech. JSON: {\"scenes\":[{\"type\":\"\",\"start\":sec,\"end\":sec,\"data\":{}}]}\n\nSpeech:\n" + lines)
    res = client.chat_json(SYSTEM, user, max_tokens=4000)
    return res.get("scenes", []) if isinstance(res, dict) else []


def fallback_motion(sents, a, b, seg_start: float, examples: list[dict]) -> list[dict]:
    out = []
    ex_i = 0
    for k, s in enumerate(sents[a:b + 1]):
        txt = s["text"]
        latin = re.findall(r"[A-Za-z][A-Za-z0-9.\-+]{2,}", txt)
        if k == 0:
            sc = {"type": "title", "data": {"title": " ".join(txt.split()[:6]), "icon": "auto_awesome"}}
        elif examples and ex_i < len(examples) and k % 3 == 2:
            sc = {"type": "example", "data": {"example": ex_i, "label": examples[ex_i]["label"]}}
            ex_i += 1
        elif latin:
            sc = {"type": "keyword", "data": {"text": " ".join(latin[:3]), "sub": " ".join(txt.split()[:7])}}
        else:
            toks = txt.split()[:12]
            n = 3 if len(toks) >= 9 else 2 if len(toks) >= 5 else 1
            step = math.ceil(len(toks) / n)
            sc = {"type": "words", "data": {"phrases": [" ".join(toks[q:q + step]) for q in range(0, len(toks), step)][:3]}}
        sc["start"], sc["end"] = s["os"] - seg_start, s["oe"] - seg_start
        out.append(sc)
    return out


def _clean_scenes(raw: list[dict], seg_dur: float, examples: list[dict]) -> list[dict]:
    scenes = []
    for sc in raw:
        try:
            s, e = float(sc.get("start")), float(sc.get("end"))
        except Exception:
            continue
        if sc.get("type") == "example":
            d = sc.get("data") or {}
            try:
                ex = examples[int(d.get("example", sc.get("example", -1)))]
            except Exception:
                continue
            sc = {"type": "example", "data": {"source_s": ex["source_s"], "label": d.get("label") or ex["label"]}}
        v = motion.validate(sc)
        if not v:
            continue
        v["s"], v["e"] = max(0.0, s), min(seg_dur, e)
        if v["e"] - v["s"] >= 0.8:
            scenes.append(v)
    scenes.sort(key=lambda x: x["s"])
    merged = []
    for v in scenes:  # remove overlaps, close gaps
        if merged and v["s"] < merged[-1]["e"]:
            v["s"] = merged[-1]["e"]
            if v["e"] - v["s"] < 0.8:
                continue
        if merged and v["s"] > merged[-1]["e"]:
            merged[-1]["e"] = v["s"]
        merged.append(v)
    if merged:
        merged[0]["s"] = 0.0
        merged[-1]["e"] = seg_dur
    return merged


# ------------------------------------------------------------------ main

def direct(p: dict, job, notes: str | None = None, use_ai: bool = True) -> dict:
    if not p.get("transcript"):
        raise UserError("اول ادیت خودکار (متن و کات‌ها) انجام شود.")
    r = recipe_mod.get(p.get("recipe"))
    prm = {**recipe_mod.DEFAULT_PARAMS, **r.get("params", {})}
    if p.get("style_template"):
        for k in ("zoom_per_min",):
            if k in (p["style_template"].get("params") or {}):
                prm[k] = min(prm[k] * 1.5, float(p["style_template"]["params"][k]))
    notes = p.get("notes", "") if notes is None else notes
    p["notes"] = notes
    sents, tm = _sentences(p)
    if not sents:
        raise UserError("متنی برای تحلیل وجود ندارد.")
    m = project.master(p)
    client = None
    engine = "rules"
    conf = llm_mod.configured()
    if use_ai and conf.get("ok"):
        client = llm_mod.LLM()
        engine = f"ai:{conf['provider']}:{conf['model']}"
    report: list[str] = []

    # hints: script-reading ranges & note anchors
    anchors = note_anchors(notes, sents)
    reading = []
    for fr in p.get("layout", {}).get("face_ranges", []):
        if fr.get("auto"):
            ii = [s["i"] for s in sents if s["s"] < fr["e"] and s["e"] > fr["s"]]
            if ii:
                reading.append([ii[0], ii[-1]])
    hints = {"note_anchor_sentences": [a["i"] for a in anchors], "script_reading_sentences": reading}

    # 1) plan
    job.update(0.05, "کارگردان: طرح کلی ویدیو")
    pl = None
    if client:
        try:
            pl = _clean_plan(plan(client, sents, tm, notes, r, hints), sents)
        except UserError as e:
            report.append(f"plan: {e}")
    if not pl:
        pl = fallback_plan(sents, tm)
        if notes and re.search(r"موشن|motion", notes, re.I):
            for a in anchors:
                end = a["i"]
                for rr in reading:
                    if rr[0] <= a["i"] + 2 and rr[1] >= a["i"]:
                        end = rr[1]
                if re.search(r"جمله[‌ ]?(ی)? ?بعد|next sentence", notes):
                    end = max(end, min(len(sents) - 1, a["i"] + 1))
                elif end == a["i"]:
                    end = min(len(sents) - 1, a["i"] + 2)
                pl["motion_ranges"].append({"start": a["i"], "end": end, "why": "notes"})
    # 2) snap motion ranges to note anchors (the user's quoted sentence is exact)
    for mr in pl["motion_ranges"]:
        near = [a for a in anchors if abs(a["i"] - mr["start"]) <= 3]
        if near:
            mr["start"] = min(near, key=lambda a: abs(a["i"] - mr["start"]))["i"]
            mr["end"] = max(mr["end"], mr["start"])
    if pl["outro_start"] is None:
        for s in sents[int(len(sents) * 0.7):]:
            if CLOSING.search(s["text"]):
                pl["outro_start"] = s["i"]
                break
    outro_i = pl["outro_start"] if pl["outro_start"] is not None else len(sents)
    has_face = project.role_source(p, "face") is not None
    open_face = bool(p.get("open_with_face", prm.get("open_with_face", True))) and has_face and len(sents) > 1
    if open_face:  # the first sentence (greeting / hook) is always the presenter, the intro starts after it
        for mr in pl["motion_ranges"]:
            if mr["start"] == 0:
                mr["start"] = 1
                mr["end"] = max(1, mr["end"])
    # motion ranges must not overlap the outro, and not each other
    mrs = []
    for mr in sorted(pl["motion_ranges"], key=lambda x: x["start"]):
        mr["end"] = min(mr["end"], outro_i - 1)
        if mr["end"] < mr["start"] or (mrs and mr["start"] <= mrs[-1]["end"]):
            continue
        mrs.append(mr)
    if not pl["examples"]:  # without AI: results playing on screen later in the video are the intro examples
        try:
            from .smart import screen_activity
            allw = [w for s_ in sents for w in s_.get("words", [])]
            for pb in screen_activity(p)["playback"]:
                n_ = max(1, int(round((pb["t1"] - pb["t0"]) / 4.2)))
                step = (pb["t1"] - pb["t0"]) / n_
                for q in range(n_):  # long playback = several results shown one after another
                    a_, b_ = pb["t0"] + q * step, pb["t0"] + (q + 1) * step
                    txt = " ".join(w["w"] for w in allw if a_ - 1.0 <= w["s"] <= b_)
                    si = [s_["i"] for s_ in sents if s_["e"] > a_ and s_["s"] < b_]
                    if not si or sents[si[0]]["os"] < 15:
                        continue
                    lab = note_label(notes, txt)
                    if pl["examples"] and pl["examples"][-1].get("label") == lab and lab != "نمونه":
                        continue
                    pl["examples"].append({"start": si[0], "end": si[-1], "label": lab, "t": a_ + 0.3})
            if pl["examples"] and pl["intro_style"] == "face":
                pl["intro_style"] = "teaser"
        except Exception as e:  # noqa: BLE001
            log.warning("example detection failed: %s", e)
    examples = []
    for ex in pl["examples"]:
        if any(mr["start"] <= ex["start"] <= mr["end"] for mr in mrs) and not ex.get("t"):
            continue
        s0 = sents[ex["start"]]
        src_s = ex.get("t") or s0["s"]
        try:  # start the clip where the result is actually playing on screen
            if ex.get("t"):
                raise StopIteration
            from .smart import screen_activity
            pbs = [pb for pb in screen_activity(p)["playback"] if pb["t1"] > s0["s"] - 1 and pb["t0"] < sents[ex["end"]]["e"] + 1]
            if pbs:
                src_s = max(s0["s"], pbs[0]["t0"] + 0.3)
        except (Exception, StopIteration):
            pass
        examples.append({"label": ex["label"] or " ".join(s0["text"].split()[:3]), "source_s": round(src_s, 2),
                         "dur": min(8.0, max(2.5, sents[ex["end"]]["e"] - s0["s"]))})

    # clear previous director output
    p["overlays"] = [o for o in p.get("overlays", []) if not o.get("director")]
    p["zooms"] = [z for z in p.get("zooms", []) if not (z.get("director") or z.get("auto"))]
    p["layout"]["face_ranges"] = [f for f in p["layout"].get("face_ranges", []) if not f.get("director")]
    p["motion"] = []

    # 5) motion graphics ranges
    fps = render.target_fps(m["probe"])
    for k, mr in enumerate(mrs):
        job.update(0.15 + 0.3 * k / max(1, len(mrs)), "کارگردان: سناریوی موشن گرافیک")
        a, b = mr["start"], mr["end"]
        seg_s, seg_e = sents[a]["os"], sents[b]["oe"]
        dur = seg_e - seg_s
        raw = []
        if client:
            try:
                raw = motion_script(client, sents, a, b, examples, seg_s, dur)
            except UserError as e:
                report.append(f"motion: {e}")
        scenes = _clean_scenes(raw, dur, examples)
        if not scenes:
            scenes = _clean_scenes(fallback_motion(sents, a, b, seg_s, examples), dur, examples)
        for sc in scenes:  # anchor to master time so later cut changes keep it in sync
            sc["ms"] = round(tm.to_master(seg_s + sc["s"]), 3)
            sc["me"] = round(tm.to_master(seg_s + sc["e"]), 3)
        seg_ms = sents[a]["s"] - 0.05
        anc = next((x for x in anchors if x["i"] == a and x.get("t")), None)
        if anc and sents[a]["s"] < anc["t"] < sents[a]["e"]:
            seg_ms = anc["t"] - 0.08   # the user's quoted sentence starts in the middle of a recognised "sentence"
            seg_s = tm.to_out_clamped(seg_ms)
            dur = seg_e - seg_s
            for sc in scenes:
                sc["ms"] = round(max(sc["ms"], seg_ms), 3)
        p["motion"].append({"id": _uid(), "s": round(seg_ms, 3), "e": round(sents[b]["e"] + 0.15, 3),
                            "scenes": scenes, "enabled": True, "why": mr.get("why", "")})

    # intro: teaser clips or presenter
    intro_end = pl["intro_end"] if pl["intro_end"] is not None else 0
    in_motion = lambda i: any(mr["start"] <= i <= mr["end"] for mr in mrs)  # noqa: E731
    intro_free = [s for s in sents[: intro_end + 1] if not in_motion(s["i"]) and not (open_face and s["i"] == 0)]
    if intro_free and pl["intro_style"] == "teaser" and examples:
        t0, t1 = intro_free[0]["s"], intro_free[-1]["e"]
        slots = min(3, len(examples), max(1, int((t1 - t0) // 2.5)))
        span = (t1 - t0) / slots
        for k in range(slots):
            ex = examples[k]
            p["overlays"].append({"id": _uid(), "type": "clip", "s": round(t0 + k * span, 3), "e": round(t0 + (k + 1) * span, 3),
                                  "source_s": ex["source_s"], "label": ex["label"], "enabled": True, "director": True})
    elif intro_free and pl["intro_style"] == "face":
        p["layout"]["face_ranges"].append({"id": _uid(), "s": intro_free[0]["s"], "e": intro_free[-1]["e"], "director": True})
    if open_face:
        firsts = [mr_s for mr_s in (sents[mr["start"]]["s"] - 0.05 for mr in mrs)]
        firsts += [o["s"] for o in p["overlays"] if o.get("type") == "clip" and o.get("director")]
        intro_start = min([x for x in firsts if x <= sents[min(intro_end + 1, len(sents) - 1)]["e"] + 1] or
                          [sents[min(intro_end, len(sents) - 1)]["e"] if pl["intro_style"] == "face" else sents[0]["e"] + 0.1])
        intro_start = max(intro_start, sents[0]["e"] + 0.05)
        p["layout"]["face_ranges"] = [f for f in p["layout"]["face_ranges"] if not (f.get("director") and f["s"] < intro_start)]
        p["layout"]["face_ranges"].append({"id": _uid(), "s": 0.0, "e": round(intro_start, 3), "director": True, "open": True})

    # intro callouts: important words written beside the presenter while they are said
    place_callouts(p, pl, sents, notes, intro_end, in_motion)

    # 3) + 4) sections: zooms and keyword highlights
    secs = pl["sections"] or [{"start": 0, "title": ""}]
    bounds = [s["start"] for s in secs] + [outro_i]
    zoom_req = []
    for k in range(len(secs)):
        a, b = max(intro_end + 1, bounds[k]), min(bounds[k + 1] - 1, outro_i - 1)
        if b < a:
            continue
        job.update(0.45 + 0.3 * k / len(secs), "کارگردان: زوم‌ها و نکته‌های مهم")
        free = [s for s in sents[a:b + 1] if not in_motion(s["i"])]
        if not free:
            continue
        minutes = max(0.3, (free[-1]["oe"] - free[0]["os"]) / 60)
        hl = None
        if client:
            for c0 in range(a, b + 1, 45):
                c1 = min(b, c0 + 44)
                try:
                    part = section_highlights(client, sents, c0, c1, prm, minutes * (c1 - c0 + 1) / max(1, b - a + 1))
                    hl = hl or {"zooms": [], "keywords": []}
                    hl["zooms"] += part.get("zooms", []) if isinstance(part, dict) else []
                    hl["keywords"] += part.get("keywords", []) if isinstance(part, dict) else []
                except UserError as e:
                    report.append(f"section: {e}")
        if hl is None:
            hl = {"zooms": [], "keywords": fallback_keywords(sents, a, b, prm["keyword_per_min"], minutes)}
        kcap = max(0, round(prm["keyword_per_min"] * minutes)) or (1 if minutes > 0.5 else 0)
        last_t = -99.0
        for kw in hl.get("keywords", [])[: kcap + 2]:
            try:
                s = sents[int(kw["sentence"])]
            except Exception:
                continue
            if in_motion(s["i"]) or s["i"] < a or s["i"] > b or s["s"] - last_t < 8:
                continue
            last_t = s["s"]
            icon = kw.get("icon") if kw.get("icon") in motion.ICONS else "auto_awesome"
            p["overlays"].append({"id": _uid(), "type": "keyword", "s": round(s["s"] + 0.15, 3), "e": round(s["s"] + 2.8, 3),
                                  "text": normalize(str(kw.get("text", "")))[:40], "icon": icon, "enabled": True, "director": True})
        zcap = max(0, round(prm["zoom_per_min"] * minutes))
        for z in hl.get("zooms", [])[:zcap]:
            try:
                s = sents[int(z["sentence"])]
            except Exception:
                continue
            if in_motion(s["i"]) or s["i"] < a or s["i"] > b:
                continue
            zoom_req.append({"k": len(zoom_req), "t": (s["s"] + s["e"]) / 2, "s": s["s"], "e": s["e"], "target": str(z.get("target", ""))[:80]})

    job.update(0.8, "کارگردان: پیدا کردن جای دقیق زوم")
    boxes = {}
    if client and client.caps.get("vision") and zoom_req:
        try:
            boxes = vision_targets(client, m["path"], zoom_req)
        except Exception as e:  # noqa: BLE001
            report.append(f"vision: {e}")
    last_e = -99.0
    from .smart import screen_activity
    try:
        zones_act = screen_activity(p)["zones"]
    except Exception as e:  # noqa: BLE001
        log.warning("activity analysis failed: %s", e)
        zones_act = []
    for zr in zoom_req:
        zn = zone_near(zones_act, zr["s"], zr["e"])
        box = boxes.get(zr["k"]) or (zn[:3] if zn else None)
        if not box or zr["s"] - last_e < 6:
            continue
        cx, cy, size = box
        scale = float(np.clip(0.5 / max(0.08, size), 1.3, float(prm.get("zoom_scale_max", 2.0))))
        s, e = zr["s"] - 0.3, min(zr["e"] + 0.6, zr["s"] + 7)
        if zn:  # follow the real action on screen
            s, e = min(s, zn[3] - 0.7), max(e, min(zn[4] + 0.9, s + 8))
        if e - s < 2.4:
            e = s + 2.4
        p["zooms"].append({"id": _uid(), "s": round(s, 3), "e": round(e, 3), "x": round(cx, 3), "y": round(cy, 3), "z": round(scale, 2),
                           "enabled": True, "director": True})
        last_e = e
    if not any(z.get("director") for z in p["zooms"]):
        from .smart import auto_zoom
        auto_zoom(p, job.sub(0.82, 0.95), max_per_min=float(prm["zoom_per_min"]))  # updates p["zooms"] in place
        for z in p["zooms"]:  # never zoom during motion graphics or the opening on the presenter
            if any(seg["s"] <= z["s"] <= seg["e"] for seg in p.get("motion", [])) or \
               any(f.get("open") and z["s"] < f["e"] for f in p["layout"]["face_ranges"]):
                z["enabled"] = False

    # outro start (master time) + chapters
    outro_s = sents[outro_i]["s"] if outro_i < len(sents) else None
    p["director"] = {
        "engine": engine, "recipe": r["id"], "outro_s": outro_s,
        "intro_end_s": sents[intro_end]["e"] if sents else 0,
        "sections": [{"t": round(sents[s["start"]]["os"]), "title": s["title"]} for s in secs if s["title"]],
        "motion": len(p["motion"]), "zooms": sum(1 for z in p["zooms"] if z.get("director") or z.get("auto")),
        "keywords": sum(1 for o in p["overlays"] if o.get("type") == "keyword" and o.get("director")),
        "clips": sum(1 for o in p["overlays"] if o.get("type") == "clip" and o.get("director")),
        "callouts": sum(1 for o in p["overlays"] if o.get("type") == "callout" and o.get("director")),
        "anchors": anchors, "notes_used": bool(notes), "report": report,
        "cost": client.cost() if client else 0, "intro_style": pl["intro_style"],
    }
    if p["director"]["sections"] and not p.get("youtube"):
        p["youtube"] = {"chapters": p["director"]["sections"],
                        "chapters_text": "\n".join(f"{c['t'] // 60}:{c['t'] % 60:02d} {c['title']}" for c in p["director"]["sections"])}
    project.save(p, snapshot=True)
    job.update(1.0, "طرح ادیت آماده شد")
    return p["director"]


def outro_icon_times(p: dict, tm, outro_out: float, total: float) -> dict | None:
    """Times (relative to the outro start) when like / subscribe / bell are said, if they are said."""
    words = (p.get("transcript") or {}).get("words", [])
    found = {}
    for w in words:
        o = tm.to_out((w["s"] + w["e"]) / 2)
        if o is None or o < outro_out or o > total:
            continue
        rel = o - outro_out
        for key, rx in (("like", LIKE_W), ("sub", SUB_W), ("bell", BELL_W)):
            if key not in found and rx.search(w["w"]):
                found[key] = rel
    if not found:
        return None
    t_like = found.get("like", 0.9)
    t_sub = max(t_like + 0.8, found.get("sub", t_like + 1.0))
    t_bell = max(t_sub + 0.8, found.get("bell", t_sub + 1.0))
    return {"like": t_like, "sub": t_sub, "bell": t_bell}
