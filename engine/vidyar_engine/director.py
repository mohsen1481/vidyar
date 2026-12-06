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
import logging
import re
import uuid
from difflib import SequenceMatcher

import numpy as np

from . import config, cutter, graphics, llm as llm_mod, motion, project, recipe as recipe_mod, render
from .jobs import UserError
from .persian import compare_key, normalize

log = logging.getLogger("vidyar.director")

CLOSING = re.compile(r"(لایک|سابسکرایب|ساب‌?سکرایب|زنگوله|خداحافظ|خدانگهدار|ممنون که|مرسی که|تا ویدیوی بعد|ویدیوی بعدی|"
                     r"subscribe|like the video|bye|see you|thanks for watching)", re.I)
LIKE_W = re.compile(r"(لایک|like)", re.I)
SUB_W = re.compile(r"(سابسکرایب|ساب|عضو|subscribe)", re.I)
BELL_W = re.compile(r"(زنگوله|نوتیفیکیشن|اعلان|bell|notification)", re.I)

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
        if i >= 0 and sc >= 0.62 and i not in seen:
            seen.add(i)
            out.append({"i": i, "score": round(sc, 2), "phrase": c[:80]})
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
           "sections": [], "motion_ranges": [], "examples": [], "intro_style": raw.get("intro_style") or "teaser"}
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
            "intro_style": "face"}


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
    schema = ("Scene types and data: title{title,subtitle?,icon?} keyword{text,sub?} bullets{title?,items:[{text,icon}] 2-4} "
              "compare{right:{title,items},left:{title,items}} stat{value,label} flow{steps:[..] 2-4} icon{icon,label} "
              "timeline{items:[..]} quote{text} tool{name,tagline?,icon?} example{example:id,label}")
    user = (f"Design full-screen motion graphics for a {seg_dur:.1f}s part of the video. The speaker is not shown; the "
            "graphics must illustrate EXACTLY what is being said at each moment (times relative to this part).\n"
            f"{schema}\nIcons: {', '.join(motion.ICONS)}\n"
            f"Example clips available from later in the video (show them with type 'example' when the speaker mentions "
            f"such results): {json.dumps(ex, ensure_ascii=False) if ex else 'none'}\n"
            "Rules: scenes cover the whole part without gaps, each 2.5-8s, change on sentence boundaries, varied types, "
            "short text. JSON: {\"scenes\":[{\"type\":\"\",\"start\":sec,\"end\":sec,\"data\":{}}]}\n\nSpeech:\n" + lines)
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
            sc = {"type": "quote", "data": {"text": " ".join(txt.split()[:14])}}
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
                end = max(end, min(len(sents) - 1, a["i"] + 5))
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
    examples = []
    for ex in pl["examples"]:
        if any(mr["start"] <= ex["start"] <= mr["end"] for mr in mrs):
            continue
        s0 = sents[ex["start"]]
        examples.append({"label": ex["label"] or " ".join(s0["text"].split()[:3]), "source_s": round(s0["s"], 2),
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
        p["motion"].append({"id": _uid(), "s": round(sents[a]["s"] - 0.05, 3), "e": round(sents[b]["e"] + 0.15, 3),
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
    for zr in zoom_req:
        box = boxes.get(zr["k"]) or activity_center(m["path"], zr["s"])
        if not box or zr["s"] - last_e < 6:
            continue
        cx, cy, size = box
        scale = float(np.clip(0.55 / max(0.08, size), 1.3, float(prm.get("zoom_scale_max", 2.2))))
        s, e = zr["s"] - 0.2, min(zr["e"] + 0.5, zr["s"] + 7)
        if e - s < 2.2:
            e = s + 2.2
        p["zooms"].append({"id": _uid(), "s": round(s, 3), "e": round(e, 3), "x": round(cx, 3), "y": round(cy, 3), "z": round(scale, 2),
                           "enabled": True, "director": True})
        last_e = e
    if not client and not any(z.get("director") for z in p["zooms"]):
        from .smart import auto_zoom
        auto_zoom(p, job.sub(0.82, 0.95), max_per_min=float(prm["zoom_per_min"]))  # updates p["zooms"] in place

    # outro start (master time) + chapters
    outro_s = sents[outro_i]["s"] if outro_i < len(sents) else None
    p["director"] = {
        "engine": engine, "recipe": r["id"], "outro_s": outro_s,
        "intro_end_s": sents[intro_end]["e"] if sents else 0,
        "sections": [{"t": round(sents[s["start"]]["os"]), "title": s["title"]} for s in secs if s["title"]],
        "motion": len(p["motion"]), "zooms": sum(1 for z in p["zooms"] if z.get("director") or z.get("auto")),
        "keywords": sum(1 for o in p["overlays"] if o.get("type") == "keyword" and o.get("director")),
        "clips": sum(1 for o in p["overlays"] if o.get("type") == "clip" and o.get("director")),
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
