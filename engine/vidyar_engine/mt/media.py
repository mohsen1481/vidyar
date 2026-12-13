"""User images / videos shown over the edit (placed by the enhance step from their description, or by hand)."""
from __future__ import annotations

from pathlib import Path

import cv2
import numpy as np

from . import plan as P

IMG = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif"}


def add_to_pool(p: dict, items: list) -> None:
    from ..ffmpeg_utils import probe
    mt = P.ensure(p)
    have = {x["path"] for x in mt["pool"]}
    for it in items:
        it = it if isinstance(it, dict) else {"path": str(it)}
        path = it.get("path") or ""
        if not path or path in have or not Path(path).exists():
            continue
        kind = "image" if Path(path).suffix.lower() in IMG else "video"
        dur = 0.0
        if kind == "video":
            try:
                dur = float(probe(path).get("duration") or 0)
            except Exception:
                dur = 0.0
        mt["pool"].append({"id": P.uid(), "path": path, "kind": kind, "dur": round(dur, 2), "note": str(it.get("note") or "")[:400],
                           "label": str(it.get("label") or "")[:40]})
        have.add(path)


def fit(img: np.ndarray, w: int, h: int, zoom: float = 1.0) -> np.ndarray:
    """Letterbox into w x h over a blurred, darkened copy (no stretching); zoom > 1 = slow push-in."""
    ih, iw = img.shape[:2]
    k = min(w / iw, h / ih) * zoom
    nw, nh = max(2, int(iw * k)), max(2, int(ih * k))
    fg = cv2.resize(img, (nw, nh), interpolation=cv2.INTER_AREA if k < 1 else cv2.INTER_CUBIC)
    kb = max(w / iw, h / ih)
    bg = cv2.resize(img, (max(2, int(iw * kb)), max(2, int(ih * kb))), interpolation=cv2.INTER_AREA)
    y0, x0 = (bg.shape[0] - h) // 2, (bg.shape[1] - w) // 2
    bg = bg[y0:y0 + h, x0:x0 + w]
    bg = (cv2.GaussianBlur(cv2.resize(bg, (w // 8, h // 8)), (0, 0), 3))
    bg = (cv2.resize(bg, (w, h)) * 0.45).astype(np.uint8)
    x, y = (w - nw) // 2, (h - nh) // 2
    sx0, sy0 = max(0, -x), max(0, -y)
    dx0, dy0 = max(0, x), max(0, y)
    cw, ch = min(nw - sx0, w - dx0), min(nh - sy0, h - dy0)
    bg[dy0:dy0 + ch, dx0:dx0 + cw] = fg[sy0:sy0 + ch, sx0:sx0 + cw]
    return bg


_IMG_CACHE: dict = {}


def image(path: str) -> np.ndarray | None:
    if path not in _IMG_CACHE:
        im = cv2.imread(path, cv2.IMREAD_COLOR)
        if len(_IMG_CACHE) > 24:
            _IMG_CACHE.clear()
        _IMG_CACHE[path] = cv2.cvtColor(im, cv2.COLOR_BGR2RGB) if im is not None else None
    return _IMG_CACHE[path]
