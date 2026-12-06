"""Animated outro overlay: Like / Subscribe / Bell buttons clicked by a mouse cursor, the bell rings
(OpenCV rotation) and a bell sound is placed exactly on the click (adelay in the final mix).

Uses the user's own icons (brand kit) when provided, otherwise simple built-in drawings.
"""
from __future__ import annotations

import math
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageDraw

from . import textrender as tr


def _load_icon(path: str, size: int) -> Image.Image | None:
    if path and Path(path).exists():
        im = Image.open(path).convert("RGBA")
        k = size / max(im.width, im.height)
        return im.resize((max(1, int(im.width * k)), max(1, int(im.height * k))), Image.LANCZOS)
    return None


def _draw_bell(size: int, color: str = "#FFFFFF") -> Image.Image:
    s = size * 4
    im = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    c = tr.rgba(color)
    d.pieslice([s * 0.18, s * 0.12, s * 0.82, s * 0.86], 180, 360, fill=c)
    d.polygon([(s * 0.18, s * 0.49), (s * 0.82, s * 0.49), (s * 0.92, s * 0.74), (s * 0.08, s * 0.74)], fill=c)
    d.rectangle([s * 0.18, s * 0.45, s * 0.82, s * 0.6], fill=c)
    d.ellipse([s * 0.40, s * 0.76, s * 0.60, s * 0.94], fill=c)
    d.ellipse([s * 0.45, s * 0.04, s * 0.55, s * 0.16], fill=c)
    return im.resize((size, size), Image.LANCZOS)


def _draw_cursor(size: int) -> Image.Image:
    s = size * 4
    im = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    pts = [(s * 0.1, s * 0.05), (s * 0.1, s * 0.85), (s * 0.32, s * 0.65), (s * 0.48, s * 0.98), (s * 0.62, s * 0.92),
           (s * 0.46, s * 0.6), (s * 0.75, s * 0.6)]
    d.polygon(pts, fill=(255, 255, 255, 255), outline=(0, 0, 0, 255), width=int(s * 0.035))
    return im.resize((size, size), Image.LANCZOS)


def _to_np(im: Image.Image) -> np.ndarray:
    return np.array(im, dtype=np.uint8)


def _paste(canvas: np.ndarray, icon: np.ndarray, cx: float, cy: float, scale: float = 1.0, angle: float = 0.0,
           alpha: float = 1.0, pivot_top: bool = False) -> None:
    """Alpha-composite an RGBA icon (rotated/scaled with OpenCV) centred at (cx, cy)."""
    if scale <= 0.01 or alpha <= 0.01:
        return
    h, w = icon.shape[:2]
    pad = int(max(w, h) * 0.6)
    big = np.zeros((h + 2 * pad, w + 2 * pad, 4), np.uint8)
    big[pad:pad + h, pad:pad + w] = icon
    center = (pad + w / 2, pad + (h * 0.08 if pivot_top else h / 2))
    M = cv2.getRotationMatrix2D(center, angle, scale)
    rot = cv2.warpAffine(big, M, (big.shape[1], big.shape[0]), flags=cv2.INTER_LINEAR, borderValue=(0, 0, 0, 0))
    x0 = int(cx - big.shape[1] / 2)
    y0 = int(cy - big.shape[0] / 2)
    H, W = canvas.shape[:2]
    xa, ya = max(0, x0), max(0, y0)
    xb, yb = min(W, x0 + big.shape[1]), min(H, y0 + big.shape[0])
    if xb <= xa or yb <= ya:
        return
    src = rot[ya - y0:yb - y0, xa - x0:xb - x0].astype(np.float32)
    dst = canvas[ya:yb, xa:xb].astype(np.float32)
    sa = src[..., 3:4] / 255.0 * alpha
    da = dst[..., 3:4] / 255.0
    oa = sa + da * (1 - sa)
    rgb = (src[..., :3] * sa + dst[..., :3] * da * (1 - sa)) / np.maximum(oa, 1e-6)
    canvas[ya:yb, xa:xb, :3] = rgb.astype(np.uint8)
    canvas[ya:yb, xa:xb, 3:4] = (oa * 255).astype(np.uint8)


def _ease(u: float) -> float:
    u = min(1.0, max(0.0, u))
    return u * u * (3 - 2 * u)


def _pop(t: float, t0: float, d: float = 0.35) -> float:
    """0 -> 1.15 -> 1 scale animation starting at t0."""
    if t < t0:
        return 0.0
    u = (t - t0) / d
    if u >= 1:
        return 1.0
    return 1.15 * math.sin(u * math.pi / 2) if u < 0.7 else 1.15 - 0.15 * (u - 0.7) / 0.3


