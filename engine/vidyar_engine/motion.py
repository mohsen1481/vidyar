"""Motion graphics drawn entirely in code (Pillow + NumPy + OpenCV), encoded with FFmpeg. No video generators.

Design system
  * living background: drifting soft light blobs over the brand gradient, perspective grid, depth particles, vignette
  * kinetic typography: every word appears exactly when it is spoken (word timings), key words get a marker sweep
  * frosted-glass cards (real blur of what is behind them), pills, outline boxes, self-drawing rings and lines
  * every scene has staggered entrances, a gentle drift, and an exit; scene changes get an accent wipe

Scene types the AI director may use (data):
  title     {title, subtitle?, icon?}
  words     {phrases: [text, ...] (1-3), highlight?: [word, ...]}     key phrases in different boxes, synced to speech
  keyword   {text, sub?}
  bullets   {title?, items: [text | {text, icon}] 2-4}
  checklist {title?, items: [text, ...] 2-5}
  cards     {items: [{title, icon, text?}] 2-4}
  compare   {right: {title, items}, left: {title, items}}
  stat      {value, label}
  bars      {title?, items: [{label, value}] 2-5}
  flow      {steps: [text, ...] 2-4}
  icon      {icon, label}
  timeline  {items: [text, ...] 2-5}
  quote     {text, by?}
  tool      {name, tagline?, icon?}
  example   {source_s, label?}   a clip of the screen recording shown in a browser-style window
Plus transparent "callouts" over the presenter: important words in varied boxes beside the face.
"""
from __future__ import annotations

import logging
import math
import re
import subprocess
from functools import lru_cache
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

from . import textrender as tr
from .config import assets_dir
from .ffmpeg_utils import ffmpeg_path, popen_kwargs
from .persian import compare_key, is_persian

log = logging.getLogger("vidyar.motion")

SCENE_TYPES = ["title", "words", "keyword", "bullets", "checklist", "cards", "compare", "stat", "bars", "flow", "icon",
               "timeline", "quote", "tool", "example"]

ICONS = [
    "smart_toy", "psychology", "auto_awesome", "bolt", "rocket_launch", "speed", "memory", "developer_board", "code",
    "terminal", "data_object", "hub", "dataset", "model_training", "insights", "analytics", "trending_up", "science",
    "biotech", "public", "language", "translate", "chat", "forum", "question_answer", "record_voice_over", "mic",
    "headphones", "music_note", "image", "photo_camera", "movie", "videocam", "brush", "palette", "draw", "edit",
    "sports_esports", "videogame_asset", "extension", "build", "settings", "tune", "search", "travel_explore",
    "lightbulb", "school", "menu_book", "description", "article", "folder", "cloud", "storage", "lock", "security",
    "verified", "check_circle", "cancel", "warning", "error", "info", "help", "star", "favorite", "thumb_up",
    "workspace_premium", "emoji_events", "paid", "attach_money", "shopping_cart", "schedule", "timer", "event",
    "calendar_month", "rocket", "flight", "explore", "map", "place", "home", "apartment", "groups", "person",
    "face", "visibility", "compare_arrows", "swap_horiz", "sync", "autorenew", "download", "upload", "link", "share",
    "smartphone", "computer", "laptop", "desktop_windows", "keyboard", "mouse", "touch_app", "layers", "view_in_ar",
    "dark_mode", "light_mode", "nights_stay", "blur_on", "grain", "filter_drama", "local_fire_department", "eco",
    "pets", "restaurant", "fitness_center", "sports_soccer", "directions_car", "electric_bolt", "battery_charging_full",
    "bar_chart", "pie_chart", "timeline", "account_tree", "schema", "integration_instructions", "api", "token",
]


# ------------------------------------------------------------------ icons

@lru_cache(maxsize=1)
def _codepoints() -> dict:
    out = {}
    for line in (assets_dir() / "icons" / "MaterialIcons-Regular.codepoints").read_text("utf-8").splitlines():
        parts = line.split()
        if len(parts) == 2:
            out[parts[0]] = chr(int(parts[1], 16))
    return out


@lru_cache(maxsize=16)
def _icon_font(size: int) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(str(assets_dir() / "icons" / "MaterialIcons-Regular.ttf"), size, layout_engine=ImageFont.Layout.BASIC)


@lru_cache(maxsize=256)
def icon_img(name: str, size: int, color: str = "#FFFFFF") -> Image.Image | None:
    ch = _codepoints().get((name or "").strip().lower())
    if not ch:
        return None
    im = Image.new("RGBA", (int(size * 1.2), int(size * 1.2)), (0, 0, 0, 0))
    ImageDraw.Draw(im).text((size * 0.1, size * 0.1), ch, font=_icon_font(size), fill=tr.rgba(color))
    bb = im.getbbox()
    return im.crop(bb) if bb else None


