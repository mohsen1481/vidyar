"""Step 4 - attractive edit: fills the plan the way the skill's step 9 does (intro titles + b-roll windows with red
labels, talk ranges with side cards, chapter pills, zooms only where a specific UI element matters, right-column
info cards, the vertical window for 9:16 content, full-screen inserts of the uploaded MG video, outro word times).

With an AI (text; vision if available) every decision is made from the transcript, the screen activity and contact
sheets of the recording, then validated and snapped to word times. Without an AI, rules fill the same plan.
"""
from __future__ import annotations

import io
import json
import logging
import math
import re

import numpy as np

from .. import config, llm as llm_mod, project
from ..jobs import UserError
from ..persian import compare_key
from . import plan as P
from . import work

log = logging.getLogger("vidyar.mt.enhance")

CLOSING = re.compile(r"(لا[یئي][کكدگ]|سابس|ساب‌?سکرا|زنگول|زنبول|خدا ?حافظ|خدا ?نگه|ممنون که|مرسی که|تا ویدیوی? بعد|ویدیوی بعدی|"
                     r"subscribe|bye|see you)", re.I)
LIKE_W = re.compile(r"(لا[یئي][کكدگ]|like)", re.I)
SUB_W = re.compile(r"(سابس|ساب|عضو|بفرست|subscribe)", re.I)
BELL_W = re.compile(r"(زنگ|زنبول|نوتیف|اعلان|bell)", re.I)
COMMENT_W = re.compile(r"(نظر|کامنت|comment)", re.I)
WATCH_W = re.compile(r"(تماشا|ببینیم|بریم ببینیم|نگاه کنیم|نتیجه رو ببین|ویدیو رو ببین)")
NUM_CARD = re.compile(r"([0-9۰-۹][0-9۰-۹,٬.٫]*\s*(?:دلار|تومان|تومن|اعتبار|کردیت|ثانیه|دقیقه|ساعت|برابر|درصد|٪|%|میلیون|هزار|توکن|\$))")

SYS = """You are the editor of a Persian YouTube channel with software/AI tutorials (screen recording + a small face
frame). You plan the visual edit exactly in the channel's house style and return JSON that an app executes:
- intro: the presenter full-screen with a big Lalezar title (title1, yellow) and subtitle (title2, white); while he
  previews results, b-roll windows show parts of the recording (the most impressive results shown later) with a short
  red label each
- main part: the screen in a rounded window, small face frame bottom-right, a chapter pill (yellow dot) top-right for
  each section, zooms ONLY where a specific UI element/text matters (never decorative), small info cards in the right
  column for facts he says (model name, credits, time, cost, price)
- talk mode: when he only explains (or reads his script from a ChatGPT tab / document, which must not be shown) the
  face is full-screen with side cards
- outro: face full-screen, Like/Subscribe/Bell pop on his closing words
All on-screen text in Persian (product names may stay Latin, spelled as officially written, checked against the
screen - never trust the speech recogniser's spelling), short. Answer ONLY with JSON."""


# ------------------------------------------------------------------ material

def sentences(mt: dict, tl: P.TL) -> list[dict]:
    words = [w for w in mt.get("words") or [] if tl.kept((w["s"] + w["e"]) / 2)]
    out, cur = [], []
    for k, w in enumerate(words):
        cur.append(w)
        nxt = words[k + 1] if k + 1 < len(words) else None
        if nxt is None or nxt["s"] - w["e"] > 0.5 or w["w"].endswith((".", "؟", "?", "!")) or len(cur) >= 22:
            out.append({"i": len(out), "s": cur[0]["s"], "e": cur[-1]["e"], "text": " ".join(x["w"] for x in cur), "words": cur})
            cur = []
    return out


def activity(p: dict, job=None) -> dict:
    try:
        from .. import activity as act, pipeline, screen
        m = work.screen_src(p)
        pipeline.ensure_taskbar(p)
        tb = screen.taskbar_px(p, m["probe"].get("height", 1080))
        return act.analyze(m["path"], m["probe"]["duration"], m["probe"].get("width", 1920), m["probe"].get("height", 1080), tb,
                           project.cache_dir(p["id"]) / f"activity_{m['id']}.json", job)
    except Exception as e:  # noqa: BLE001
        log.info("activity unavailable: %s", e)
        return {"zones": [], "playback": [], "events": []}


