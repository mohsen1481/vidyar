"""Screen-recording presentation: Windows taskbar detection/crop and the rounded window on the brand background."""
from __future__ import annotations

import logging
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

from . import graphics, textrender

log = logging.getLogger("vidyar.screen")


def detect_taskbar(src: str, duration: float, width: int, height: int, samples: int = 10) -> dict:
    """Find a static horizontal band at the bottom of the recording (Windows taskbar / dock).

    Taskbar rows barely change over time (low temporal std) while the content above changes, and there is a
    strong horizontal edge at the band's top. Returns {"px": rows to crop in source pixels, "confidence": 0..1}.
    """
    if not width or not height or duration <= 0:
        return {"px": 0, "confidence": 0.0}
    times = [duration * (i + 0.5) / samples for i in range(samples)]
    W = 480
    frames = [f for f in graphics.sample_frames(src, times, W, gray=True) if f is not None]
    if len(frames) < 3:
        return {"px": 0, "confidence": 0.0}
    st = np.stack(frames).astype(np.float32)          # N x h x w
    h = st.shape[1]
    row_mean = st.mean(axis=0).mean(axis=1)            # h
    row_tstd = st.std(axis=0).mean(axis=1)             # temporal change per row
    content_std = float(np.median(row_tstd[int(h * 0.2):int(h * 0.8)]) + 1e-3)
    edge = np.abs(np.diff(st, axis=1)).mean(axis=(0, 2))  # h-1, horizontal edge strength between rows
    lo, hi = int(h * 0.88), int(h * 0.985)
    best, best_score = 0, 0.0
    for r in range(lo, hi):
        below = row_tstd[r + 1:]
        if len(below) < 3:
            continue
        static = float(np.mean(below))
        band_uniform = float(np.std(row_mean[r + 1:]))
        score = edge[r] / (1.0 + static) * (1.0 if static < max(2.0, content_std * 0.5) else 0.2) * (1.0 if band_uniform < 40 else 0.5)
        if score > best_score:
            best, best_score = r, score
    if not best:
        return {"px": 0, "confidence": 0.0}
    band = h - (best + 1)
    conf = float(min(1.0, best_score / 12.0))
    px = int(round(band * height / h))
    if conf < 0.35 or px < height * 0.02 or px > height * 0.1:
        return {"px": 0, "confidence": round(conf, 2), "candidate": px}
    px = int(np.ceil(px / 2.0) * 2) + 2  # a little extra so no line of the taskbar remains
    return {"px": px, "confidence": round(conf, 2)}


def taskbar_px(p: dict, src_h: int) -> int:
    sc = p.get("screen") or {}
    v = sc.get("taskbar", "auto")
    if v in ("off", 0, "0", None, ""):
        return 0
    if v == "auto":
        return int((sc.get("taskbar_auto") or {}).get("px", 0) or 0)
    try:
        return max(0, min(int(src_h * 0.15), int(v)))
    except Exception:
        return 0


def background(W: int, H: int, colors: dict, path: Path) -> Path:
    """Brand background: dark diagonal gradient with two soft glows and a vignette."""
    bg = textrender.rgba(colors.get("bg", "#24103F"))[:3]
    acc = textrender.rgba(colors.get("primary", "#FFD400"))[:3]
    yy, xx = np.mgrid[0:H, 0:W].astype(np.float32)
    t = (xx / W * 0.6 + yy / H * 0.4)
    base = np.array(bg, np.float32)
    dark = base * 0.45
    img = dark[None, None, :] * t[..., None] + base[None, None, :] * (1 - t[..., None])
    for cx, cy, rad, col, a in ((0.15, 0.1, 0.55, (140, 80, 255), 0.22), (0.9, 0.95, 0.5, acc, 0.07)):
        d = np.sqrt(((xx / W - cx) * W / H) ** 2 + (yy / H - cy) ** 2)
        g = np.clip(1 - d / rad, 0, 1) ** 2 * a
        img = img * (1 - g[..., None]) + np.array(col, np.float32)[None, None, :] * g[..., None]
    v = np.sqrt(((xx / W - 0.5) * 1.2) ** 2 + ((yy / H - 0.5) * 1.2) ** 2)
    img *= (1 - np.clip(v - 0.35, 0, 1) * 0.5)[..., None]
    out = Image.fromarray(np.clip(img, 0, 255).astype(np.uint8), "RGB")
    path.parent.mkdir(parents=True, exist_ok=True)
    out.save(path)
    return path


def window_box(W: int, H: int, content_w: int, content_h: int, margin: float) -> tuple[int, int, int, int]:
    """Largest box with the content's aspect ratio inside the canvas minus margins. Returns (x, y, w, h)."""
    mx, my = int(W * margin), int(H * margin * 16 / 9 * 0.9)
    aw, ah = W - 2 * mx, H - 2 * my
    ar = content_w / max(1, content_h)
    if aw / ah > ar:
        h = ah
        w = int(h * ar)
    else:
        w = aw
        h = int(w / ar)
    w, h = w // 2 * 2, h // 2 * 2
    return (W - w) // 2 // 2 * 2, (H - h) // 2 // 2 * 2, w, h


def window_assets(w: int, h: int, radius: int, work: Path) -> dict:
    return textrender.frame_assets(w, h, radius, work, "screenwin", border=0, shadow_blur=max(10, int(radius * 0.9)),
                                   shadow_opacity=0.6)


def preview_frame(src: str, t: float, W: int, H: int, crop_px: int, src_h: int, colors: dict, margin: float,
                  radius: int, out: Path) -> Path:
    """Still image of the styled screen (for the settings preview)."""
    fr = graphics.sample_frames(src, [t], 1280)[0]
    bgp = background(W, H, colors, out.with_name("bg_prev.png"))
    canvas = Image.open(bgp).convert("RGBA")
    if fr is not None:
        import cv2
        rgb = cv2.cvtColor(fr, cv2.COLOR_BGR2RGB)
        hh = rgb.shape[0]
        cut = int(round(crop_px * hh / max(1, src_h)))
        if cut:
            rgb = rgb[: hh - cut]
        im = Image.fromarray(rgb)
        x, y, w, h = window_box(W, H, im.width, im.height, margin)
        im = im.resize((w, h), Image.LANCZOS).convert("RGBA")
        mask = Image.new("L", (w, h), 0)
        ImageDraw.Draw(mask).rounded_rectangle([0, 0, w - 1, h - 1], radius=radius, fill=255)
        sh = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
        sm = Image.new("L", canvas.size, 0)
        sm.paste(mask.point(lambda v: int(v * 0.6)), (x, y + radius // 3))
        sh.putalpha(sm.filter(ImageFilter.GaussianBlur(radius)))
        canvas.alpha_composite(sh)
        im.putalpha(mask)
        canvas.alpha_composite(im, (x, y))
    canvas.convert("RGB").save(out, quality=88)
    return out