@lru_cache(maxsize=128)
def icon_badge(name: str, size: int, bg: str, fg: str, glow: bool = True) -> Image.Image | None:
    ic = icon_img(name, int(size * 0.54), fg)
    if ic is None:
        ic = icon_img("auto_awesome", int(size * 0.54), fg)
    pad = int(size * 0.4) if glow else 2
    im = Image.new("RGBA", (size + 2 * pad, size + 2 * pad), (0, 0, 0, 0))
    if glow:
        g = Image.new("L", im.size, 0)
        ImageDraw.Draw(g).ellipse([pad * 0.5, pad * 0.5, im.width - pad * 0.5, im.height - pad * 0.5], fill=120)
        r, gg, b, _ = tr.rgba(bg)
        gl = Image.new("RGBA", im.size, (r, gg, b, 0))
        gl.putalpha(g.filter(ImageFilter.GaussianBlur(pad * 0.55)))
        im.alpha_composite(gl)
    ss = 3
    disc = Image.new("RGBA", (size * ss, size * ss), (0, 0, 0, 0))
    d = ImageDraw.Draw(disc)
    r0, g0, b0, _ = tr.rgba(bg)
    d.ellipse([0, 0, size * ss - 1, size * ss - 1], fill=(r0, g0, b0, 255))
    d.ellipse([size * ss * 0.08, size * ss * 0.04, size * ss * 0.92, size * ss * 0.6], fill=(255, 255, 255, 38))  # gloss
    disc = disc.resize((size, size), Image.LANCZOS)
    im.alpha_composite(disc, (pad, pad))
    im.alpha_composite(ic, (pad + (size - ic.width) // 2, pad + (size - ic.height) // 2))
    return im


# ------------------------------------------------------------------ easing & compositing

def clamp(u: float) -> float:
    return 0.0 if u < 0 else 1.0 if u > 1 else u


def ease_out(u: float) -> float:
    u = clamp(u)
    return 1 - (1 - u) ** 3


def ease_in_out(u: float) -> float:
    u = clamp(u)
    return u * u * u * (u * (u * 6 - 15) + 10)


def ease_back(u: float, s: float = 1.6) -> float:
    u = clamp(u)
    return 1 + (s + 1) * (u - 1) ** 3 + s * (u - 1) ** 2


def with_alpha(im: Image.Image, a: float) -> Image.Image:
    if a >= 0.999:
        return im
    out = im.copy()
    out.putalpha(im.getchannel("A").point(lambda v: int(v * max(0.0, a))))
    return out


def transform(im: Image.Image, k: float = 1.0, rot: float = 0.0) -> Image.Image:
    if abs(k - 1) > 0.005:
        im = im.resize((max(1, int(im.width * k)), max(1, int(im.height * k))), Image.BICUBIC)
    if abs(rot) > 0.05:
        im = im.rotate(rot, resample=Image.BICUBIC, expand=True)
    return im


def place(canvas: Image.Image, im: Image.Image | None, cx: float, cy: float, alpha: float = 1.0, k: float = 1.0,
          rot: float = 0.0, anchor: str = "c") -> None:
    if im is None or alpha <= 0.01 or k <= 0.01:
        return
    im2 = with_alpha(transform(im, k, rot), alpha)
    x = cx - im2.width / 2 if anchor == "c" else cx - im2.width if anchor == "r" else cx
    canvas.alpha_composite(im2, (int(round(x)), int(round(cy - im2.height / 2))))


class Layer:
    """Draw with real alpha blending (ImageDraw on an RGBA canvas replaces pixels instead of blending)."""

    def __init__(self, cv: Image.Image):
        self.cv = cv
        self.im = Image.new("RGBA", cv.size, (0, 0, 0, 0))
        self.d = ImageDraw.Draw(self.im)

    def __enter__(self):
        return self.d

    def __exit__(self, *a):
        self.cv.alpha_composite(self.im)


def _txt(s) -> str:
    return str(s.get("text", "")) if isinstance(s, dict) else str(s or "")


# ------------------------------------------------------------------ context & primitives

class Ctx:
    def __init__(self, W: int, H: int, fps: float, brand: dict, src: str | None = None):
        self.W, self.H, self.fps = W, H, fps
        self.s = H / 1080
        c = brand.get("colors", {})
        self.bg = c.get("bg", "#24103F")
        self.primary = c.get("primary", "#FFD400")
        self.accent = c.get("accent", "#E53935")
        self.text = c.get("text", "#FFFFFF")
        self.soft = "#C9BEF0"
        self.lav = "#A78BFA"
        self.font = brand.get("title_font", "Vazirmatn")
        self.src = src
        self.bgframe: Image.Image | None = None   # current background (for frosted glass)
        self.box = brand.get("box", "glass")      # glass | solid | outline (from a reference style)
        self.card = brand.get("card", "#1D1330")

    def t(self, text: str, size: int, color: str | None = None, weight: str = "Black", max_w: float = 0.8, lines: int = 2,
          stroke: float = 0, shadow: bool = True, align: str = "center") -> Image.Image:
        return tr.text_block(text, family=self.font, weight=weight, size=int(size * self.s), color=color or self.text,
                             stroke=stroke * self.s, shadow=shadow, max_width=int(self.W * max_w), max_lines=lines, align=align)


@lru_cache(maxsize=64)
def _glass_shape(w: int, h: int, r: int, tint: tuple, border: tuple) -> tuple[Image.Image, Image.Image, Image.Image]:
    ss = 2
    mask = Image.new("L", (w * ss, h * ss), 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, w * ss - 1, h * ss - 1], radius=r * ss, fill=255)
    mask = mask.resize((w, h), Image.LANCZOS)
    fill = Image.new("RGBA", (w, h), tint)
    # vertical sheen
    grad = np.linspace(1.25, 0.75, h)[:, None] * np.ones((1, w))
    a = (np.array(mask, np.float32) / 255 * tint[3] * grad).clip(0, 255).astype(np.uint8)
    fill.putalpha(Image.fromarray(a))
    edge = Image.new("RGBA", (w * ss, h * ss), (0, 0, 0, 0))
    ImageDraw.Draw(edge).rounded_rectangle([1, 1, w * ss - 2, h * ss - 2], radius=r * ss, outline=border, width=2 * ss)
    edge = edge.resize((w, h), Image.LANCZOS)
    eg = np.linspace(1.0, 0.35, h)[:, None] * np.ones((1, w))
    ea = (np.array(edge.getchannel("A"), np.float32) * eg).astype(np.uint8)
    edge.putalpha(Image.fromarray(ea))
    sh = Image.new("RGBA", (w + 80, h + 80), (0, 0, 0, 0))
    sm = Image.new("L", sh.size, 0)
    sm.paste(mask.point(lambda v: int(v * 0.55)), (40, 52))
    sh.putalpha(sm.filter(ImageFilter.GaussianBlur(22)))
    return mask, fill, edge, sh


def glass(cv: Image.Image, ctx: Ctx, x: float, y: float, w: int, h: int, alpha: float = 1.0, r: int | None = None,
          tint: str = "#FFFFFF", strength: int = 26) -> None:
    """Frosted-glass card: blurred background behind it, translucent sheen, light border, soft shadow."""
    if alpha <= 0.01 or w < 4 or h < 4:
        return
    r = int(r if r is not None else 30 * ctx.s)
    if ctx.box in ("solid", "outline"):   # style taken from a reference video
        with Layer(cv) as d:
            box = [int(x), int(y), int(x + w), int(y + h)]
            if ctx.box == "solid":
                d.rounded_rectangle(box, radius=r, fill=tr.rgba(ctx.card, 0.94 * alpha))
            else:
                d.rounded_rectangle(box, radius=r, fill=tr.rgba(ctx.card, 0.35 * alpha), outline=tr.rgba(ctx.primary, alpha),
                                    width=max(2, int(4 * ctx.s)))
        return
    rr, gg, bb, _ = tr.rgba(tint)
    mask, fill, edge, sh = _glass_shape(int(w), int(h), r, (rr, gg, bb, strength), (255, 255, 255, 120))
    x, y = int(x), int(y)
    cv.alpha_composite(with_alpha(sh, 0.9 * alpha), (x - 40, y - 40))
    if ctx.bgframe is not None:
        x0, y0, x1, y1 = max(0, x), max(0, y), min(ctx.W, x + int(w)), min(ctx.H, y + int(h))
        if x1 > x0 and y1 > y0:
            reg = np.array(ctx.bgframe.crop((x0, y0, x1, y1)).convert("RGB"))
            small = cv2.resize(reg, (max(1, reg.shape[1] // 6), max(1, reg.shape[0] // 6)), interpolation=cv2.INTER_AREA)
            small = cv2.GaussianBlur(small, (0, 0), 3)
            blur = cv2.resize(small, (reg.shape[1], reg.shape[0]), interpolation=cv2.INTER_LINEAR)
            bim = Image.fromarray(blur).convert("RGBA")
            m = mask.crop((x0 - x, y0 - y, x1 - x, y1 - y)).point(lambda v: int(v * alpha))
            bim.putalpha(m)
            cv.alpha_composite(bim, (x0, y0))
    cv.alpha_composite(with_alpha(fill, alpha), (x, y))
    cv.alpha_composite(with_alpha(edge, alpha), (x, y))


def ring(cv: Image.Image, cx: float, cy: float, rad: float, frac: float, color: str, width: float, alpha: float = 1.0,
         start: float = -90, dotted: bool = False, rot: float = 0.0) -> None:
    if frac <= 0.001 or alpha <= 0.01:
        return
    with Layer(cv) as d:
        box = [cx - rad, cy - rad, cx + rad, cy + rad]
        if dotted:
            n = 36
            for k in range(int(n * frac)):
                a = math.radians(start + rot + k * 360 / n)
                px, py = cx + rad * math.cos(a), cy + rad * math.sin(a)
                rd = width * 0.6
                d.ellipse([px - rd, py - rd, px + rd, py + rd], fill=tr.rgba(color, alpha))
        else:
            d.arc(box, start + rot, start + rot + 360 * frac, fill=tr.rgba(color, alpha), width=max(1, int(width)))


def sparkle(cv: Image.Image, cx: float, cy: float, size: float, color: str, alpha: float) -> None:
    if alpha <= 0.01 or size < 1:
        return
    pts = []
    for k in range(8):
        a = math.pi / 4 * k
        r = size if k % 2 == 0 else size * 0.28
        pts.append((cx + r * math.cos(a), cy + r * math.sin(a)))
    with Layer(cv) as d:
        d.polygon(pts, fill=tr.rgba(color, alpha))


def marker(cv: Image.Image, x0: float, y0: float, x1: float, y1: float, color: str, u: float, alpha: float, rtl: bool = True) -> None:
    """Highlighter sweep behind a word."""
    u = ease_out(u)
    if u <= 0.01 or alpha <= 0.01:
        return
    w = (x1 - x0) * u
    xa, xb = (x1 - w, x1) if rtl else (x0, x0 + w)
    with Layer(cv) as d:
        d.rounded_rectangle([xa, y0, xb, y1], radius=int((y1 - y0) * 0.25), fill=tr.rgba(color, 0.9 * alpha))


# ------------------------------------------------------------------ kinetic text

class Kinetic:
    """A line/paragraph whose words appear one by one (at given times or staggered), RTL-aware."""

    def __init__(self, ctx: Ctx, text: str, size: int, color: str | None = None, weight: str = "Black", max_w: float = 0.8,
                 highlight: set | None = None, hl_color: str | None = None, times: list[float] | None = None,
                 start: float = 0.15, gap: float = 0.09, max_lines: int = 3, hl_style: str = "marker"):
        self.ctx = ctx
        toks = text.split()
        self.toks = toks
        f = tr.font(ctx.font, weight, int(size * ctx.s))
        self.rtl = is_persian(text)
        lines = tr.wrap(toks, f, ctx.W * max_w, max_lines)
        self.lh = int(sum(f.getmetrics()) * 1.18)
        self.items = []  # (token idx, x, line, width)
        self.lw = []
        for li, ln in enumerate(lines):
            pos, lw = tr.layout([toks[i] for i in ln], f, self.rtl)
            self.lw.append(lw)
            for k, x, w in pos:
                self.items.append((ln[k], x, li, w))
        self.w = max(self.lw) if self.lw else 0
        self.h = self.lh * len(lines)
        hl = {compare_key(h) for h in (highlight or set())}
        self.hl = [compare_key(t) in hl for t in toks]
        self.hl_style = hl_style
        col = color or ctx.text
        hc = hl_color or ctx.primary
        self.imgs = []
        for i, t in enumerate(toks):
            c = ("#1A1033" if hl_style == "marker" else hc) if self.hl[i] else col
            self.imgs.append(tr.text_block("", tokens=[t], family=ctx.font, weight=weight, size=int(size * ctx.s), color=c,
                                           shadow=not (self.hl[i] and hl_style == "marker"), max_width=ctx.W * 2, max_lines=1))
        self.times = times if times and len(times) == len(toks) else [start + i * gap for i in range(len(toks))]
        self.hlc = hc

    def draw(self, cv: Image.Image, t: float, cx: float, cy: float, alpha: float = 1.0) -> None:
        x_left = cx - self.w / 2
        y_top = cy - self.h / 2
        for idx, x, li, w in self.items:
            u = (t - self.times[idx]) / 0.38
            if u <= 0:
                continue
            a = ease_out(u) * alpha
            dy = (1 - ease_back(u, 1.3)) * 34 * self.ctx.s
            lx = x_left + (self.w - self.lw[li]) / 2 + x
            ly = y_top + li * self.lh + self.lh / 2
            im = self.imgs[idx]
            if self.hl[idx] and self.hl_style == "marker":
                pad = 10 * self.ctx.s
                marker(cv, lx - pad, ly - im.height * 0.42, lx + w + pad, ly + im.height * 0.5, self.hlc, (t - self.times[idx] - 0.1) / 0.35,
                       alpha, self.rtl)
            place(cv, im, lx + w / 2, ly + dy, a, 0.92 + 0.08 * ease_out(u))


def word_times(phrase: str, words: list[dict], lo: float = 0.0, default_start: float = 0.15, gap: float = 0.09) -> list[float]:
    """For each token of `phrase`, the time (scene-relative) its fuzzy match is spoken; staggered when not found."""
    toks = phrase.split()
    keys = [compare_key(w["w"]) for w in words]
    out, j, last = [], 0, default_start
    for i, t in enumerate(toks):
        k = compare_key(t)
        found = None
        for q in range(j, min(len(words), j + 12)):
            if k and keys[q] and (k == keys[q] or (len(k) >= 3 and (k in keys[q] or keys[q] in k))):
                found = q
                break
        if found is not None:
            last = max(lo, words[found]["s"])
            j = found + 1
        else:
            last = last + gap
        out.append(last)
    # never go backwards, never earlier than the scene start
    for i in range(1, len(out)):
        out[i] = max(out[i], out[i - 1] + 0.04)
    return out


# ------------------------------------------------------------------ scenes

class Scene:
    def __init__(self, ctx: Ctx, data: dict, dur: float, words: list[dict] | None = None):
        self.c, self.d, self.dur = ctx, data or {}, max(0.6, dur)
        self.words = words or []
        self.prepare()

    def prepare(self) -> None:
        pass

    def env(self, t: float) -> float:
        return clamp(min(t / 0.25, (self.dur - t) / 0.3))

    def appear(self, t: float, i: int, n: int, start: float = 0.12, span: float = 0.55) -> float:
        gap = min(0.55, self.dur * span / max(1, n))
        return ease_out((t - start - i * gap) / 0.4)

    def when(self, text: str, i: int, n: int, start: float = 0.15) -> float:
        """Time an item should appear: when its first content word is spoken, else staggered."""
        if self.words:
            tt = word_times(text, self.words, 0.0, -1)
            for v in tt:
                if v >= 0:
                    return max(start, min(v, self.dur - 0.6))
        gap = min(0.55, self.dur * 0.55 / max(1, n))
        return start + i * gap

    def kin(self, text: str, size: int, **kw) -> Kinetic:
        times = word_times(text, self.words) if self.words else None
        if times and times[0] > self.dur * 0.6:
            times = None
        return Kinetic(self.c, text, size, times=times, **kw)

    def draw(self, cv: Image.Image, t: float) -> None:
        raise NotImplementedError


class TitleScene(Scene):
    def prepare(self):
        c = self.c
        self.title = self.kin(self.d.get("title", ""), 104, max_w=0.78, highlight=set(self.d.get("highlight") or []))
        self.sub = tr.pill(self.d.get("subtitle", ""), bg=c.primary, color="#1A1033", size=int(44 * c.s), shadow=True) if self.d.get("subtitle") else None
        self.icon = icon_badge(self.d.get("icon") or "auto_awesome", int(150 * c.s), c.primary, "#1A1033")

    def draw(self, cv, t):
        c, e = self.c, self.env(t)
        cy = c.H * 0.5
        iy = cy - self.title.h / 2 - 150 * c.s
        a = ease_back((t - 0.05) / 0.5)
        ring(cv, c.W / 2, iy, 120 * c.s, ease_out((t - 0.1) / 0.8), c.lav, 4 * c.s, 0.7 * e, rot=t * 40)
        ring(cv, c.W / 2, iy, 150 * c.s, ease_out((t - 0.25) / 0.9), c.primary, 3 * c.s, 0.35 * e, dotted=True, rot=-t * 25)
        place(cv, self.icon, c.W / 2, iy, e, max(0.01, a))
        self.title.draw(cv, t, c.W / 2, cy + 20 * c.s, e)
        if self.sub:
            u = ease_back((t - 0.6) / 0.45)
            place(cv, self.sub, c.W / 2, cy + self.title.h / 2 + 95 * c.s, e * clamp(u * 2), max(0.01, u))
        for k, (dx, dy, ph) in enumerate(((-0.33, -0.22, 0.4), (0.31, -0.28, 0.7), (0.36, 0.2, 1.0), (-0.3, 0.25, 1.2))):
            sa = clamp((t - ph) / 0.3) * (0.6 + 0.4 * math.sin(t * 3 + k))
            sparkle(cv, c.W / 2 + dx * c.W, cy + dy * c.H, (10 + 6 * k % 3) * c.s, c.primary if k % 2 == 0 else "#FFFFFF", sa * e * 0.8)


class WordsScene(Scene):
    """Key phrases in different containers, appearing as they are spoken."""
    STYLES = ("big", "pill", "outline", "glass", "tag")

    def prepare(self):
        c = self.c
        phrases = [str(p) for p in (self.d.get("phrases") or ([self.d.get("text")] if self.d.get("text") else []))][:3]
        hl = set(self.d.get("highlight") or [])
        self.parts = []
        n = len(phrases)
        layouts = {1: [(0.5, 0.5)], 2: [(0.56, 0.38), (0.44, 0.64)], 3: [(0.58, 0.28), (0.42, 0.5), (0.56, 0.72)]}[max(1, n)]
        for i, ph in enumerate(phrases):
            style = self.STYLES[i % len(self.STYLES)] if n > 1 else "big"
            if style == "big":
                obj = self.kin(ph, 112 if n == 1 else 96, highlight=hl or {ph.split()[-1]}, max_w=0.7)
            elif style == "pill":
                obj = tr.pill(ph, bg=c.primary, color="#1A1033", size=int(66 * c.s))
            elif style == "outline":
                obj = self._outline(ph)
            elif style == "glass":
                obj = c.t(ph, 64, weight="ExtraBold", max_w=0.6)
            else:
                obj = tr.pill(ph, bg=c.accent, color="#FFFFFF", size=int(58 * c.s))
            self.parts.append((style, obj, layouts[i], self.when(ph, i, n), (-3, 2.5, -2)[i % 3] if style in ("pill", "tag") else 0))

    def _outline(self, ph: str) -> Image.Image:
        c = self.c
        t = c.t(ph, 66, weight="ExtraBold", max_w=0.6, shadow=False)
        pad = int(34 * c.s)
        im = Image.new("RGBA", (t.width + 2 * pad, t.height + 2 * pad), (0, 0, 0, 0))
        ImageDraw.Draw(im).rounded_rectangle([3, 3, im.width - 4, im.height - 4], radius=int(22 * c.s), outline=tr.rgba(c.primary),
                                            width=max(3, int(5 * c.s)))
        im.alpha_composite(t, (pad, pad))
        return im

    def draw(self, cv, t):
        c, e = self.c, self.env(t)
        for style, obj, (px, py), t0, rot in self.parts:
            u = (t - t0) / 0.45
            if u <= 0:
                continue
            x, y = px * c.W, py * c.H + math.sin((t + px * 3) * 1.3) * 6 * c.s
            if style == "big":
                obj.draw(cv, t, x, y, e)
                continue
            k = ease_back(u, 1.8)
            if style == "glass":
                w, h = obj.width + int(80 * c.s), obj.height + int(60 * c.s)
                glass(cv, c, x - w / 2, y - h / 2, w, h, e * clamp(u * 2))
                place(cv, obj, x, y, e * clamp(u * 2), 0.9 + 0.1 * ease_out(u))
            else:
                place(cv, obj, x, y, e * clamp(u * 2.5), max(0.01, k), rot * ease_out(u))


class KeywordScene(Scene):
    def prepare(self):
        c = self.c
        txt = self.d.get("text", "")
        self.main = self.kin(txt, 130, color=c.primary, max_w=0.75)
        self.sub = self.kin(self.d.get("sub", ""), 50, weight="Bold", color=c.soft, max_w=0.7) if self.d.get("sub") else None

    def draw(self, cv, t):
        c, e = self.c, self.env(t)
        cy = c.H * 0.45
        w = self.main.w + 140 * c.s
        h = self.main.h + 90 * c.s
        a = ease_out((t - 0.02) / 0.4)
        glass(cv, c, c.W / 2 - w * (0.9 + 0.1 * a) / 2, cy - h / 2, int(w * (0.9 + 0.1 * a)), int(h), e * a, strength=18)
        self.main.draw(cv, t, c.W / 2, cy, e)
        u = ease_out((t - 0.5) / 0.5)
        if u > 0:
            with Layer(cv) as d:
                bw = self.main.w * 0.5 * u
                y = cy + h / 2 + 26 * c.s
                d.rounded_rectangle([c.W / 2 - bw / 2, y, c.W / 2 + bw / 2, y + 8 * c.s], radius=int(4 * c.s), fill=tr.rgba(c.primary, e))
        if self.sub:
            self.sub.draw(cv, t, c.W / 2, cy + h / 2 + 100 * c.s, e)


class BulletsScene(Scene):
    def prepare(self):
        c = self.c
        self.title = self.kin(self.d.get("title", ""), 70, color=c.primary, max_w=0.7) if self.d.get("title") else None
        items = (self.d.get("items") or [])[:4]
        self.items = []
        for i, it in enumerate(items):
            txt = _txt(it)
            ic = it.get("icon") if isinstance(it, dict) else None
            img = c.t(txt, 58, weight="ExtraBold", max_w=0.56, lines=2, align="right" if is_persian(txt) else "left")
            badge = icon_badge(ic or "check_circle", int(84 * c.s), c.primary, "#1A1033", glow=False)
            self.items.append((img, badge, self.when(txt, i, len(items), 0.3)))

    def draw(self, cv, t):
        c, e = self.c, self.env(t)
        n = len(self.items)
        top = c.H * (0.28 if self.title else 0.18)
        if self.title:
            self.title.draw(cv, t, c.W / 2, c.H * 0.15, e)
        row_h = min(150 * c.s, (c.H * 0.68) / max(1, n))
        y0 = top + (c.H * 0.86 - top - row_h * n) / 2 + row_h / 2
        pw = c.W * 0.62
        px = c.W * 0.19
        active = max([i for i, (_, _, t0) in enumerate(self.items) if t >= t0] or [-1])
        for i, (img, badge, t0) in enumerate(self.items):
            u = (t - t0) / 0.45
            if u <= 0:
                continue
            a = ease_out(u)
            dx = 80 * c.s * (1 - a)
            y = y0 + i * row_h
            dim = 1.0 if i == active or not self.words else 0.55
            glass(cv, c, px - dx, y - row_h * 0.42, int(pw), int(row_h * 0.84), e * a * (0.9 if i == active else 0.55), strength=22)
            right = px + pw - 26 * c.s - dx
            place(cv, badge, right - badge.width / 2, y, e * a, 0.6 + 0.4 * ease_back(u))
            place(cv, img, right - badge.width - 24 * c.s, y, e * a * dim, anchor="r")


class ChecklistScene(Scene):
    def prepare(self):
        c = self.c
        self.title = c.t(self.d.get("title", ""), 70, color=c.primary) if self.d.get("title") else None
        its = [_txt(x) for x in (self.d.get("items") or [])][:5]
        self.items = [(c.t(x, 56, weight="ExtraBold", max_w=0.55, lines=1), self.when(x, i, len(its), 0.3)) for i, x in enumerate(its)]

    def draw(self, cv, t):
        c, e = self.c, self.env(t)
        if self.title:
            place(cv, self.title, c.W / 2, c.H * 0.15, e * ease_out(t / 0.4))
        n = len(self.items)
        rh = min(130 * c.s, c.H * 0.66 / max(1, n))
        y0 = c.H * 0.56 - rh * (n - 1) / 2
        bx = c.W * 0.72
        for i, (img, t0) in enumerate(self.items):
            u = (t - t0) / 0.4
            if u <= 0:
                continue
            y = y0 + i * rh
            sz = 54 * c.s
            with Layer(cv) as d:
                d.rounded_rectangle([bx - sz / 2, y - sz / 2, bx + sz / 2, y + sz / 2], radius=int(12 * c.s), outline=tr.rgba(c.primary, e),
                                    width=max(3, int(4 * c.s)))
                v = ease_out((u - 0.4) / 0.6)
                if v > 0:  # tick draws itself
                    p1, p2, p3 = (bx - sz * 0.25, y), (bx - sz * 0.05, y + sz * 0.2), (bx + sz * 0.28, y - sz * 0.22)
                    if v < 0.4:
                        q = v / 0.4
                        d.line([p1, (p1[0] + (p2[0] - p1[0]) * q, p1[1] + (p2[1] - p1[1]) * q)], fill=tr.rgba(c.primary, e), width=int(7 * c.s))
                    else:
                        q = (v - 0.4) / 0.6
                        d.line([p1, p2, (p2[0] + (p3[0] - p2[0]) * q, p2[1] + (p3[1] - p2[1]) * q)], fill=tr.rgba(c.primary, e), width=int(7 * c.s))
            place(cv, img, bx - sz - 24 * c.s, y + (1 - ease_out(u)) * 20 * c.s, e * ease_out(u), anchor="r")


class CardsScene(Scene):
    def prepare(self):
        c = self.c
        its = (self.d.get("items") or [])[:4]
        self.cards = []
        for i, it in enumerate(its):
            it = it if isinstance(it, dict) else {"title": str(it)}
            ttl = c.t(it.get("title", ""), 52, weight="Black", max_w=0.2, lines=2)
            body = c.t(it.get("text", ""), 34, weight="Medium", color=c.soft, max_w=0.2, lines=3, shadow=False) if it.get("text") else None
            badge = icon_badge(it.get("icon") or "auto_awesome", int(96 * c.s), c.primary if i % 2 == 0 else c.lav, "#1A1033")
            self.cards.append((ttl, body, badge, self.when(it.get("title", ""), i, len(its), 0.2)))

    def draw(self, cv, t):
        c, e = self.c, self.env(t)
        n = len(self.cards)
        if not n:
            return
        cols = n if n <= 3 else 2
        rows = math.ceil(n / cols)
        cw, ch = c.W * (0.26 if cols == 3 else 0.32), c.H * (0.5 if rows == 1 else 0.34)
        gx, gy = 40 * c.s, 40 * c.s
        tw, th = cols * cw + (cols - 1) * gx, rows * ch + (rows - 1) * gy
        x0, y0 = (c.W + tw) / 2, (c.H - th) / 2
        for i, (ttl, body, badge, t0) in enumerate(self.cards):
            u = (t - t0) / 0.5
            if u <= 0:
                continue
            col, row = i % cols, i // cols
            x = x0 - (col + 1) * cw - col * gx        # RTL: first card on the right
            y = y0 + row * (ch + gy) + (1 - ease_out(u)) * 60 * c.s
            a = e * ease_out(u)
            glass(cv, c, x, y, int(cw), int(ch), a)
            place(cv, badge, x + cw / 2, y + ch * 0.3, a, 0.6 + 0.4 * ease_back(u))
            place(cv, ttl, x + cw / 2, y + ch * (0.62 if body else 0.68), a)
            if body:
                place(cv, body, x + cw / 2, y + ch * 0.82, a)


class CompareScene(Scene):
    def prepare(self):
        c = self.c
        self.cols = []
        for k, (key, col) in enumerate((("right", c.primary), ("left", "#8FD3FF"))):
            side = self.d.get(key) or {}
            head = tr.pill(side.get("title", ""), bg=col, color="#1A1033", size=int(54 * c.s), shadow=False) if side.get("title") else None
            items = [(c.t(_txt(x), 44, weight="Bold", max_w=0.32, lines=2), self.when(_txt(x), j + k * 3, 6, 0.4)) for j, x in enumerate((side.get("items") or [])[:4])]
            self.cols.append((head, items, col))

    def draw(self, cv, t):
        c, e = self.c, self.env(t)
        for k, (head, items, col) in enumerate(self.cols):
            a = ease_out((t - 0.05 - k * 0.2) / 0.5)
            cx = c.W * (0.72 if k == 0 else 0.28)
            w, h = c.W * 0.38, c.H * 0.66
            y0 = c.H * 0.2 + 50 * c.s * (1 - a)
            glass(cv, c, cx - w / 2, y0, int(w), int(h), e * a)
            if head:
                place(cv, head, cx, y0, e * a)
            for i, (im, t0) in enumerate(items):
                u = ease_out((t - t0) / 0.4)
                ic = icon_img("check_circle" if k == 0 else "remove_circle", int(40 * c.s), col)
                yy = y0 + 150 * c.s + i * 105 * c.s
                place(cv, ic, cx + w / 2 - 60 * c.s, yy, e * u)
                place(cv, im, cx + w / 2 - 100 * c.s, yy, e * u, anchor="r")
        u = ease_back((t - 0.4) / 0.45)
        if u > 0:
            vs = tr.pill("VS", bg=c.accent, color="#FFFFFF", size=int(48 * c.s), shadow=True)
            ring(cv, c.W / 2, c.H * 0.53, 70 * c.s, ease_out((t - 0.45) / 0.6), c.accent, 3 * c.s, 0.7 * e, rot=t * 60)
            place(cv, vs, c.W / 2, c.H * 0.53, e, max(0.01, u))


class StatScene(Scene):
    def prepare(self):
        c = self.c
        v = str(self.d.get("value", ""))
        m = re.match(r"^([^\d]*)([\d.,]+)(.*)$", v)
        self.prefix, self.num, self.suffix = (m.group(1), m.group(2), m.group(3)) if m else ("", "", v)
        self.label = self.kin(self.d.get("label", ""), 58, weight="ExtraBold", max_w=0.7)
        self.cache: dict = {}

    def draw(self, cv, t):
        c, e = self.c, self.env(t)
        u = ease_in_out((t - 0.1) / 1.1)
        cy = c.H * 0.42
        ring(cv, c.W / 2, cy, 230 * c.s, 1.0, "#FFFFFF", 10 * c.s, 0.08 * e)
        ring(cv, c.W / 2, cy, 230 * c.s, u, c.primary, 12 * c.s, e)
        ring(cv, c.W / 2, cy, 268 * c.s, ease_out((t - 0.3) / 1.2), c.lav, 3 * c.s, 0.5 * e, dotted=True, rot=t * 20)
        if self.num:
            try:
                target = float(self.num.replace(",", ""))
                dec = len(self.num.split(".")[1]) if "." in self.num else 0
                val = f"{target * u:,.{dec}f}" if "," in self.num else f"{target * u:.{dec}f}"
            except ValueError:
                val = self.num
            txt = f"{self.prefix}{val}{self.suffix}"
        else:
            txt = self.suffix
        im = self.cache.get(txt)
        if im is None:
            im = tr.text_block(txt, family="Vazirmatn", weight="Black", size=int(170 * c.s), color=c.primary, max_lines=1, max_width=c.W)
            if len(self.cache) < 300:
                self.cache[txt] = im
        place(cv, im, c.W / 2, cy, e * clamp(t / 0.3))
        self.label.draw(cv, t, c.W / 2, cy + 330 * c.s, e)


class BarsScene(Scene):
    def prepare(self):
        c = self.c
        its = (self.d.get("items") or [])[:5]
        vals = []
        for it in its:
            try:
                vals.append(float(re.sub(r"[^\d.]", "", str(it.get("value", 0))) or 0))
            except Exception:
                vals.append(0.0)
        mx = max(vals + [1e-6])
        self.bars = [(c.t(str(it.get("label", "")), 38, weight="Bold", max_w=0.16, lines=2, shadow=False),
                      c.t(str(it.get("value", "")), 44, color=c.primary, max_w=0.2, lines=1), v / mx, self.when(str(it.get("label", "")), i, len(its), 0.3))
                     for i, (it, v) in enumerate(zip(its, vals))]
        self.title = c.t(self.d.get("title", ""), 64, color=c.primary) if self.d.get("title") else None

    def draw(self, cv, t):
        c, e = self.c, self.env(t)
        if self.title:
            place(cv, self.title, c.W / 2, c.H * 0.14, e * ease_out(t / 0.4))
        n = len(self.bars)
        if not n:
            return
        base_y, maxh = c.H * 0.78, c.H * 0.48
        slot = c.W * 0.7 / n
        x_r = c.W * 0.85
        with Layer(cv) as d:
            d.line([c.W * 0.13, base_y, x_r, base_y], fill=tr.rgba("#FFFFFF", 0.35 * e), width=max(2, int(3 * c.s)))
        for i, (lab, val, v, t0) in enumerate(self.bars):
            u = ease_out((t - t0) / 0.8)
            cx = x_r - slot * (i + 0.5)
            bw = slot * 0.5
            h = maxh * v * u
            col = c.primary if i == 0 else c.lav
            with Layer(cv) as d:
                d.rounded_rectangle([cx - bw / 2, base_y - h, cx + bw / 2, base_y], radius=int(12 * c.s), fill=tr.rgba(col, 0.95 * e))
            place(cv, lab, cx, base_y + 45 * c.s, e * u)
            place(cv, val, cx, base_y - h - 40 * c.s, e * clamp((u - 0.6) / 0.4))


class FlowScene(Scene):
    def prepare(self):
        c = self.c
        steps = (self.d.get("steps") or [])[:4]
        n = max(1, len(steps))
        self.boxes = [(c.t(_txt(s), 44 if n > 3 else 50, weight="ExtraBold", max_w=0.82 / n - 0.04, lines=3, shadow=False),
                       self.when(_txt(s), i, n, 0.15)) for i, s in enumerate(steps)]

    def draw(self, cv, t):
        c, e = self.c, self.env(t)
        n = len(self.boxes)
        if not n:
            return
        slot = c.W * 0.86 / n
        bw, bh = slot * 0.76, c.H * 0.32
        cy = c.H * 0.52
        for i, (im, t0) in enumerate(self.boxes):
            u = (t - t0) / 0.45
            cx = c.W * 0.93 - slot * (i + 0.5)
            if u > 0:
                a = ease_out(u)
                y = cy + 40 * c.s * (1 - a)
                glass(cv, c, cx - bw / 2, y - bh / 2, int(bw), int(bh), e * a)
                num = tr.pill(str(i + 1), bg=c.primary, color="#1A1033", size=int(36 * c.s), shadow=False)
                place(cv, num, cx, y - bh / 2, e * a, 0.6 + 0.4 * ease_back(u))
                place(cv, im, cx, y + 8 * c.s, e * a)
            if i < n - 1:
                nxt_t = self.boxes[i + 1][1]
                v = ease_out((t - (t0 + nxt_t) / 2) / 0.5)
                if v > 0:
                    x1, x2 = cx - bw / 2 - 6 * c.s, cx - slot + bw / 2 + 6 * c.s
                    with Layer(cv) as d:
                        dash, gap = 14 * c.s, 10 * c.s
                        off = (t * 60 * c.s) % (dash + gap)
                        x = x1 - off
                        end = x1 + (x2 - x1) * v
                        while x > end:
                            xa, xb = min(x1, x), max(end, x - dash)
                            if xa > xb:
                                d.line([xa, cy, xb, cy], fill=tr.rgba(c.primary, e), width=max(3, int(6 * c.s)))
                            x -= dash + gap
                        hs = 15 * c.s
                        d.polygon([(end - hs * 0.2, cy), (end + hs, cy - hs), (end + hs, cy + hs)], fill=tr.rgba(c.primary, e))


class IconScene(Scene):
    def prepare(self):
        c = self.c
        self.icon = icon_badge(self.d.get("icon", "auto_awesome"), int(250 * c.s), c.primary, "#1A1033")
        self.label = self.kin(self.d.get("label", ""), 80, max_w=0.75)

    def draw(self, cv, t):
        c, e = self.c, self.env(t)
        a = ease_back((t - 0.05) / 0.5)
        cy = c.H * 0.4 + math.sin(t * 2.2) * 8 * c.s
        for k in range(3):
            ph = (t * 0.7 + k / 3) % 1
            ring(cv, c.W / 2, cy, (150 + 160 * ph) * c.s, 1.0, c.primary, 3 * c.s, (1 - ph) * 0.45 * e)
        place(cv, self.icon, c.W / 2, cy, e, max(0.01, 0.5 + 0.5 * a))
        self.label.draw(cv, t, c.W / 2, c.H * 0.76, e)


class TimelineScene(Scene):
    def prepare(self):
        c = self.c
        its = [_txt(x) for x in (self.d.get("items") or [])][:5]
        n = max(1, len(its))
        self.items = [(c.t(x, 40, weight="ExtraBold", max_w=0.85 / n, lines=3, shadow=False), self.when(x, i, n, 0.3)) for i, x in enumerate(its)]

    def draw(self, cv, t):
        c, e = self.c, self.env(t)
        n = len(self.items)
        if not n:
            return
        y = c.H * 0.5
        x_r, x_l = c.W * 0.9, c.W * 0.1
        last = self.items[-1][1]
        u = ease_in_out((t - 0.05) / max(0.6, last + 0.4))
        with Layer(cv) as d:
            d.line([x_r, y, x_l, y], fill=tr.rgba("#FFFFFF", 0.15 * e), width=max(3, int(6 * c.s)))
            d.line([x_r, y, x_r - (x_r - x_l) * u, y], fill=tr.rgba(c.primary, e), width=max(3, int(6 * c.s)))
        for i, (im, t0) in enumerate(self.items):
            x = x_r - (x_r - x_l) * (i + 0.5) / n
            a = ease_out((t - t0) / 0.45)
            if a <= 0:
                continue
            ring(cv, x, y, 26 * c.s, 1.0, c.primary, 4 * c.s, e * a * (0.5 + 0.5 * math.sin(t * 4 + i)))
            with Layer(cv) as d:
                r = 15 * c.s * (0.4 + 0.6 * a)
                d.ellipse([x - r, y - r, x + r, y + r], fill=tr.rgba(c.primary, e * a))
            off = -1 if i % 2 == 0 else 1
            bw, bh = im.width + 50 * c.s, im.height + 40 * c.s
            by = y + off * (110 * c.s + bh / 2 * 0.6) + off * 20 * c.s * (1 - a)
            glass(cv, c, x - bw / 2, by - bh / 2, int(bw), int(bh), e * a, r=int(20 * c.s))
            place(cv, im, x, by, e * a)


class QuoteScene(Scene):
    def prepare(self):
        c = self.c
        self.text = self.kin(self.d.get("text", ""), 66, weight="ExtraBold", max_w=0.66, max_lines=4,
                             highlight=set(self.d.get("highlight") or []))
        self.mark = tr.text_block("»", family="Vazirmatn", weight="Black", size=int(260 * c.s), color=c.primary, shadow=False)
        self.by = tr.pill(self.d.get("by", ""), bg=c.lav, color="#1A1033", size=int(38 * c.s), shadow=False) if self.d.get("by") else None

    def draw(self, cv, t):
        c, e = self.c, self.env(t)
        w, h = self.text.w + 160 * c.s, self.text.h + 140 * c.s
        a = ease_out(t / 0.45)
        glass(cv, c, c.W / 2 - w / 2, c.H * 0.5 - h / 2, int(w), int(h), e * a)
        place(cv, self.mark, c.W / 2 + w / 2 - 20 * c.s, c.H * 0.5 - h / 2 + 10 * c.s, e * a * 0.9, 0.7 + 0.3 * ease_back(t / 0.5))
        self.text.draw(cv, t, c.W / 2, c.H * 0.5, e)
        if self.by:
            place(cv, self.by, c.W / 2, c.H * 0.5 + h / 2, e * ease_out((t - 0.8) / 0.4))


class ToolScene(Scene):
    def prepare(self):
        c = self.c
        self.icon = icon_badge(self.d.get("icon", "smart_toy"), int(170 * c.s), c.primary, "#1A1033", glow=True)
        self.name = self.kin(self.d.get("name", ""), 110, max_w=0.55)
        self.tag = self.kin(self.d.get("tagline", ""), 46, weight="Bold", color=c.soft, max_w=0.55) if self.d.get("tagline") else None
        self.orbit = [icon_img(n, int(46 * c.s), c.lav) for n in ("bolt", "code", "image", "chat", "insights")]

    def draw(self, cv, t):
        c, e = self.c, self.env(t)
        a = ease_out((t - 0.05) / 0.5)
        w, h = c.W * 0.6, c.H * 0.56
        cx, cy = c.W / 2, c.H / 2 + 40 * c.s * (1 - a)
        for k, ic in enumerate(self.orbit):
            ang = t * 0.5 + k * 2 * math.pi / len(self.orbit)
            place(cv, ic, cx + math.cos(ang) * w * 0.62, cy + math.sin(ang) * h * 0.62, e * a * 0.7)
        glass(cv, c, cx - w / 2, cy - h / 2, int(w), int(h), e * a, r=int(44 * c.s))
        iy = cy - h * 0.2
        ring(cv, cx, iy, 120 * c.s, ease_out((t - 0.15) / 0.8), c.primary, 4 * c.s, 0.8 * e, rot=t * 50)
        place(cv, self.icon, cx, iy, e * a, 0.7 + 0.3 * ease_back((t - 0.1) / 0.45))
        self.name.draw(cv, t, cx, cy + h * 0.13, e)
        if self.tag:
            self.tag.draw(cv, t, cx, cy + h * 0.32, e)


class ExampleScene(Scene):
    """A part of the screen recording inside a browser-style window (used for intro teasers)."""

    def prepare(self):
        c = self.c
        self.label = tr.pill(self.d.get("label", ""), bg=c.primary, color="#1A1033", size=int(54 * c.s)) if self.d.get("label") else None
        self.w = int(c.W * 0.72) // 2 * 2
        self.h = int(self.w * 9 / 16) // 2 * 2
        self.bar = int(44 * c.s)
        self.gen, self.last, self.n = None, None, 0
        frame = Image.new("RGBA", (self.w, self.h + self.bar), (0, 0, 0, 0))
        m = Image.new("L", frame.size, 0)
        ImageDraw.Draw(m).rounded_rectangle([0, 0, frame.width - 1, frame.height - 1], radius=int(22 * c.s), fill=255)
        self.mask = m
        top = Image.new("RGBA", (self.w, self.bar), (30, 24, 48, 255))
        d = ImageDraw.Draw(top)
        for k, col in enumerate(((255, 95, 86), (255, 189, 46), (39, 201, 63))):
            r = self.bar * 0.17
            x = 26 * c.s + k * 26 * c.s
            d.ellipse([x - r, self.bar / 2 - r, x + r, self.bar / 2 + r], fill=col)
        d.rounded_rectangle([self.w * 0.3, self.bar * 0.22, self.w * 0.7, self.bar * 0.78], radius=int(self.bar * 0.28), fill=(55, 46, 80))
        self.top = top
        sh = Image.new("L", (frame.width + 160, frame.height + 160), 0)
        sh.paste(m.point(lambda v: int(v * 0.7)), (80, 105))
        self.shadow = Image.new("RGBA", sh.size, (0, 0, 0, 0))
        self.shadow.putalpha(sh.filter(ImageFilter.GaussianBlur(34)))

    def frame(self, t: float) -> Image.Image | None:
        if not self.c.src:
            return None
        if self.gen is None:
            from . import graphics
            self.gen = graphics.stream_frames(self.c.src, self.c.fps, self.w, self.h, gray=False,
                                              start=float(self.d.get("source_s", 0)), duration=self.dur + 0.5)
        want = int(t * self.c.fps)
        while self.n <= want:
            try:
                _, fr = next(self.gen)
                self.last = fr
            except StopIteration:
                break
            self.n += 1
        if self.last is None:
            return None
        win = Image.new("RGBA", (self.w, self.h + self.bar), (0, 0, 0, 255))
        win.paste(self.top, (0, 0))
        win.paste(Image.fromarray(self.last[:, :, ::-1].copy(), "RGB"), (0, self.bar))
        win.putalpha(self.mask)
        return win

    def draw(self, cv, t):
        c, e = self.c, self.env(t)
        a = ease_out((t - 0.02) / 0.5)
        k = 0.9 + 0.1 * a + 0.03 * (t / max(1, self.dur))  # push-in
        rot = (1 - a) * -4
        cy = c.H * 0.55 + 50 * c.s * (1 - a)
        place(cv, self.shadow, c.W / 2, cy + 12, e * a, k)
        fr = self.frame(t)
        if fr is not None:
            place(cv, fr, c.W / 2, cy, e * a, k, rot)
        if self.label:
            u = ease_back((t - 0.25) / 0.45)
            place(cv, self.label, c.W / 2, cy - (self.h + self.bar) * k / 2 - 8 * c.s, e * clamp(u * 2), max(0.01, u), -2 * (1 - clamp(u)))

    def close(self):
        if self.gen is not None:
            try:
                self.gen.close()
            except Exception:
                pass


CLASSES = {"title": TitleScene, "words": WordsScene, "keyword": KeywordScene, "bullets": BulletsScene, "checklist": ChecklistScene,
           "cards": CardsScene, "compare": CompareScene, "stat": StatScene, "bars": BarsScene, "flow": FlowScene, "icon": IconScene,
           "timeline": TimelineScene, "quote": QuoteScene, "tool": ToolScene, "example": ExampleScene}


def validate(scene: dict) -> dict | None:
    """Clean an AI-provided scene; returns None when unusable."""
    typ = scene.get("type")
    d = scene.get("data") if isinstance(scene.get("data"), dict) else {k: v for k, v in scene.items() if k not in ("type", "start", "end", "s", "e")}
    if typ not in CLASSES:
        return None

    def s_(x, n=80):
        return str(x or "").strip()[:n]
    need = {"title": "title", "keyword": "text", "stat": "value", "quote": "text", "tool": "name"}
    if typ in need and not d.get(need[typ]):
        return None
    if typ in ("bullets", "timeline", "checklist", "cards", "bars") and not d.get("items"):
        return None
    if typ == "words" and not (d.get("phrases") or d.get("text")):
        return None
    if typ == "flow" and len(d.get("steps") or []) < 2:
        return None
    if typ == "compare" and not (d.get("right") and d.get("left")):
        return None
    for k in ("title", "subtitle", "text", "sub", "label", "name", "tagline", "value", "by"):
        if k in d:
            d[k] = s_(d[k], 90)
    for k in ("items", "steps", "phrases"):
        if k in d and isinstance(d[k], list):
            d[k] = [x if isinstance(x, dict) else s_(x, 70) for x in d[k]][:5]
    valid_icons = _codepoints()
    if d.get("icon") and d["icon"] not in valid_icons:
        d["icon"] = "auto_awesome"
    for it in d.get("items", []) if isinstance(d.get("items"), list) else []:
        if isinstance(it, dict) and it.get("icon") and it["icon"] not in valid_icons:
            it["icon"] = "auto_awesome"
    return {"type": typ, "data": d}


# ------------------------------------------------------------------ background

class Background:
    def __init__(self, W: int, H: int, brand: dict):
        c = brand.get("colors", {})
        self.W, self.H = W, H
        self.lw, self.lh = 320, 180
        bg = np.array(tr.rgba(c.get("bg", "#24103F"))[:3], np.float32)
        yy, xx = np.mgrid[0:self.lh, 0:self.lw].astype(np.float32)
        self.xx, self.yy = xx / self.lw, yy / self.lh
        t = self.xx * 0.55 + self.yy * 0.45
        self.base = bg[None, None, :] * (1 - 0.55 * t[..., None])
        gl = [tuple(tr.rgba(x)[:3]) for x in (brand.get("bg_glows") or ["#8C50FF", "#FF46A0"])] + [(140, 80, 255), (255, 70, 160)]
        self.blobs = [(gl[0], 0.30, 0.25, 0.22, 0.17, 0.42, 0.11), (gl[1], 0.18, 0.8, 0.7, 0.13, 0.36, 0.08),
                      (tuple(tr.rgba(c.get("primary", "#FFD400"))[:3]), 0.07, 0.7, 0.25, 0.09, 0.3, 0.13)]
        v = np.sqrt(((self.xx - 0.5) * 1.15) ** 2 + ((self.yy - 0.5) * 1.15) ** 2)
        self.vig = (1 - np.clip(v - 0.35, 0, 1) * 0.65)[..., None]
        rng = np.random.default_rng(11)
        self.parts = [(rng.random(), rng.random(), 0.5 + rng.random() * 2.2, rng.random() * 6.28, 0.3 + rng.random() * 0.7) for _ in range(55)]
        # perspective grid (bottom), precomputed RGBA
        g = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        d = ImageDraw.Draw(g)
        hy = int(H * 0.62)
        for k in range(-14, 15):
            d.line([(W / 2 + k * W * 0.012, hy), (W / 2 + k * W * 0.16, H)], fill=(255, 255, 255, 16), width=1)
        self.grid = g
        self.hy = hy

    def frame(self, t: float) -> Image.Image:
        img = self.base.copy()
        for col, a, x0, y0, ax, ay, sp in self.blobs:
            cx = x0 + ax * math.sin(t * sp * 2.1 + x0 * 5)
            cy = y0 + ay * math.cos(t * sp * 1.7 + y0 * 4)
            d2 = ((self.xx - cx) * 1.78) ** 2 + (self.yy - cy) ** 2
            g = np.exp(-d2 / 0.09) * a
            img = img * (1 - g[..., None]) + np.array(col, np.float32)[None, None, :] * g[..., None]
        img *= self.vig
        big = cv2.resize(np.clip(img, 0, 255).astype(np.uint8), (self.W, self.H), interpolation=cv2.INTER_CUBIC)
        im = Image.fromarray(big, "RGB").convert("RGBA")
        # moving horizontal lines of the grid
        lay = self.grid.copy()
        d = ImageDraw.Draw(lay)
        for k in range(10):
            u = ((k + (t * 0.35) % 1) / 10) ** 2
            y = self.hy + (self.H - self.hy) * u
            d.line([(0, y), (self.W, y)], fill=(255, 255, 255, int(8 + 22 * u)), width=1)
        for px, py, sz, ph, depth in self.parts:
            x = (px * self.W + math.sin(t * 0.4 + ph) * 30 * depth) % self.W
            y = (py * self.H - t * 14 * depth) % self.H
            r = sz * depth * self.H / 1080
            a = int(60 + 70 * math.sin(t * 1.3 + ph))
            d.ellipse([x - r, y - r, x + r, y + r], fill=(255, 255, 255, max(10, a)))
        im.alpha_composite(lay)
        return im


def wipe(cv: Image.Image, u: float, color: str) -> None:
    """Accent band sweeping diagonally across the frame (scene change)."""
    if u <= 0 or u >= 1:
        return
    W, H = cv.size
    x = -W * 0.4 + (W * 1.8) * ease_in_out(u)
    w = W * 0.12
    with Layer(cv) as d:
        d.polygon([(x, 0), (x + w, 0), (x + w - H * 0.35, H), (x - H * 0.35, H)], fill=tr.rgba(color, 0.85 * math.sin(math.pi * u)))


# ------------------------------------------------------------------ segment rendering

class Painter:
    """Frames of a motion-graphics segment on demand (exact-frame preview, compositor without a pre-render)."""

    def __init__(self, scenes: list[dict], W: int, H: int, fps: float, brand: dict, src: str | None = None, words: list[dict] | None = None):
        self.ctx = Ctx(W, H, fps, brand, src)
        self.bg = Background(W, H, brand)
        self.built = []
        for sc in sorted(scenes, key=lambda x: x["s"]):
            cls = CLASSES.get(sc["type"])
            if not cls:
                continue
            ws = [dict(w, s=w["s"] - sc["s"], e=w["e"] - sc["s"]) for w in (words or []) if sc["s"] - 0.2 <= w["s"] < sc["e"]]
            try:
                self.built.append((sc["s"], sc["e"], cls(self.ctx, sc.get("data") or {}, sc["e"] - sc["s"], ws)))
            except Exception as e:  # noqa: BLE001
                log.warning("scene %s failed: %s", sc.get("type"), e)

    def frame(self, t: float) -> np.ndarray:
        cv = self.bg.frame(t)
        self.ctx.bgframe = cv
        fr = cv.copy()
        for s, e, scene in self.built:
            if s <= t < e:
                scene.draw(fr, t - s)
        for s, e, scene in self.built[1:]:
            if s - 0.2 <= t < s + 0.25:
                wipe(fr, (t - (s - 0.2)) / 0.45, self.ctx.primary if int(s) % 2 == 0 else self.ctx.lav)
        return np.asarray(fr.convert("RGB"))

    def close(self):
        for _, _, scene in self.built:
            if hasattr(scene, "close"):
                scene.close()


def render_segment(scenes: list[dict], duration: float, W: int, H: int, fps: float, brand: dict, out: Path,
                   src: str | None = None, progress=None, words: list[dict] | None = None) -> Path:
    """scenes: [{"type", "data", "s", "e"}] with s/e in seconds relative to the segment start.
    words: spoken words with s/e relative to the segment start (word-synced reveals)."""
    out.parent.mkdir(parents=True, exist_ok=True)
    ctx = Ctx(W, H, fps, brand, src)
    bg = Background(W, H, brand)
    built = []
    for sc in sorted(scenes, key=lambda x: x["s"]):
        cls = CLASSES.get(sc["type"])
        if not cls:
            continue
        ws = [dict(w, s=w["s"] - sc["s"], e=w["e"] - sc["s"]) for w in (words or []) if sc["s"] - 0.2 <= w["s"] < sc["e"]]
        try:
            built.append((sc["s"], sc["e"], cls(ctx, sc.get("data") or {}, sc["e"] - sc["s"], ws)))
        except Exception as e:  # noqa: BLE001
            log.warning("scene %s failed to prepare: %s", sc.get("type"), e)
    frames = int(math.ceil(duration * fps))
    tmp = out.with_name(out.stem + ".part.mp4")
    cmd = [ffmpeg_path(), "-hide_banner", "-loglevel", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24",
           "-s", f"{W}x{H}", "-r", f"{fps:.5f}", "-i", "-", "-c:v", "libx264", "-preset", "veryfast", "-crf", "14", "-threads", "2",
           "-pix_fmt", "yuv420p", str(tmp)]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=subprocess.PIPE, **popen_kwargs())
    if progress is not None and hasattr(progress, "register_proc"):
        progress.register_proc(proc)
    try:
        for i in range(frames):
            t = i / fps
            cv = bg.frame(t)
            ctx.bgframe = cv
            frame = cv.copy()
            for s, e, scene in built:
                if s <= t < e:
                    scene.draw(frame, t - s)
            for s, e, scene in built[1:]:
                if s - 0.2 <= t < s + 0.25:
                    wipe(frame, (t - (s - 0.2)) / 0.45, ctx.primary if int(s) % 2 == 0 else ctx.lav)
            assert proc.stdin
            proc.stdin.write(frame.convert("RGB").tobytes())
            if progress is not None and i % 15 == 0:
                progress.update(i / frames, "ساخت موشن گرافیک")
        proc.stdin.close()
        proc.wait()
    finally:
        for _, _, scene in built:
            if hasattr(scene, "close"):
                scene.close()
    if proc.returncode != 0:
        raise RuntimeError("motion graphics encode failed: " + (proc.stderr.read().decode(errors="replace")[-500:] if proc.stderr else ""))
    tmp.replace(out)
    return out


# ------------------------------------------------------------------ callouts over the presenter

CALLOUT_STYLES = ("pill", "box", "outline", "marker", "tag")


def _callout_img(ctx: Ctx, text: str, style: str) -> Image.Image:
    c = ctx
    if style == "pill":
        return tr.pill(text, bg=c.primary, color="#1A1033", size=int(62 * c.s))
    if style == "tag":
        return tr.pill(text, bg=c.accent, color="#FFFFFF", size=int(56 * c.s))
    t = tr.text_block(text, family=c.font, weight="Black", size=int(64 * c.s), color="#2A1458" if style == "box" else "#FFFFFF",
                      shadow=style != "box", max_lines=2, max_width=int(c.W * 0.36))
    px, py = int(38 * c.s), int(24 * c.s)
    im = Image.new("RGBA", (t.width + 2 * px + 40, t.height + 2 * py + 40), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    box = [20, 20, 20 + t.width + 2 * px, 20 + t.height + 2 * py]
    if style == "box":
        sh = Image.new("L", im.size, 0)
        ImageDraw.Draw(sh).rounded_rectangle([box[0], box[1] + 8, box[2], box[3] + 8], radius=int(20 * c.s), fill=110)
        shim = Image.new("RGBA", im.size, (0, 0, 0, 0))
        shim.putalpha(sh.filter(ImageFilter.GaussianBlur(10)))
        im.alpha_composite(shim)
        d.rounded_rectangle(box, radius=int(20 * c.s), fill=(255, 255, 255, 245))
        d.rectangle([box[2] - int(10 * c.s), box[1] + int(16 * c.s), box[2], box[3] - int(16 * c.s)], fill=tr.rgba(c.primary))
    elif style == "outline":
        d.rounded_rectangle(box, radius=int(20 * c.s), fill=(20, 10, 40, 150), outline=tr.rgba(c.primary), width=max(3, int(5 * c.s)))
    elif style == "marker":
        d.rounded_rectangle([box[0], box[1] + py, box[2], box[3] - py * 0.2], radius=int(10 * c.s), fill=tr.rgba(c.primary, 0.92))
        t = tr.text_block(text, family=c.font, weight="Black", size=int(64 * c.s), color="#1A1033", shadow=False, max_lines=2,
                          max_width=int(c.W * 0.36))
    im.alpha_composite(t, (box[0] + px, box[1] + py))
    return im


def render_callouts(items: list[dict], duration: float, W: int, H: int, fps: float, brand: dict, out: Path, progress=None) -> Path:
    """Transparent overlay (QuickTime RLE, alpha) with word callouts: items [{s, e, text, style?, x, y}] seconds relative."""
    out.parent.mkdir(parents=True, exist_ok=True)
    ctx = Ctx(W, H, fps, brand)
    prepared = []
    for k, it in enumerate(items):
        st = it.get("style") or CALLOUT_STYLES[k % len(CALLOUT_STYLES)]
        prepared.append((it, _callout_img(ctx, str(it["text"]), st), (-4, 3, -2, 2, -3)[k % 5]))
    frames = int(math.ceil(duration * fps))
    tmp = out.with_name(out.stem + ".part.mov")
    cmd = [ffmpeg_path(), "-hide_banner", "-loglevel", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgba", "-s", f"{W}x{H}",
           "-r", f"{fps:.5f}", "-i", "-", "-c:v", "qtrle", "-pix_fmt", "argb", str(tmp)]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=subprocess.PIPE, **popen_kwargs())
    blank = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    try:
        for i in range(frames):
            t = i / fps
            active = [(it, im, rot) for it, im, rot in prepared if it["s"] - 0.05 <= t < it["e"]]
            if not active:
                proc.stdin.write(blank.tobytes())
                continue
            cv = blank.copy()
            for it, im, rot in active:
                u = (t - it["s"]) / 0.42
                out_u = clamp((it["e"] - t) / 0.3)
                k = ease_back(u, 2.0) * (0.85 + 0.15 * out_u)
                a = clamp(u * 2.5) * out_u
                bob = math.sin((t - it["s"]) * 2.2) * 6 * ctx.s
                x, y = it["x"] * W, it["y"] * H + bob
                place(cv, im, x, y, a, max(0.01, k), rot * ease_out(u))
                if u < 1.2:
                    sparkle(cv, x + im.width * 0.45 * k, y - im.height * 0.45 * k, 14 * ctx.s * ease_out(u), "#FFFFFF", (1 - clamp(u / 1.2)) * a)
            proc.stdin.write(cv.tobytes())
            if progress is not None and i % 30 == 0:
                progress.update(i / frames, "ساخت نوشته‌های اینترو")
        proc.stdin.close()
        proc.wait()
    except Exception:
        proc.kill()
        raise
    if proc.returncode != 0:
        raise RuntimeError("callout encode failed: " + (proc.stderr.read().decode(errors="replace")[-400:] if proc.stderr else ""))
    tmp.replace(out)
    return out


def callout_positions(n: int, face_cx: float = 0.5) -> list[tuple[float, float]]:
    """Places beside the face, alternating sides, never on it."""
    left = [(0.2, 0.3), (0.22, 0.68), (0.18, 0.5)]
    right = [(0.8, 0.32), (0.78, 0.7), (0.82, 0.5)]
    if face_cx < 0.42:
        seq = right + [(0.8, 0.18)]
    elif face_cx > 0.58:
        seq = left + [(0.2, 0.18)]
    else:
        seq = [right[0], left[1], left[0], right[1], right[2], left[2]]
    return [seq[i % len(seq)] for i in range(n)]


def keyword_png(text: str, icon: str | None, W: int, H: int, brand: dict, out: Path) -> Path:
    """A highlight pill for an important word during the tutorial (animated in by FFmpeg)."""
    s = H / 1080
    c = brand.get("colors", {})
    t = tr.text_block(text, family=brand.get("title_font", "Vazirmatn"), weight="Black", size=int(54 * s),
                      color="#1A1033", shadow=False, max_lines=1, max_width=int(W * 0.6))
    ic = icon_img(icon or "", int(52 * s), "#1A1033") if icon else None
    px, py = int(34 * s), int(18 * s)
    gap = int(16 * s) if ic else 0
    w = t.width + (ic.width + gap if ic else 0) + 2 * px
    h = max(t.height, ic.height if ic else 0) + 2 * py
    sp = int(22 * s)
    im = Image.new("RGBA", (w + 2 * sp, h + 2 * sp), (0, 0, 0, 0))
    ImageDraw.Draw(im).rounded_rectangle([sp, sp, sp + w, sp + h], radius=h // 2, fill=tr.rgba(c.get("primary", "#FFD400")))
    x = sp + px
    im.alpha_composite(t, (x, sp + (h - t.height) // 2))
    if ic:
        im.alpha_composite(ic, (x + t.width + gap, sp + (h - ic.height) // 2))
    a = im.getchannel("A")
    shadow = Image.new("RGBA", im.size, (0, 0, 0, 0))
    shadow.putalpha(a.point(lambda v: int(v * 0.5)).filter(ImageFilter.GaussianBlur(sp / 2)))
    outim = Image.new("RGBA", im.size, (0, 0, 0, 0))
    outim.alpha_composite(shadow, (0, sp // 3))
    outim.alpha_composite(im)
    out.parent.mkdir(parents=True, exist_ok=True)
    outim.save(out)
    return out