def build(W: int, H: int, fps: float, duration: float, brand: dict, out_dir: Path, lang_fa: bool = True,
          times: dict | None = None) -> dict:
    """Render the overlay as a PNG sequence. Returns {pattern, fps, frames, y, band_h, bell_at}."""
    out_dir.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("o_*.png"):
        old.unlink(missing_ok=True)
    scale = H / 1080 if W >= H else W / 1080
    band_h = int(300 * scale)
    # below the chin (chest area), never over the face
    y_band = int(H * 0.80) - band_h // 2 if W >= H else int(H * 0.72) - band_h // 2
    icon_sz = int(130 * scale)
    colors = brand.get("colors", {})
    like = _load_icon(brand.get("like_icon", ""), icon_sz)
    if like is None:
        like = tr.pill("لایک" if lang_fa else "Like", bg="#FFFFFF", color="#1A1033", size=int(54 * scale), shadow=False)
    sub_on = tr.pill(brand.get("subscribe_text") or ("سابسکرایب" if lang_fa else "Subscribe"), bg="#E53935", color="#FFFFFF",
                     size=int(58 * scale), shadow=False)
    sub_done = tr.pill(brand.get("subscribed_text") or ("سابسکرایب شدید" if lang_fa else "Subscribed"),
                       bg="#5F5A6E", color="#FFFFFF", size=int(58 * scale), shadow=False)
    bell = _load_icon(brand.get("bell_icon", ""), icon_sz) or _draw_bell(icon_sz, colors.get("primary", "#FFD400"))
    cursor = _load_icon(brand.get("cursor_icon", ""), int(70 * scale)) or _draw_cursor(int(70 * scale))
    like_n, subon_n, subdone_n, bell_n, cur_n = map(_to_np, (like, sub_on, sub_done, bell, cursor))
    gap = int(60 * scale)
    widths = [like.width, max(sub_on.width, sub_done.width), bell.width]
    total = sum(widths) + 2 * gap
    x0 = (W - total) / 2
    cy = band_h / 2
    # visual order is right-to-left for Persian: like (right) -> subscribe -> bell (left)
    centers = []
    x = x0
    for w_ in widths:
        centers.append(x + w_ / 2)
        x += w_ + gap
    if lang_fa:
        centers = centers[::-1]
    c_like, c_sub, c_bell = centers
    t_like, t_sub, t_bell = 0.9, 1.9, 2.9
    if times:  # follow the speaker: icons react when "like / subscribe / bell" are said
        t_like = max(0.6, min(duration - 2.5, float(times.get("like", t_like))))
        t_sub = max(t_like + 0.7, min(duration - 1.8, float(times.get("sub", t_like + 1.0))))
        t_bell = max(t_sub + 0.7, min(duration - 1.2, float(times.get("bell", t_sub + 1.0))))
    frames = int(math.ceil(duration * fps))
    path_pts = [(W * 0.85, band_h * 1.2, max(0.0, t_like - 0.9)), (c_like, cy, t_like), (c_sub, cy, t_sub), (c_bell, cy, t_bell),
                (c_bell + 40 * scale, cy + 60 * scale, t_bell + 0.6)]
    for i in range(frames):
        t = i / fps
        canvas = np.zeros((band_h, W, 4), np.uint8)
        fade = 1.0 if t < duration - 0.45 else max(0.0, (duration - t) / 0.45)
        appear = _pop(t, max(0.15, t_like - 0.7))
        like_click = 1.0 - 0.18 * max(0.0, 1 - abs(t - t_like) / 0.12) if t >= t_like - 0.12 else 1.0
        _paste(canvas, like_n, c_like, cy, appear * like_click, alpha=fade)
        _paste(canvas, subdone_n if t >= t_sub else subon_n, c_sub, cy, _pop(t, max(0.25, t_like - 0.6)) * (1.0 - 0.12 * max(0.0, 1 - abs(t - t_sub) / 0.12)), alpha=fade)
        ang = 0.0
        if t >= t_bell:
            u = t - t_bell
            ang = 24 * math.exp(-u * 2.6) * math.sin(u * 2 * math.pi * 3.2)
        _paste(canvas, bell_n, c_bell, cy, _pop(t, max(0.35, t_like - 0.5)), angle=ang, alpha=fade, pivot_top=True)
        # cursor path
        for k in range(len(path_pts) - 1):
            ax, ay, at = path_pts[k]
            bx, by, bt = path_pts[k + 1]
            if t < path_pts[0][2]:
                break
            if at <= t <= bt or (k == len(path_pts) - 2 and t > bt):
                u = _ease((t - at) / max(1e-3, bt - at - 0.15))
                px, py = ax + (bx - ax) * u, ay + (by - ay) * u
                press = 0.85 if any(abs(t - tc) < 0.1 for tc in (t_like, t_sub, t_bell)) else 1.0
                ch = cursor.height
                _paste(canvas, cur_n, px + cursor.width * 0.35, py + ch * 0.45, press, alpha=fade * (1 if t > 0.3 else t / 0.3))
                break
        Image.fromarray(canvas, "RGBA").save(out_dir / f"o_{i:05d}.png", compress_level=1)
    return {"pattern": str(out_dir / "o_%05d.png"), "fps": fps, "frames": frames, "y": y_band, "band_h": band_h,
            "bell_at": t_bell}
