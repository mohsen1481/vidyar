"""The visual checks of the manual edit (skill steps 5, 10 and 11), done by an AI that can see:

* zoom targets: the frame of the recording with a coordinate grid (drawgrid 48x54) and the sentence spoken there ->
  the box of the UI element he talks about -> centre and factor (1.5-2x, never decorative)
* control frames: title, every b-roll, insert edges, every zoom, cards, talk mode, vertical window, media overlays,
  outro states are rendered exactly as in the output and judged (overlap, cut off, unreadable, wrong text, empty,
  face not centred, wrong zoom); fixes are applied and the fixed frames are checked again (up to 2 rounds)
* lip sync: mouth movement of the face cam against the screen audio in several windows; a consistent offset is
  corrected in the sync
"""
from __future__ import annotations

import io
import json
import logging

import cv2
import numpy as np
from PIL import Image, ImageDraw

from .. import llm as llm_mod
from ..jobs import UserError
from . import plan as P
from . import work

log = logging.getLogger("vidyar.mt.visual")

SYS = """You check the picture of a Persian tutorial video edit (screen recording in a rounded window, small face frame
bottom-right, chapter pill top-right, info cards in the right column; intro/talk/outro with the presenter full-screen).
Be strict and concrete. Answer ONLY with JSON."""


def _jpg(img_rgb: np.ndarray, w: int = 960, q: int = 80) -> bytes:
    h = int(img_rgb.shape[0] * w / img_rgb.shape[1])
    im = cv2.resize(img_rgb, (w, h), interpolation=cv2.INTER_AREA)
    ok, buf = cv2.imencode(".jpg", cv2.cvtColor(im, cv2.COLOR_RGB2BGR), [cv2.IMWRITE_JPEG_QUALITY, q])
    return buf.tobytes()


def screen_frame(p: dict, t: float) -> np.ndarray:
    from .compose import Dec
    ao = (P.ensure(p)["plan"].get("aoff") or {}).get("screen", 0.0)
    d = Dec(work.screen_src(p)["path"], work.vpos(t, ao), 1, "scale=1920:1080", 1920, 1080)
    f = d.read().copy()
    d.close()
    return f


def grid(img: np.ndarray, rows: int) -> bytes:
    """960-px frame with a labelled grid every 96 px of the 1920-px picture (like drawgrid=w=48:h=54 at 960)."""
    im = Image.fromarray(cv2.resize(img[:rows], (960, int(rows / 2)), interpolation=cv2.INTER_AREA))
    d = ImageDraw.Draw(im, "RGBA")
    for x in range(0, 960, 48):
        d.line([(x, 0), (x, im.height)], fill=(255, 0, 255, 90), width=1)
        if x % 96 == 0:
            d.text((x + 2, 2), str(x * 2), fill=(255, 255, 0, 255))
    for y in range(0, im.height, 54):
        d.line([(0, y), (960, y)], fill=(255, 0, 255, 90), width=1)
        d.text((2, y + 2), str(y * 2), fill=(255, 255, 0, 255))
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=80)
    return buf.getvalue()


def _said(mt: dict, s: float, e: float) -> str:
    return " ".join(w["w"] for w in mt.get("words") or [] if s - 0.5 <= w["s"] <= e)[:300]


# ------------------------------------------------------------------ zooms

