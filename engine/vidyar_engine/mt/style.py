"""Motion-graphics style from a reference video (a file, or a YouTube/Aparat link): colours, background, box style,
text colour and pace. With an AI that sees, frames are judged; without, colours and pace come from the pixels."""
from __future__ import annotations

import colorsys
import json
import logging
import re
from pathlib import Path

import numpy as np

from ..jobs import UserError
from . import plan as P

log = logging.getLogger("vidyar.mt.style")


def _hex(c) -> str:
    return "#%02X%02X%02X" % tuple(int(max(0, min(255, v))) for v in c[:3])


def _rgb(h: str):
    h = h.lstrip("#")
    return [int(h[i:i + 2], 16) for i in (0, 2, 4)]


def _lum(h: str) -> float:
    r, g, b = _rgb(h)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def _sat(h: str) -> float:
    r, g, b = [v / 255 for v in _rgb(h)]
    return colorsys.rgb_to_hsv(r, g, b)[1]


def local_file(src: str, job=None) -> str:
    if re.match(r"https?://", src or ""):
        from .. import style_ref

        class _J:   # style_ref.download expects a job with register_proc/update
            def __init__(self, j):
                self.j = j

            def register_proc(self, pr):
                if self.j is not None and hasattr(self.j, "register_proc"):
                    self.j.register_proc(pr)

            def update(self, *a, **k):
                if self.j is not None:
                    try:
                        self.j.update(None, a[1] if len(a) > 1 else None)
                    except Exception:
                        pass
        return str(style_ref.download(src, _J(job)))
    if not src or not Path(src).exists():
        raise UserError("ویدیوی نمونه‌ی سبک پیدا نشد.")
    return src


def pixels(path: str, job=None) -> dict:
    from ..ffmpeg_utils import probe
    from .. import style_ref
    dur = float(probe(path).get("duration") or 10)
    pal = style_ref._palette(path, dur)
    try:
        cuts, motion, _ = style_ref._shots(path, min(dur, 600), _Quiet())
        rate = len(cuts) / max(1.0, min(dur, 600)) * 60
    except Exception:
        rate, motion = 12.0, 0.05
    pace = "fast" if rate > 18 or motion > 0.09 else "slow" if rate < 7 else "medium"
    dark = sorted(pal, key=_lum)
    bright = sorted([c for c in pal if _lum(c) > 60], key=_sat, reverse=True) or ["#FFD400"]
    bg = dark[0] if pal else "#141020"
    light_bg = _lum(bg) > 150
    st = {"bg": bg, "glows": [bright[0], bright[1] if len(bright) > 1 else bright[0]], "primary": bright[0],
          "accent": bright[1] if len(bright) > 1 else "#E53935", "text": "#111111" if light_bg else "#FFFFFF",
          "card": dark[1] if len(dark) > 1 else "#1D1330", "box": "solid" if light_bg else "glass", "pace": pace, "palette": pal}
    return st


class _Quiet:
    def update(self, *a, **k):
        pass

    def register_proc(self, *a):
        pass


def vision(path: str, client) -> dict:
    from ..ffmpeg_utils import probe
    from ..graphics import sample_frames
    import cv2
    dur = float(probe(path).get("duration") or 10)
    frs = sample_frames(path, [dur * (i + 0.5) / 6 for i in range(6)], 640)
    imgs = []
    for f in frs:
        if f is None:
            continue
        ok, buf = cv2.imencode(".jpg", f, [cv2.IMWRITE_JPEG_QUALITY, 80])
        imgs.append(buf.tobytes())
    if not imgs:
        return {}
    res = client.chat_json("You describe the visual style of motion graphics precisely. Answer ONLY with JSON.",
                           "These frames are from a motion-graphics video whose style must be imitated. Describe it: "
                           "{\"bg\":\"#hex main background\",\"glows\":[\"#hex\",\"#hex\"] (accent light/gradient colours of the background),"
                           "\"primary\":\"#hex main highlight colour\",\"accent\":\"#hex second accent\",\"text\":\"#hex text colour\","
                           "\"card\":\"#hex card/box fill\",\"box\":\"glass|solid|outline\",\"pace\":\"fast|medium|slow\",\"notes\":\"short\"}",
                           images=imgs, max_tokens=600)
    out = {}
    if isinstance(res, dict):
        for k in ("bg", "primary", "accent", "text", "card"):
            if re.fullmatch(r"#[0-9A-Fa-f]{6}", str(res.get(k, ""))):
                out[k] = res[k].upper()
        gl = [g for g in res.get("glows") or [] if re.fullmatch(r"#[0-9A-Fa-f]{6}", str(g))]
        if gl:
            out["glows"] = (gl + gl)[:2]
        if res.get("box") in ("glass", "solid", "outline"):
            out["box"] = res["box"]
        if res.get("pace") in ("fast", "medium", "slow"):
            out["pace"] = res["pace"]
        out["notes"] = str(res.get("notes", ""))[:200]
    return out


def analyze(p: dict, source: str, client=None, job=None) -> dict:
    mt = P.ensure(p)
    cache = mt.setdefault("styles", {})
    if source in cache:
        return cache[source]
    path = local_file(source, job)
    st = pixels(path, job)
    if client is not None and getattr(client, "caps", {}).get("vision"):
        try:
            st.update(vision(path, client))
        except Exception as e:  # noqa: BLE001
            log.info("vision style failed: %s", e)
    st["source"] = source
    cache[source] = st
    return st
