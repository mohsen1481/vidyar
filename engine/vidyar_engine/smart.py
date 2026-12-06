"""AI-assisted features: script-reading detection, auto zoom, LLM edit plan, subtitle fixing/translation,
YouTube chapters & metadata."""
from __future__ import annotations

import json
import logging
import uuid

import numpy as np

from . import config, cutter, graphics, project, render
from .jobs import UserError
from .llm import LLM
from .persian import normalize

log = logging.getLogger("vidyar.smart")


def _uid() -> str:
    return uuid.uuid4().hex[:8]


def _fmt(t: float) -> str:
    t = max(0, int(t))
    h, r = divmod(t, 3600)
    m, s = divmod(r, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def _output_sentences(p: dict) -> tuple[list[dict], cutter.TimeMap]:
    """Sentences of the kept transcript in output time (for LLM prompts)."""
    info = project.master(p)["probe"]
    fps = render.target_fps(info)
    keep = render.project_keep(p, info, fps)
    tm = cutter.TimeMap(keep)
    words = (p.get("transcript") or {}).get("words", [])
    sents, cur = [], []
    for w in words:
        o = tm.to_out((w["s"] + w["e"]) / 2)
        if o is None:
            continue
        if cur and (w["s"] - cur[-1]["e"] > 0.8 or len(cur) > 40):
            sents.append(cur)
            cur = []
        cur.append(w)
        if w["w"].endswith((".", "؟", "?", "!")):
            sents.append(cur)
            cur = []
    if cur:
        sents.append(cur)
    out = []
    for i, ws in enumerate(sents):
        out.append({"i": i, "s": ws[0]["s"], "e": ws[-1]["e"], "os": tm.to_out_clamped(ws[0]["s"]),
                    "oe": tm.to_out_clamped(ws[-1]["e"]), "text": normalize(" ".join(w["w"] for w in ws)), "words": ws})
    return out, tm


# ---------------------------------------------------------------- script reading detection

def _thumb_feature(img: np.ndarray) -> np.ndarray:
    import cv2
    small = cv2.resize(img, (32, 18), interpolation=cv2.INTER_AREA).astype(np.float32).ravel()
    small = (small - small.mean()) / (small.std() + 1e-6)
    return small


def detect_script_reading(p: dict, job, ref_time: float | None = None, use_ai: bool = False,
                          threshold: float = 0.88) -> dict:
    """Find stretches where the screen shows the page the presenter reads from (e.g. a ChatGPT tab).

    With ref_time: frames similar to that reference frame. Otherwise: cluster frames, and either ask a
    vision model which clusters show an AI chat / script page, or use a heuristic (long static text pages).
    """
    m = project.master(p)
    dur = m["probe"]["duration"]
    feats, times = [], []
    step = 1.0 if dur < 3600 else 2.0
    for t, frame in graphics.stream_frames(m["path"], 1 / step, 160, 90, gray=True, progress=job):
        feats.append(_thumb_feature(frame))
        times.append(t)
        if len(times) % 60 == 0:
            job.update(min(0.6, t / dur * 0.6), "بررسی صفحه‌های ضبط‌شده")
    if not feats:
        return p
    F = np.stack(feats)
    flagged = np.zeros(len(F), dtype=bool)
    if ref_time is not None:
        ref = F[min(len(F) - 1, int(ref_time / step))]
        sim = (F @ ref) / len(ref)
        flagged = sim > threshold
    else:
        # greedy clustering
        centers, labels = [], np.zeros(len(F), dtype=int)
        for i, f in enumerate(F):
            best, bi = -1, -1
            for ci, c in enumerate(centers):
                s = float(f @ c) / len(f)
                if s > best:
                    best, bi = s, ci
            if best > 0.9:
                labels[i] = bi
            else:
                centers.append(f)
                labels[i] = len(centers) - 1
        counts = np.bincount(labels)
        big = [c for c in np.argsort(-counts) if counts[c] * step >= 8][:12]
        chosen = set()
        if use_ai and big:
            llm = LLM()
            imgs, idx = [], []
            for c in big:
                i = int(np.where(labels == c)[0][len(np.where(labels == c)[0]) // 2])
                fr = graphics.sample_frames(m["path"], [times[i]], 640)[0]
                if fr is None:
                    continue
                import cv2
                ok, buf = cv2.imencode(".jpg", fr, [cv2.IMWRITE_JPEG_QUALITY, 70])
                imgs.append(buf.tobytes())
                idx.append(int(c))
            job.update(0.75, "پرسیدن از مدل بینایی")
            ans = llm.chat_json(
                "You classify screenshots from a screen recording of a tutorial.",
                "Each image is a different screen. Which images show an AI chat app (ChatGPT, Claude, Gemini...) or a "
                "text document that the presenter is probably READING a script from, rather than demonstrating? "
                f"Images are numbered 0..{len(imgs) - 1} in order. Answer JSON: {{\"script_images\": [numbers]}}",
                images=imgs, max_tokens=300)
            for k in ans.get("script_images", []):
                if isinstance(k, int) and 0 <= k < len(idx):
                    chosen.add(idx[k])
        else:
            raise UserError("برای تشخیص خودکار، یک فریم نمونه از صفحه متن را انتخاب کنید یا گزینه «با هوش مصنوعی» را روشن کنید.")
        flagged = np.isin(labels, list(chosen))
    # flagged frames -> ranges (min 2 s, merge gaps < 2 s)
    ranges, start = [], None
    for i, f in enumerate(flagged):
        t = times[i]
        if f and start is None:
            start = t
        elif not f and start is not None:
            ranges.append([start, t])
            start = None
    if start is not None:
        ranges.append([start, times[-1] + step])
    merged = []
    for r in ranges:
        if merged and r[0] - merged[-1][1] < 2.0:
            merged[-1][1] = r[1]
        else:
            merged.append(r)
    merged = [{"id": _uid(), "s": round(a, 2), "e": round(min(dur, b), 2), "auto": True} for a, b in merged if b - a >= 2.0]
    lay = p["layout"]
    lay["face_ranges"] = [r for r in lay.get("face_ranges", []) if not r.get("auto")] + merged
    project.save(p, snapshot=True)
    return p


# ---------------------------------------------------------------- auto zoom (Screen Studio style)

def screen_activity(p: dict, job=None) -> dict:
    from . import activity, screen
    m = project.master(p)
    info = m["probe"]
    return activity.analyze(m["path"], info["duration"], info.get("width", 1920), info.get("height", 1080),
                            screen.taskbar_px(p, info.get("height", 1080)),
                            project.cache_dir(p["id"]) / f"activity_{m['id']}.json", job)


def auto_zoom(p: dict, job, max_per_min: float = 1.5, zoom: float = 2.0) -> dict:
    """Zoom where something on screen really changes (typing, a click result, a menu) - like Screen Studio.
    The moving cursor and playing videos never trigger a zoom."""
    from . import activity
    m = project.master(p)
    if m.get("role") == "face":
        return p
    act = screen_activity(p, job)
    removed = [(r["s"], r["e"]) for r in p.get("cuts", {}).get("removals", []) if r.get("enabled", True)]
    zones = sorted(act["zones"], key=lambda z: -z["score"])
    dur = m["probe"]["duration"]
    cap = max(1, int(round(dur / 60 * max_per_min)))
    chosen = []
    for z in zones:
        s, e = max(0.0, z["t0"] - 0.7), min(dur, max(z["t1"] + 0.9, z["t0"] + 2.6))
        e = min(e, s + 8.0)
        clash = [c for c in chosen if not (e <= c["s"] or s >= c["e"])]
        if clash:  # back-to-back actions: trim to touch the neighbour (the render pans directly between them)
            c = clash[0]
            if len(clash) > 1 or min(e, c["e"]) - max(s, c["s"]) > 1.5:
                continue
            if s < c["s"]:
                e = c["s"]
            else:
                s = c["e"]
            if e - s < 1.6:
                continue
        if any(a <= s and e <= b for a, b in removed):
            continue
        zz = activity.zoom_for(z, zoom)
        chosen.append({"id": _uid(), "s": round(s, 2), "e": round(e, 2), **zz, "auto": True, "enabled": True})
        if len(chosen) >= cap:
            break
    p["zooms"] = [z for z in p.get("zooms", []) if not z.get("auto")] + sorted(chosen, key=lambda z: z["s"])
    project.save(p, snapshot=True)
    return p


# ---------------------------------------------------------------- AI edit plan

EDIT_SYSTEM = """You are a senior video editor for YouTube tutorials. You receive the transcript of an already
cut video (times in seconds of the FINAL video) and must propose tasteful, professional edits.
Allowed actions:
- zoom: {"type":"zoom","start":s,"end":e,"x":0..1,"y":0..1,"scale":1.2..2.5,"reason":"..."} (zoom into the screen area)
- text: {"type":"text","start":s,"end":e,"text":"short on-screen title (max 6 words)","position":"top|bottom|center"}
- lower_third: {"type":"lower_third","start":s,"end":e,"text":"..."}
- image: {"type":"image","start":s,"end":e,"asset":"<asset id>","fullscreen":true|false}  (only provided assets)
- video: {"type":"video","start":s,"end":e,"asset":"<asset id>"} (b-roll, only provided assets)
- face: {"type":"face","start":s,"end":e} (show the presenter full screen, e.g. intro, emotional or important moments)
- cut: {"type":"cut","start":s,"end":e,"reason":"..."} (only for clearly useless content still left)
Rules: do not overload; at most ~3 actions per minute; on-screen text in the same language as the transcript
(Persian text in Persian; technical terms may stay Latin). Never overlap actions of the same type.
Return JSON: {"actions":[...], "summary":"one sentence in the transcript language"}"""


def ai_edit_plan(p: dict, job, instructions: str = "", use_vision: bool = True, apply: bool = True) -> dict:
    sents, tm = _output_sentences(p)
    if not sents:
        raise UserError("اول متن ویدیو استخراج شود (مرحله کات خودکار).")
    style = p.get("style_template") or {}
    assets = [{"id": a["id"], "name": a["name"], "kind": a["kind"]} for a in p.get("assets", []) if a["kind"] in ("image", "video")]
    lines = [f"[{s['os']:.1f}-{s['oe']:.1f}] {s['text']}" for s in sents]
    transcript = "\n".join(lines)
    if len(transcript) > 60000:
        transcript = transcript[:60000] + "\n..."
    user = (f"Video length: {tm.duration:.0f}s\nAvailable assets: {json.dumps(assets, ensure_ascii=False)}\n"
            f"Style template: {json.dumps(style.get('params', {}), ensure_ascii=False)}\n"
            f"User instructions: {instructions or '-'}\n\nTranscript:\n{transcript}")
    images = None
    llm = LLM()
    if use_vision and llm.caps.get("vision"):
        m = project.master(p)
        k = min(8, max(3, int(tm.duration // 60)))
        outs = [tm.duration * (i + 0.5) / k for i in range(k)]
        frames = graphics.sample_frames(m["path"], [tm.to_master(t) for t in outs], 512)
        import cv2
        images = []
        for fr in frames:
            if fr is not None:
                ok, buf = cv2.imencode(".jpg", fr, [cv2.IMWRITE_JPEG_QUALITY, 65])
                images.append(buf.tobytes())
        user += "\n\nAttached frames are sampled evenly at output times: " + ", ".join(f"{t:.0f}s" for t in outs)
    job.update(0.2, f"در حال فکر کردن ({llm.meta['name']})")
    try:
        plan = llm.chat_json(EDIT_SYSTEM, user, images, max_tokens=6000)
    except UserError:
        if images:
            plan = llm.chat_json(EDIT_SYSTEM, user, None, max_tokens=6000)
        else:
            raise
    actions = plan.get("actions", []) if isinstance(plan, dict) else []
    job.update(0.9, "اعمال پیشنهادها")
    applied = apply_plan(p, actions, tm) if apply else 0
    return {"actions": actions, "applied": applied, "summary": plan.get("summary", "") if isinstance(plan, dict) else "",
            "cost": llm.cost(), "usage": llm.usage}


def apply_plan(p: dict, actions: list[dict], tm: cutter.TimeMap) -> int:
    n = 0
    asset_ids = {a["id"] for a in p.get("assets", [])}
    for a in actions:
        try:
            s, e = float(a["start"]), float(a["end"])
        except Exception:
            continue
        if e <= s:
            continue
        ms, me = tm.to_master(s), tm.to_master(e)
        typ = a.get("type")
        base = {"id": _uid(), "s": round(ms, 3), "e": round(me, 3), "ai": True, "enabled": True}
        if typ == "zoom":
            p["zooms"].append(dict(base, x=float(a.get("x", 0.5)), y=float(a.get("y", 0.5)), z=float(a.get("scale", 1.6))))
        elif typ in ("text", "lower_third"):
            y = {"top": 0.12, "bottom": 0.8, "center": 0.5}.get(a.get("position", "top"), 0.12)
            p["overlays"].append(dict(base, type=typ, text=str(a.get("text", ""))[:80], y=y if typ == "text" else 0.84, x=0.5))
        elif typ in ("image", "video") and a.get("asset") in asset_ids:
            p["overlays"].append(dict(base, type=typ, asset=a["asset"], fullscreen=bool(a.get("fullscreen", typ == "video")), w=0.35))
        elif typ == "face":
            p["layout"]["face_ranges"].append({"id": base["id"], "s": base["s"], "e": base["e"], "ai": True})
        elif typ == "cut":
            p["cuts"]["removals"].append({"id": base["id"], "s": base["s"], "e": base["e"], "reason": "manual",
                                          "enabled": True, "text": a.get("reason", "AI")})
        else:
            continue
        n += 1
    project.save(p, snapshot=True)
    return n


# ---------------------------------------------------------------- subtitles: correction & translation

def correct_subtitles(p: dict, job, glossary: str = "") -> dict:
    cues = p.get("subtitles", {}).get("cues", [])
    if not cues:
        raise UserError("اول زیرنویس ساخته شود")
    llm = LLM()
    lang = p["subtitles"].get("language", "fa")
    sys = ("You proofread auto-generated subtitles. Fix recognition mistakes, spelling, punctuation and (for Persian) "
           "half-spaces (ZWNJ) and Arabic letters (use ی ک). Keep meaning and roughly the same words; never merge or "
           "split lines; keep technical terms/brand names in their correct Latin spelling. "
           f"Glossary of correct terms: {glossary or '-'}. Return JSON {{\"lines\": [\"...\"]}} with exactly the same count.")
    B = 40
    for i in range(0, len(cues), B):
        batch = cues[i:i + B]
        job.update(i / len(cues), f"اصلاح زیرنویس ({i}/{len(cues)})")
        res = llm.chat_json(sys, json.dumps({"language": lang, "lines": [c["text"] for c in batch]}, ensure_ascii=False))
        lines = res.get("lines", []) if isinstance(res, dict) else []
        if len(lines) == len(batch):
            for c, t in zip(batch, lines):
                t = normalize(str(t))
                if t and t != c["text"]:
                    c["text"] = t
                    c["edited"] = True
    project.save(p, snapshot=True)
    return {"cost": llm.cost()}


def translate_subtitles(p: dict, job, target: str) -> dict:
    cues = p.get("subtitles", {}).get("cues", [])
    if not cues:
        raise UserError("اول زیرنویس ساخته شود")
    llm = LLM()
    sys = (f"Translate subtitle lines into the language with code '{target}'. Natural, short, subtitle style. "
           "Keep technical terms as commonly used. Return JSON {\"lines\": [...]} with exactly the same count and order.")
    out = []
    B = 40
    for i in range(0, len(cues), B):
        batch = cues[i:i + B]
        job.update(i / len(cues), f"ترجمه ({i}/{len(cues)})")
        res = llm.chat_json(sys, json.dumps({"lines": [c["text"] for c in batch]}, ensure_ascii=False))
        lines = res.get("lines", []) if isinstance(res, dict) else []
        if len(lines) != len(batch):
            lines = [c["text"] for c in batch]
        for c, t in zip(batch, lines):
            out.append({"id": c["id"], "s": c["s"], "e": c["e"], "text": normalize(str(t)) if target == "fa" else str(t),
                        "words": [], "edited": True})
    p["subtitles"].setdefault("translations", {})[target] = out
    project.save(p)
    return {"count": len(out), "cost": llm.cost()}


# ---------------------------------------------------------------- YouTube metadata

def youtube_meta(p: dict, job, use_ai: bool = True) -> dict:
    sents, tm = _output_sentences(p)
    if not sents:
        raise UserError("متن ویدیو موجود نیست")
    chapters = []
    meta: dict = {}
    if use_ai:
        llm = LLM()
        lines = "\n".join(f"[{s['os']:.0f}] {s['text']}" for s in sents)[:60000]
        lang = (p.get("transcript") or {}).get("language", "fa")
        job.update(0.2, "نوشتن فصل‌ها و توضیحات")
        meta = llm.chat_json(
            "You are a YouTube SEO expert. Write in the transcript language.",
            f"Video duration {tm.duration:.0f}s, language {lang}. Create: chapters (first at 0, at least 3, at least 10s apart, "
            "short titles), 5 title options (catchy, max 70 chars), a description (2 short paragraphs + key points), "
            "15 tags and 3 hashtags. JSON: {\"chapters\":[{\"t\":seconds,\"title\":\"\"}],\"titles\":[],\"description\":\"\","
            f"\"tags\":[],\"hashtags\":[]}}\n\nTranscript (seconds):\n{lines}", max_tokens=3000)
        chapters = meta.get("chapters", [])
        meta["cost"] = llm.cost()
    if not chapters:
        n = max(3, min(12, int(tm.duration // 120)))
        step = tm.duration / n
        for k in range(n):
            t = k * step
            s = min(sents, key=lambda x: abs(x["os"] - t))
            chapters.append({"t": 0 if k == 0 else round(s["os"]), "title": " ".join(s["text"].split()[:6])})
    chapters = sorted(chapters, key=lambda c: c["t"])
    if chapters:
        chapters[0]["t"] = 0
    meta["chapters"] = chapters
    meta["chapters_text"] = "\n".join(f"{_fmt(c['t'])} {c['title']}" for c in chapters)
    p["youtube"] = meta
    project.save(p)
    return meta