def refine_zooms(p: dict, client, job=None, only: list[str] | None = None) -> dict:
    mt = P.ensure(p)
    pl = mt["plan"]
    rows = int(pl.get("screen_rows") or 1032)
    zs = [z for z in pl["zooms"] if (only is None or z["id"] in only) and z.get("by") != "user"]
    moved, dropped = 0, 0
    for k in range(0, len(zs), 5):
        batch = zs[k:k + 5]
        if job is not None:
            job.update(k / max(1, len(zs)), "هوش مصنوعی مرکز زوم‌ها را روی تصویر پیدا می‌کند")
        imgs, lines = [], []
        for i, z in enumerate(batch):
            imgs.append(grid(screen_frame(p, (z["s"] + z["e"]) / 2), rows))
            lines.append(f"image {i + 1}: he says «{_said(mt, z['s'], z['e'])}»")
        user = ("Frames of the screen recording with a coordinate grid (numbers are pixels of the 1920-wide picture).\n" + "\n".join(lines) +
                "\nFor each image: which specific UI element / text is he talking about at that moment? Give its box in those pixels. "
                "If nothing specific is worth zooming into (he is just talking), say zoom=false.\n"
                "JSON: {\"items\":[{\"n\":1,\"zoom\":true,\"box\":[x0,y0,x1,y1],\"what\":\"short\"}]}")
        try:
            res = client.chat_json(SYS, user, images=imgs, max_tokens=1500)
        except UserError as e:
            log.warning("zoom check failed: %s", e)
            continue
        for it in (res.get("items") or []) if isinstance(res, dict) else []:
            try:
                n = int(it.get("n", 0)) - 1
            except Exception:
                continue
            if not 0 <= n < len(batch):
                continue
            z = batch[n]
            if it.get("zoom") is False:
                z["drop"] = True
                dropped += 1
                continue
            try:
                x0, y0, x1, y1 = [float(v) for v in it["box"]]
            except Exception:
                continue
            if not (0 <= x0 < x1 <= 1920 and 0 <= y0 < y1 <= 1080):
                continue
            bw, bh = max(80.0, x1 - x0), max(50.0, y1 - y0)
            f = float(np.clip(min(1920 * 0.55 / bw, rows * 0.55 / bh), 1.5, 2.0))
            z.update(cx=int((x0 + x1) / 2), cy=int(min(rows, (y0 + y1) / 2)), z=round(f, 2), what=str(it.get("what", ""))[:60], seen=True)
            moved += 1
    pl["zooms"] = [z for z in pl["zooms"] if not z.pop("drop", False)]
    return {"checked": len(zs), "placed": moved, "dropped": dropped}


# ------------------------------------------------------------------ control frames

def control_points(pl: dict, tl: P.TL) -> list[dict]:
    T = tl.s2t
    pts = []

    def add(t_src, what, kind, ref=None, t_out=None):
        t = T(t_src) if t_out is None else t_out
        if 0 <= t < tl.t_end:
            pts.append({"t": round(t, 3), "what": what, "kind": kind, "ref": ref})
    if pl.get("title1"):
        add(0, f"intro title «{pl['title1']}» / «{pl.get('title2', '')}» over the presenter", "title", t_out=2.5)
    for b in pl["broll"]:
        add((b["s"] + b["e"]) / 2, f"intro b-roll window with red label «{b.get('label', '')}»", "broll", b["id"])
    for z in pl["zooms"]:
        add(z["s"] + min(1.5, (z["e"] - z["s"]) / 2), f"zoom x{z['z']} on {z.get('what') or 'the element he talks about'}", "zoom", z["id"])
    for c in pl["cards"]:
        add(c["s"] + 1.0, f"right-column card «{c.get('title', '')} {c.get('value', '')} {c.get('sub', '')}»", "card", c["id"])
    for c in pl["tcards"]:
        add(c["s"] + 1.0, f"talk mode side card «{c.get('title', '')} {c.get('value', '')}»", "tcard", c["id"])
    for t in pl["talk"]:
        add(t["s"] + 1.0, "talk mode: presenter full-screen, face centred", "talk", t["id"])
    for m in pl.get("media") or []:
        add((m["s"] + m["e"]) / 2, f"user {m.get('kind', 'image')} shown ({m.get('mode', 'window')}) labelled «{m.get('label', '')}»", "media", m["id"])
    if pl.get("vert"):
        add(pl["vert"]["s"] + 1.5, "9:16 content in a centred vertical window", "vert")
    for k in tl.segs:
        if k["kind"] == "mg":
            pts.append({"t": round(k["timeline_at"] + 1.0, 3), "what": "uploaded motion-graphics video full-screen", "kind": "insert", "ref": None})
    o = pl["outro"]
    if pl.get("out_src"):
        add(o["sub"] + 0.4, "outro: presenter full-screen, Like / SUBSCRIBED / Bell row in the lower part", "outro")
        add(o["comment"] + 0.8, "outro: yellow comment pill", "outro")
    return pts[:40]