def contact_sheets(src: str, t0: float, t1: float, every: float = 15.0, per: int = 20) -> list[tuple[bytes, list[float]]]:
    """Contact sheets of the recording (5x4 tiles with their times), like the skill's fps=1/15 tile=5x4."""
    from PIL import Image, ImageDraw

    from ..graphics import sample_frames
    times = list(np.arange(t0 + 1, t1, every))[:per * 6]
    out = []
    for k in range(0, len(times), per):
        ts = times[k:k + per]
        frs = sample_frames(src, ts, 384)
        if not frs:
            continue
        h = frs[0].shape[0]
        sheet = Image.new("RGB", (384 * 5, h * 4), (0, 0, 0))
        d = ImageDraw.Draw(sheet)
        for j, (t, fr) in enumerate(zip(ts, frs)):
            x, y = (j % 5) * 384, (j // 5) * h
            sheet.paste(Image.fromarray(fr[:, :, ::-1] if fr.ndim == 3 else fr), (x, y))
            d.rectangle([x, y, x + 70, y + 18], fill=(0, 0, 0))
            d.text((x + 4, y + 3), f"{t:.0f}s", fill=(255, 255, 0))
        buf = io.BytesIO()
        sheet.save(buf, "JPEG", quality=78)
        out.append((buf.getvalue(), ts))
    return out


def mg_asset(p: dict) -> tuple[str, float]:
    srcs = {s["path"] for s in p["sources"]}
    for a in p.get("assets", []):
        if a.get("kind") == "video" and a["path"] not in srcs:
            from ..ffmpeg_utils import probe
            try:
                return a["path"], float(probe(a["path"]).get("duration") or 0)
            except Exception:
                continue
    return "", 0.0


# ------------------------------------------------------------------ rules

def _word_at(sents, rx, t_from: float, t_to: float = 1e9):
    for s in sents:
        for w in s["words"]:
            if t_from <= w["s"] <= t_to and rx.search(w["w"]):
                return w
    return None


def rule_outro(pl: dict, sents: list[dict]) -> None:
    end = pl["end"]
    words = [w for s in sents for w in s["words"]]
    lo = pl["start"] + (end - pl["start"]) * 0.6
    k = next((i for i, w in enumerate(words) if w["s"] >= lo and CLOSING.search(w["w"])), None)
    if k is not None:   # the closing clause starts at the last real pause before the first closing word
        j = k
        while j > 0 and k - j < 10 and words[j]["s"] - words[j - 1]["e"] < 0.4:
            j -= 1
        out_src = words[j]["s"] - 0.1
    elif sents:
        cs = sents[-1] if sents[-1]["e"] - sents[-1]["s"] < 12 else None
        out_src = (cs["s"] - 0.1) if cs else max(pl["start"], end - 5.0)
    else:
        out_src = max(pl["start"], end - 5.0)
    pl["out_src"] = round(out_src, 3)
    like = _word_at(sents, LIKE_W, out_src)
    t_like = like["s"] if like else out_src + 0.8
    sub = _word_at(sents, SUB_W, t_like + 0.2)
    t_sub = sub["s"] if sub else t_like + 1.2
    bell = _word_at(sents, BELL_W, t_sub + 0.2)
    t_bell = bell["s"] if bell else t_sub + 1.2
    com = _word_at(sents, COMMENT_W, t_bell)
    t_com = com["s"] if com else t_bell + 0.6
    pl["outro"].update({"like": round(t_like, 3), "sub": round(t_sub, 3), "bell": round(t_bell, 3), "comment": round(t_com, 3)})


def rule_intro_end(pl: dict, sents: list[dict], act: dict) -> None:
    dur = pl["end"] - pl["start"]
    target = pl["start"] + max(8.0, min(25.0, dur * 0.08))
    first_ui = min([z["t0"] for z in act.get("zones", [])] + [1e9])
    s = next((s for s in sents if s["e"] >= min(target, first_ui - 0.5)), sents[-1] if sents else None)
    pl["intro_end"] = round((s["e"] + 0.2) if s else pl["start"], 3)


def rule_titles(p: dict, pl: dict, sents: list[dict]) -> None:
    from .directives import content_notes, is_instruction
    notes = content_notes(p.get("notes") or "").strip()
    first = notes.split(" . ")[0].strip() if notes else ""
    if first and is_instruction(first):
        first = ""
    if first and len(first) <= 40 and not pl.get("title1"):
        pl["title1"] = first
    if not pl.get("title1") and notes:   # the topic as the presenter spelled it in his notes, if he says it in the intro
        from ..director import callout_candidates, find_phrase_words
        iw = [w for s in sents if s["s"] <= pl["intro_end"] for w in s["words"]]
        hits = []
        for c in callout_candidates(notes, []):
            if len(compare_key(c).replace(" ", "")) >= 5:
                wi, sc = find_phrase_words(iw, c)
                if wi >= 0 and sc >= 0.58:
                    hits.append((iw[wi]["s"], -len(c), c))
        if hits:   # the topic is what he names first ("today I want to talk about X")
            pl["title1"] = min(hits)[2]
    names = list(dict.fromkeys(re.findall(r"[A-Za-z][A-Za-z0-9.\-+]{2,}", " ".join([notes] + [s["text"] for s in sents[:12]]))))
    if not pl.get("title2") and names:
        pl["title2"] = " • ".join(names[:2])


def rule_broll(p: dict, pl: dict, act: dict, tl: P.TL) -> None:
    """Intro b-roll: the results that play later in the recording, each in a window with a red label."""
    from ..director import note_label
    from .directives import content_notes
    notes = content_notes(p.get("notes") or "")
    t_a = tl.t2s(tl.s2t(pl["start"]) + 7.0)          # after the title (shown in the first ~6.8 s)
    t_b = pl["intro_end"] - 0.3
    if t_b - t_a < 3.0:
        return
    words = P.ensure(p).get("words") or []
    pbs = [pb for pb in act.get("playback", []) if pb["t0"] > pl["intro_end"] and pb["t1"] - pb["t0"] >= 2.0]
    clips = []
    for pb in pbs:
        n = max(1, int((pb["t1"] - pb["t0"]) // 5))
        for q in range(n):
            a = pb["t0"] + q * (pb["t1"] - pb["t0"]) / n + 0.3
            txt = " ".join(w["w"] for w in words if a - 2.5 <= w["s"] <= a + 4)
            x0, y0, x1, y1 = pb["box"]
            crop = [int(x0 * 1920), int(y0 * 1080), int((x1 - x0) * 1920), int((y1 - y0) * 1080)]
            kind = "vert" if crop[3] > crop[2] * 1.2 else "scr"
            clips.append({"src": round(a, 2), "crop": crop, "kind": kind, "label": note_label(notes, txt)})
    if not clips:
        return
    span = t_b - t_a
    n = min(len(clips), max(1, int(span // 4.5)))
    each = span / n
    pl["broll"] = []
    for k in range(n):
        c = clips[k]
        pl["broll"].append({"id": P.uid(), "s": round(t_a + k * each, 3), "e": round(t_a + (k + 1) * each - 0.05, 3), **c})


def rule_zooms(pl: dict, act: dict, sents: list[dict]) -> None:
    out = []
    for z in sorted(act.get("zones", []), key=lambda z: z["t0"]):
        x0, y0, x1, y1 = z["box"]
        bw, bh = max(0.06, x1 - x0), max(0.05, y1 - y0)
        f = float(np.clip(1.0 / min(1.0, max(0.5, bw / 0.5, bh / 0.45)), 1.5, 2.0))
        s = z["t0"] - 0.4
        e = z["t1"] + 0.6
        sen = next((x for x in sents if x["s"] <= e <= x["e"] + 0.3), None)
        if sen:
            e = min(sen["e"] + 0.3, z["t1"] + 2.5, s + 15)
        e = max(e, s + 2.2)
        if out and s < out[-1]["e"] + 0.3:
            if s - out[-1]["s"] < 1.2:
                continue
            out[-1]["e"] = round(s - 0.3, 3)
        out.append({"id": P.uid(), "s": round(s, 3), "e": round(e, 3), "cx": int((x0 + x1) / 2 * 1920),
                    "cy": int(min(1032, (y0 + y1) / 2 * 1080)), "z": round(f, 2)})
    pl["zooms"] = [z for z in out if z["e"] - z["s"] >= 1.6]


def rule_cards(pl: dict, sents: list[dict]) -> None:
    cards, last = [], -99.0
    for s in sents:
        if s["s"] < pl["intro_end"] or s["s"] >= pl["out_src"]:
            continue
        m = NUM_CARD.search(s["text"])
        if not m or s["s"] - last < 20:
            continue
        val = m.group(1).strip()
        cards.append({"id": P.uid(), "s": round(s["s"], 3), "e": round(min(s["e"] + 2.0, s["s"] + 8), 3), "y": 120,
                      "title": "", "value": val, "sub": "", "color": "YEL"})
        last = s["s"]
    pl["cards"] = cards


def rule_inserts(pl: dict, sents: list[dict], act: dict) -> None:
    pl["inserts"] = []
    if not pl.get("mg_file") or not pl.get("mg_dur"):
        return
    hit = next((s for s in sents if s["s"] > pl["intro_end"] and WATCH_W.search(s["text"])), None)
    at = (hit["e"] + 0.1) if hit else pl["intro_end"]
    pl["inserts"].append({"id": P.uid(), "at": round(at, 3)})
    # the in-browser playback right after it is replaced by the insert
    pb = next((pb for pb in act.get("playback", []) if at - 0.5 <= pb["t0"] <= at + 4), None)
    if pb:
        pl["cuts"].append({"id": P.uid(), "s": round(at, 3), "e": round(pb["t1"] + 0.2, 3), "reason": "insert", "text": "",
                           "enabled": True, "by": "rule", "why": "پخش داخل مرورگر با ویدیوی آپلودشده جایگزین شد"})
        pl["protect"] = [x for x in pl["protect"] if not (x["s"] < pb["t1"] and x["e"] > pb["t0"])]


def rule_vert(pl: dict, act: dict) -> None:
    for pb in act.get("playback", []):
        x0, y0, x1, y1 = pb["box"]
        w, h = (x1 - x0) * 1920, (y1 - y0) * 1080
        if h > w * 1.3 and pb["t1"] - pb["t0"] >= 4 and pb["t0"] > pl["intro_end"]:
            pl["vert"] = {"s": round(pb["t0"] - 0.5, 3), "e": round(pb["t1"] + 0.5, 3),
                          "crop": [int(x0 * 1920), 0, int(w) // 2 * 2, min(1040, int(y1 * 1080)) // 2 * 2]}
            return
    pl["vert"] = None


def rule_talk(pl: dict, act: dict, sents: list[dict]) -> None:
    """Long explanations over an unchanging screen: full-screen face (the skill's TALK)."""
    ev = sorted([e["t"] for e in act.get("events", [])] + [pb["t0"] for pb in act.get("playback", [])] + [pb["t1"] for pb in act.get("playback", [])])
    talk = []
    for s in sents:
        if s["s"] < pl["intro_end"] + 2 or s["e"] > pl["out_src"] - 2:
            continue
        if talk and s["s"] - talk[-1]["e"] < 0.8 and not any(talk[-1]["e"] - 1 <= t <= s["e"] + 1 for t in ev):
            talk[-1]["e"] = s["e"] + 0.3
            continue
        if not any(s["s"] - 2 <= t <= s["e"] + 2 for t in ev):
            talk.append({"id": P.uid(), "s": round(s["s"] - 0.1, 3), "e": round(s["e"] + 0.3, 3)})
    pl["talk"] = [t for t in talk if t["e"] - t["s"] >= 15.0]


# ------------------------------------------------------------------ AI

def _t(s: dict, k: str):
    try:
        return float(s.get(k))
    except Exception:
        return None


def ai_plan(p: dict, pl: dict, sents: list[dict], act: dict, client, job) -> dict:
    lines = "\n".join(f"[{s['s']:.1f}-{s['e']:.1f}] {s['text']}" for s in sents)
    if len(lines) > 60000:
        lines = "\n".join(f"[{s['s']:.1f}-{s['e']:.1f}] {' '.join(s['text'].split()[:14])}" for s in sents)
    zones = [{"t": round(z["t0"], 1), "until": round(z["t1"], 1), "x": int((z["box"][0] + z["box"][2]) * 960),
              "y": int((z["box"][1] + z["box"][3]) * 540)} for z in act.get("zones", [])][:200]
    pbs = [{"t0": round(pb["t0"], 1), "t1": round(pb["t1"], 1), "box_px": [int(pb["box"][0] * 1920), int(pb["box"][1] * 1080),
            int((pb["box"][2] - pb["box"][0]) * 1920), int((pb["box"][3] - pb["box"][1]) * 1080)]} for pb in act.get("playback", [])]
    user = (f"Video: {pl['start']:.1f}-{pl['end']:.1f} s of the recording (times below are recording seconds, cuts already "
            f"removed). Notes from the presenter: {p.get('notes') or '-'}\n"
            f"Uploaded motion-graphics video to insert full-screen: {'yes, ' + str(round(pl['mg_dur'], 1)) + ' s' if pl.get('mg_file') else 'none'}\n"
            f"User images/videos to show over the edit, with what they show: {json.dumps([{'id': m['id'], 'kind': m.get('kind'), 'note': m.get('note', ''), 'dur': round(float(m.get('dur') or 0), 1)} for m in P.ensure(p).get('pool') or []], ensure_ascii=False)}\n"
            f"Screen activity zones (lasting UI changes, x/y on 1920x1080): {json.dumps(zones)}\n"
            f"Playback on screen (results/videos playing): {json.dumps(pbs)}\n\n"
            "Return JSON:\n{\"intro_end\":sec, \"title1\":\"\", \"title2\":\"\", "
            "\"broll\":[{\"s\":sec,\"e\":sec,\"kind\":\"scr|vert|mg\",\"src\":recording_sec_to_show,\"crop\":[x,y,w,h],\"label\":\"\"}] (intro only, "
            "4-7 s each), \"talk\":[{\"s\":sec,\"e\":sec}] (explaining only / reading his script from ChatGPT or a doc), "
            "\"chapters\":[{\"s\":sec,\"e\":sec,\"text\":\"\"}], \"zooms\":[{\"s\":sec,\"e\":sec,\"cx\":px,\"cy\":px,\"z\":1.5-2.0}] (cx,cy on "
            "1920x1032), \"cards\":[{\"s\":sec,\"e\":sec,\"y\":120|330,\"title\":\"\",\"value\":\"\",\"sub\":\"\",\"color\":\"YEL|RED|GRN\"}], "
            "\"tcards\":[{\"s\":sec,\"e\":sec,\"side\":\"L|R\",\"title\":\"\",\"value\":\"\",\"sub\":\"\",\"color\":\"YEL|RED|GRN\"}] (only "
            "inside talk ranges), \"vert\":{\"s\":sec,\"e\":sec,\"crop\":[x,y,w,h]} or null, \"inserts\":[sec] (where he says let's "
            "watch the video, only if an uploaded video exists), \"sample_pill\":{\"text\":\"\",\"s\":sec} or null, \"out_src\":sec, "
            "\"outro\":{\"like\":sec,\"sub\":sec,\"bell\":sec,\"comment\":sec}, \"media\":[{\"id\":\"\",\"s\":sec,\"e\":sec,\"mode\":\"window|full\",\"label\":\"short red label\"}] (each user image/video exactly where he talks about it), \"names\":[product/site names exactly as written on screen]}\nUse Persian digits in Persian cards.\n\nTranscript:\n" + lines)
    images = []
    if client.caps.get("vision"):
        job.update(0.3, "هوش مصنوعی صفحه را نگاه می‌کند")
        for img, ts in contact_sheets(work.screen_src(p)["path"], pl["start"], pl["end"])[:4]:
            images.append(img)
        if images:
            user += ("\n\nAttached: contact sheets of the screen recording (5x4 frames every 15 s, each labelled with its recording "
                     "second). Use them to place zooms/crops, read product names and to find where he reads his script.")
    job.update(0.45, "هوش مصنوعی ادیت را برنامه‌ریزی می‌کند")
    res = client.chat_json(SYS, user, images=images or None, max_tokens=8000)
    return res if isinstance(res, dict) else {}


def apply_ai(pl: dict, raw: dict, sents: list[dict]) -> None:
    lo, hi = pl["start"], pl["end"]

    def rng(x, min_len=0.8):
        s, e = _t(x, "s"), _t(x, "e")
        if s is None or e is None:
            return None
        s, e = max(lo, s), min(hi, e)
        return (round(s, 3), round(e, 3)) if e - s >= min_len else None
    if _t(raw, "intro_end"):
        pl["intro_end"] = round(min(hi, max(lo, _t(raw, "intro_end"))), 3)
    for k in ("title1", "title2"):
        if str(raw.get(k) or "").strip():
            pl[k] = str(raw[k]).strip()[:60]
    if isinstance(raw.get("broll"), list):
        out = []
        for b in raw["broll"][:6]:
            r = rng(b, 2.0)
            if not r or r[1] > pl["intro_end"] + 0.5:
                continue
            kind = b.get("kind") if b.get("kind") in ("scr", "vert", "mg") else "scr"
            if kind == "mg" and not pl.get("mg_file"):
                continue
            crop = b.get("crop") if isinstance(b.get("crop"), list) and len(b["crop"]) == 4 else [0, 0, 1920, 1032]
            x, y, w, h = [int(max(0, v)) for v in crop]
            w, h = max(64, min(1920 - x, w)), max(64, min(1080 - y, h))
            out.append({"id": P.uid(), "s": r[0], "e": r[1], "kind": kind, "src": float(_t(b, "src") or 0), "crop": [x, y, w, h],
                        "label": str(b.get("label") or "")[:40]})
        pl["broll"] = out
    for key, extra in (("talk", ()), ("chapters", ("text",))):
        if isinstance(raw.get(key), list):
            out = []
            for x in raw[key]:
                r = rng(x, 3.0 if key == "talk" else 2.0)
                if r:
                    it = {"id": P.uid(), "s": r[0], "e": r[1]}
                    for f in extra:
                        it[f] = str(x.get(f) or "")[:48]
                    if key != "chapters" or it["text"]:
                        out.append(it)
            pl[key] = out
    if isinstance(raw.get("zooms"), list):
        out = []
        for z in raw["zooms"]:
            r = rng(z, 1.6)
            try:
                cx, cy, f = float(z["cx"]), float(z["cy"]), float(z.get("z", 1.7))
            except Exception:
                continue
            if r:
                out.append({"id": P.uid(), "s": r[0], "e": r[1], "cx": int(min(1920, max(0, cx))), "cy": int(min(1032, max(0, cy))),
                            "z": round(min(2.0, max(1.5, f)), 2)})
        if out or not pl.get("zooms"):
            pl["zooms"] = out
    for key in ("cards", "tcards"):
        if isinstance(raw.get(key), list):
            out = []
            for c in raw[key][:40]:
                r = rng(c, 1.5)
                if not r or not str(c.get("value") or "").strip():
                    continue
                it = {"id": P.uid(), "s": r[0], "e": r[1], "title": str(c.get("title") or "")[:30], "value": str(c["value"])[:24],
                      "sub": str(c.get("sub") or "")[:36], "color": c.get("color") if c.get("color") in ("YEL", "RED", "GRN", "PUR", "WHT") else "YEL"}
                if key == "cards":
                    it["y"] = 330 if c.get("y") == 330 else 120
                else:
                    it["side"] = "L" if c.get("side") == "L" else "R"
                    it["w"] = 420
                out.append(it)
            pl[key] = out
    v = raw.get("vert")
    if isinstance(v, dict) and rng(v, 3.0) and isinstance(v.get("crop"), list) and len(v["crop"]) == 4:
        r = rng(v, 3.0)
        x, y, w, h = [int(max(0, q)) for q in v["crop"]]
        pl["vert"] = {"s": r[0], "e": r[1], "crop": [x, y, max(64, min(1920 - x, w)) // 2 * 2, max(64, min(1040 - y, h)) // 2 * 2]}
    elif v is None and "vert" in raw:
        pl["vert"] = None
    if pl.get("mg_file") and isinstance(raw.get("inserts"), list):
        pl["inserts"] = [{"id": P.uid(), "at": round(float(t), 3)} for t in raw["inserts"] if _t({"t": t}, "t") and lo <= float(t) <= hi][:3]
    sp = raw.get("sample_pill")
    if isinstance(sp, dict) and str(sp.get("text") or "").strip() and _t(sp, "s"):
        pl["sample_pill"] = {"text": str(sp["text"])[:30], "s": round(float(sp["s"]), 3)}
    if _t(raw, "out_src"):
        pl["out_src"] = round(min(hi, max(pl["intro_end"], _t(raw, "out_src"))), 3)
    if isinstance(raw.get("media"), list) and raw["media"]:
        pool = {m["id"]: m for m in raw.get("_pool") or []}
        keep = [m for m in pl.get("media") or [] if m.get("by") == "user"]
        ids = {m["id"] for m in keep}
        for m in raw["media"]:
            src = pool.get(str(m.get("id")))
            r = rng(m, 1.0)
            if src and r and src["id"] not in ids:
                keep.append({"id": src["id"], "s": r[0], "e": r[1], "path": src["path"], "kind": src.get("kind", "image"), "note": src.get("note", ""),
                             "label": str(m.get("label") or "")[:40], "mode": "full" if m.get("mode") == "full" else "window", "src": 0.0})
                ids.add(src["id"])
        pl["media"] = sorted(keep, key=lambda x: x["s"])
    o = raw.get("outro") if isinstance(raw.get("outro"), dict) else {}
    for k in ("like", "sub", "bell", "comment"):
        if _t(o, k) and pl["out_src"] - 0.5 <= _t(o, k) <= hi + 1:
            pl["outro"][k] = round(_t(o, k), 3)


def rule_media(p: dict, pl: dict, sents: list[dict]) -> None:
    """User images/videos from the pool: shown where the presenter talks about what their description says."""
    from ..director import callout_candidates, find_phrase_words
    mt = P.ensure(p)
    mine = {m["id"]: m for m in pl.get("media") or [] if m.get("by") == "user"}
    words = [w for s in sents for w in s["words"]]
    out, used = list(mine.values()), []
    for it in mt.get("pool") or []:
        if it["id"] in mine:
            continue
        t, best = None, 0.0
        toks = [x for x in re.split(r"[\s،,.؛:«»\"]+", it.get("note", "")) if x]
        grams = [" ".join(toks[i:i + n]) for n in (4, 3) for i in range(max(0, len(toks) - n + 1))]
        for c in ([it.get("note", "")] if len(toks) <= 6 else []) + grams + callout_candidates(it.get("note", ""), []):
            if len(compare_key(c).replace(" ", "")) < 4:
                continue
            wi, sc = find_phrase_words(words, c)
            eff = sc + 0.05 * (len(c.split()) - 1)   # a longer matching phrase is more certain (and starts the topic)
            if wi >= 0 and eff > best and sc >= 0.58 and all(abs(words[wi]["s"] - u) > 3 for u in used):
                t, best = words[wi]["s"], eff
        if t is None:
            continue
        dur = float(it.get("dur") or 0) if it.get("kind") == "video" else 0.0
        sen = next((s for s in sents if s["s"] - 0.1 <= t <= s["e"] + 0.1), None)
        e = t + (min(dur, 12.0) if dur else max(3.5, min(7.0, (sen["e"] - t + 1.0) if sen else 5.0)))
        used.append(t)
        out.append({"id": it["id"], "s": round(t - 0.1, 3), "e": round(min(pl["end"], e), 3), "path": it["path"], "kind": it.get("kind", "image"),
                    "note": it.get("note", ""), "label": it.get("label") or "", "mode": "window", "src": 0.0})
    pl["media"] = sorted(out, key=lambda m: m["s"])


def sanitize(pl: dict) -> None:
    """House rules that always hold: no zoom/card in intro, talk, outro, vertical window or MG insert ranges; ranges in
    order and inside the video; outro times increasing."""
    bad = [(pl["start"], pl["intro_end"]), (pl["out_src"], pl["end"] + 5)] + [(t["s"], t["e"]) for t in pl["talk"]] + \
        [(g["s"], g["e"]) for g in pl.get("mg_segs") or []]
    pl["talk"] = [t for t in pl["talk"] if not any(t["s"] < g["e"] and t["e"] > g["s"] for g in pl.get("mg_segs") or [])]
    pl["broll"] = [b for b in pl["broll"] if not any(b["s"] < g["e"] and b["e"] > g["s"] for g in pl.get("mg_segs") or [])]
    if pl.get("vert"):
        bad.append((pl["vert"]["s"], pl["vert"]["e"]))
    pl["zooms"] = [z for z in pl["zooms"] if not any(z["s"] < b and z["e"] > a for a, b in bad)]
    pl["cards"] = [c for c in pl["cards"] if not any(c["s"] < b and c["e"] > a for a, b in bad)]
    pl["tcards"] = [c for c in pl["tcards"] if any(t["s"] - 0.5 <= c["s"] and c["e"] <= t["e"] + 0.5 for t in pl["talk"])]
    for m in pl.get("media") or []:   # never over the outro
        if m.get("by") != "user" and m["e"] > pl["out_src"] > m["s"]:
            m["e"] = round(pl["out_src"] - 0.1, 3)
    pl["media"] = [m for m in pl.get("media") or [] if m["e"] - m["s"] >= 0.8]
    for k in P.LISTS:
        pl[k] = sorted(pl.get(k) or [], key=lambda x: x.get("s", x.get("at", 0)))
    o = pl["outro"]
    o["like"] = max(o["like"], pl["out_src"] + 0.3)
    o["sub"] = max(o["sub"], o["like"] + 0.6)
    o["bell"] = max(o["bell"], o["sub"] + 0.6)
    o["comment"] = max(o["comment"], o["bell"] + 0.3)


def run_step(p: dict, job, opts: dict | None = None) -> dict:
    opts = opts or {}
    mt = P.ensure(p)
    pl = mt["plan"]
    tl = P.TL(P.build_segments(pl, mt["sil"]))
    sents = sentences(mt, tl)
    if not sents:
        raise UserError("متنی برای برنامه‌ریزی پیدا نشد؛ اول مرحله‌ی کات را اجرا کنید.")
    job.update(0.02, "تحلیل فعالیت صفحه")
    act = activity(p, job.sub(0.02, 0.25))
    if not (pl.get("mg_file") and pl.get("mg_dur") and __import__("os").path.exists(pl["mg_file"])):
        pl["mg_file"], pl["mg_dur"] = mg_asset(p)
    # items the user made or edited himself (by=user) survive a re-run; everything automatic is planned again
    mine = {k: [x for x in pl.get(k) or [] if x.get("by") == "user"] for k in ("talk", "broll", "chapters", "zooms", "cards", "tcards")}
    mine_media = [x for x in pl.get("media") or [] if x.get("by") == "user"]
    locked = pl.get("locked") or {}
    if not locked.get("titles"):
        pl["title1"] = pl["title2"] = ""
    # rules first (the AI may override every field; anything it leaves out stays sensible)
    pl["cuts"] = [c for c in pl["cuts"] if c.get("reason") != "insert"]
    rule_outro(pl, sents)
    rule_intro_end(pl, sents, act)
    rule_titles(p, pl, sents)
    rule_vert(pl, act)
    pl["inserts"] = [x for x in pl.get("inserts") or [] if x.get("by") == "user"]
    tl = P.TL(P.build_segments(pl, mt["sil"]))
    rule_broll(p, pl, act, tl)
    rule_zooms(pl, act, sents)
    rule_talk(pl, act, sents)
    rule_cards(pl, sents)
    pl["chapters"], pl["tcards"] = [], []
    pl["sample_pill"] = {"text": "نمونه ویدیو", "s": round(pl["inserts"][0]["at"] - 3.5, 3)} if pl["inserts"] else {"text": "", "s": 0.0}
    engine = "rules"
    engine_notes: dict = {}
    conf = llm_mod.configured()
    if conf.get("ok") and opts.get("use_ai", True):
        try:
            client = llm_mod.LLM()
            raw = ai_plan(p, pl, sents, act, client, job.sub(0.25, 0.85))
            raw["_pool"] = mt.get("pool") or []
            apply_ai(pl, raw, sents)
            if client.caps.get("vision") and pl["zooms"]:   # zoom centres read from the real frame with a grid
                from .visual import refine_zooms
                vz = refine_zooms(p, client, job.sub(0.85, 0.97))
                engine_notes["zooms"] = vz
            engine = f"{conf['provider']}:{conf['model']}"
            if pl.get("mg_file") and pl["inserts"] and not raw.get("sample_pill"):
                pl["sample_pill"] = {"text": "نمونه ویدیو", "s": round(pl["inserts"][0]["at"] - 3.5, 3)}
        except Exception as e:  # noqa: BLE001
            log.warning("AI plan failed, rules kept: %s", e)
            engine = f"rules (AI error: {str(e)[:120]})"
    for k, items in mine.items():
        ids = {x["id"] for x in pl[k]}
        pl[k] += [x for x in items if x["id"] not in ids]
    pl["media"] = mine_media + [m for m in pl.get("media") or [] if m.get("by") != "user"]
    # the notes, understood: files shown where he talks about them, motion graphics where he asked for them
    from . import directives
    job.update(0.97, "اجرای دستورهای توضیحات")
    try:
        directives.apply(p, sents, job, use_ai=opts.get("use_ai", True))
    except Exception as e:  # noqa: BLE001
        log.warning("notes could not be applied: %s", e)
        pl["directives"] = [{"text": "", "action": "none", "done": False, "what": f"خطا در اجرای توضیحات: {str(e)[:120]}"}]
    sanitize(pl)
    rep = {"engine": engine, "intro_end": pl["intro_end"], "out_src": pl["out_src"], "title": pl["title1"],
           "broll": len(pl["broll"]), "talk": len(pl["talk"]), "chapters": len(pl["chapters"]), "zooms": len(pl["zooms"]),
           "cards": len(pl["cards"]) + len(pl["tcards"]), "vert": bool(pl.get("vert")), "inserts": len(pl["inserts"]),
           "media": len(pl.get("media") or []), "media_pool": len(mt.get("pool") or []), "mg_segs": len(pl.get("mg_segs") or []),
           "directives": pl.get("directives") or [], **engine_notes}
    mt["steps"]["enhance"] = {"report": rep}
    return rep