def apply_fix(pl: dict, pt: dict, it: dict, tried: set | None = None) -> bool:
    """Apply one fix; the same kind of fix is never applied twice to one item (no flip-flopping between rounds)."""
    kind, ref, prob = pt["kind"], pt.get("ref"), str(it.get("problem", ""))
    if tried is not None:
        key = (kind, ref, prob)
        if key in tried:
            return False
        tried.add(key)
    fix = it.get("fix") if isinstance(it.get("fix"), dict) else {}

    def find(lst):
        return next((x for x in pl.get(lst) or [] if x["id"] == ref), None)
    if fix.get("text"):   # corrected spelling read from the screen
        t = str(fix["text"])[:60]
        if kind == "title":
            pl["title1"] = t
            return True
        for lst, key in (("cards", "value"), ("tcards", "value"), ("broll", "label"), ("media", "label")):
            x = find(lst)
            if x:
                x[fix.get("field") if fix.get("field") in ("title", "value", "sub", "label") else key] = t
                return True
    if kind == "zoom":
        z = find("zooms")
        if z and prob in ("zoom_wrong", "cut_off", "unreadable"):
            if fix.get("box"):
                try:
                    x0, y0, x1, y1 = [float(v) for v in fix["box"]]
                    z.update(cx=int((x0 + x1) / 2), cy=int((y0 + y1) / 2))
                    return True
                except Exception:
                    pass
            z["recheck"] = True
            return True
    if kind == "card" and prob in ("overlap", "cut_off"):
        c = find("cards")
        if c:
            c["y"] = 330 if c.get("y", 120) == 120 else 120
            return True
    if kind in ("broll", "media") and prob in ("empty", "black", "unreadable"):
        x = find(kind if kind == "media" else "broll")
        if x:
            if kind == "broll":
                x["src"] = round(float(x.get("src", 0)) + 3.0, 2)
            else:
                x["mode"] = "full" if x.get("mode") != "full" else "window"
            return True
    if kind == "title" and prob in ("cut_off", "unreadable") and pl.get("title1"):
        w = pl["title1"].split()
        if len(w) > 3:
            pl["title1"] = " ".join(w[:3])
            return True
    return False


def review_frames(p: dict, client, job=None, rounds: int = 2) -> dict:
    from .compose import Comp
    mt = P.ensure(p)
    pl = mt["plan"]
    found, fixed, notes = 0, 0, []
    todo = None
    tried: set = set()
    for rnd in range(rounds):
        comp = Comp(p, 540, still=True)
        pts = control_points(pl, comp.tl)
        if todo is not None:
            pts = [x for x in pts if (x["kind"], x.get("ref")) in todo]
        if not pts:
            break
        todo = set()
        changed = False
        for k in range(0, len(pts), 6):
            batch = pts[k:k + 6]
            if job is not None:
                job.update((rnd + k / max(1, len(pts))) / rounds, f"هوش مصنوعی فریم‌های کنترلی را نگاه می‌کند (دور {rnd + 1})")
            imgs = [_jpg(comp.render_single(int(round(x["t"] * P.FPS)))) for x in batch]
            lines = "\n".join(f"image {i + 1}: should show {x['what']}" for i, x in enumerate(batch))
            user = (lines + "\nFor each image: is it correct? Problems: overlap (elements cover each other or the face), cut_off (text or "
                    "element cut by the frame edge), unreadable, wrong_text (spelling of a product/site name differs from what the "
                    "screen shows - give the correct spelling), empty (black/blank window), face_not_centred, zoom_wrong (the zoom does "
                    "not show what he talks about - give the box of the right element in 1920x1080 px if visible).\n"
                    "JSON: {\"items\":[{\"n\":1,\"ok\":true,\"problem\":\"\",\"note\":\"\",\"fix\":{\"text\":\"\",\"field\":\"\",\"box\":[]}}]}")
            try:
                res = client.chat_json(SYS, user, images=imgs, max_tokens=2000)
            except UserError as e:
                log.warning("frame review failed: %s", e)
                continue
            for it in (res.get("items") or []) if isinstance(res, dict) else []:
                try:
                    n = int(it.get("n", 0)) - 1
                except Exception:
                    continue
                if not 0 <= n < len(batch) or it.get("ok", True):
                    continue
                found += 1
                pt = batch[n]
                if apply_fix(pl, pt, it, tried):
                    fixed += 1
                    changed = True
                    todo.add((pt["kind"], pt.get("ref")))
                else:
                    notes.append({"t": pt["t"], "what": pt["what"], "problem": it.get("problem"), "note": str(it.get("note", ""))[:120]})
        rz = [z["id"] for z in pl["zooms"] if z.pop("recheck", False)]
        if rz:
            refine_zooms(p, client, None, rz)
        if not changed:
            break
    return {"problems": found, "fixed": fixed, "left": notes[:20]}


# ------------------------------------------------------------------ lip sync

def lipsync(p: dict, job=None, windows: int = 8, win: float = 10.0) -> dict:
    """Mouth movement vs screen audio; returns the median lag (s, picture late > 0) when it is consistent."""
    from ..avsync import FPS as AFPS, _audio_series, lag_estimate
    from ..graphics import stream_frames
    mt = P.ensure(p)
    pl = mt["plan"]
    f = work.face_src(p)
    if not f:
        return {"ok": False, "reason": "no_face"}
    from .sync import facetrack
    tr = facetrack(p)
    x, sr = work.read_wav(work.a16(p))
    xf = x.astype(np.float32) / 32768.0
    words = mt.get("words") or []
    if words:   # stretches of continuous speech
        runs, cur = [], [words[0]]
        for w in words[1:]:
            if w["s"] - cur[-1]["e"] < 0.4:
                cur.append(w)
            else:
                runs.append((cur[0]["s"], cur[-1]["e"]))
                cur = [w]
        runs.append((cur[0]["s"], cur[-1]["e"]))
        cand = sorted([r for r in runs if r[1] - r[0] > 4], key=lambda r: -(r[1] - r[0]))[:windows]
    else:
        dur = len(xf) / sr
        cand = [(t, t + win) for t in np.linspace(5, max(6, dur - win - 5), windows)]
    W, H = 320, 180
    lags = []
    for k, (a, b) in enumerate(sorted(cand)):
        d = min(win, b - a + 0.5)
        ft = a + P.dsync(pl, a)
        near = min(tr, key=lambda r: abs(r[0] - ft))
        cx, cy, fw = near[1] / 1920, near[2] / 1080, near[3] / 1920
        fh = fw * 16 / 9
        mx, my, mw, mh = cx * W, (cy + 0.27 * fh) * H, max(8, 0.55 * fh * H), max(6, 0.3 * fh * H)
        x0, x1, y0, y1 = int(max(0, mx - mw / 2)), int(min(W, mx + mw / 2)), int(max(0, my - mh / 2)), int(min(H, my + mh / 2))
        if x1 - x0 < 4 or y1 - y0 < 3:
            continue
        prev, mou = None, []
        for _, fr in stream_frames(f["path"], AFPS, W, H, gray=True, start=max(0.0, work.vpos(ft, (pl.get("aoff") or {}).get("face", 0.0))), duration=d):
            g = fr.astype(np.float32)
            mou.append(0.0 if prev is None else float(np.abs(g - prev)[y0:y1, x0:x1].mean() - 0.6 * np.abs(g - prev).mean()))
            prev = g
        L, c = lag_estimate(_audio_series(xf, sr, a, d), np.array(mou, np.float32))
        if c > 0.18:
            lags.append((round(a, 1), round(L / AFPS, 3), round(c, 2)))
        if job is not None:
            job.update((k + 1) / len(cand), "بررسی هماهنگی لب و صدا")
    if len(lags) < 3:
        return {"ok": False, "reason": "not_enough", "windows": lags}
    v = np.array([l for _, l, _ in lags])
    med, mad = float(np.median(v)), float(np.median(np.abs(v - np.median(v))))
    return {"ok": True, "lag": round(med, 3), "spread": round(mad, 3), "windows": lags}


def fix_lipsync(p: dict, job=None, tol: float = 0.045) -> dict:
    r = lipsync(p, job)
    pl = P.ensure(p)["plan"]
    if r.get("ok") and abs(r["lag"]) >= tol and r["spread"] < 0.06 and pl.get("dsync"):
        # picture consistently early/late against the sound (camera audio/video offset): shift the face picture
        for d in pl["dsync"]:
            d[1] = round(d[1] + r["lag"], 4)
        r["fixed"] = r["lag"]
    return r


def can_see() -> bool:
    c = llm_mod.configured()
    return bool(c.get("ok") and c.get("caps", {}).get("vision"))
