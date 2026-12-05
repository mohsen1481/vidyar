"""Motion graphics drawn entirely in code (Pillow + NumPy + OpenCV), encoded with FFmpeg. No video generators.

A motion-graphics segment is a list of scenes, each with a type and data, rendered full screen over the
brand background, timed to the speaker's words. Scene types (what the AI director may use):

  title     {"title", "subtitle"?, "icon"?}
  keyword   {"text", "sub"?}
  bullets   {"title"?, "items": [text | {"text", "icon"}]}        2-4 items
  compare   {"right": {"title", "items"}, "left": {"title", "items"}}
  stat      {"value", "label"}
  flow      {"steps": [text, ...]}                                2-4 steps
  icon      {"icon", "label"}
  timeline  {"items": [text, ...]}                                2-5 items
  quote     {"text"}
  tool      {"name", "tagline"?, "icon"?}
  example   {"source_s", "label"?}   a clip of the screen recording (e.g. a result shown later in the video)
"""
from __future__ import annotations

import logging
import math
import re
import subprocess
from functools import lru_cache
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

from . import textrender as tr
from .config import assets_dir
from .ffmpeg_utils import ffmpeg_path, popen_kwargs
from .persian import is_persian

log = logging.getLogger("vidyar.motion")

SCENE_TYPES = ["title", "keyword", "bullets", "compare", "stat", "flow", "icon", "timeline", "quote", "tool", "example"]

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


@lru_cache(maxsize=1)
def _codepoints() -> dict:
    out = {}
    p = assets_dir() / "icons" / "MaterialIcons-Regular.codepoints"
    for line in p.read_text("utf-8").splitlines():
        parts = line.split()
        if len(parts) == 2:
            out[parts[0]] = chr(int(parts[1], 16))
    return out


@lru_cache(maxsize=16)
def _icon_font(size: int) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(str(assets_dir() / "icons" / "MaterialIcons-Regular.ttf"), size,
                              layout_engine=ImageFont.Layout.BASIC)


def icon_img(name: str, size: int, color: str = "#FFFFFF") -> Image.Image | None:
    ch = _codepoints().get((name or "").strip().lower())
    if not ch:
        return None
    f = _icon_font(size)
    im = Image.new("RGBA", (int(size * 1.2), int(size * 1.2)), (0, 0, 0, 0))
    ImageDraw.Draw(im).text((size * 0.1, size * 0.1), ch, font=f, fill=tr.rgba(color))
    bb = im.getbbox()
    return im.crop(bb) if bb else None


def icon_badge(name: str, size: int, bg: str, fg: str, glow: bool = True) -> Image.Image | None:
    ic = icon_img(name, int(size * 0.56), fg)
    if ic is None:
        return None
    pad = int(size * 0.35) if glow else 0
    im = Image.new("RGBA", (size + 2 * pad, size + 2 * pad), (0, 0, 0, 0))
    if glow:
        g = Image.new("L", im.size, 0)
        ImageDraw.Draw(g).ellipse([pad * 0.6, pad * 0.6, im.width - pad * 0.6, im.height - pad * 0.6], fill=110)
        r, gg, b, _ = tr.rgba(bg)
        glow_im = Image.new("RGBA", im.size, (r, gg, b, 0))
        glow_im.putalpha(g.filter(ImageFilter.GaussianBlur(pad * 0.6)))
        im.alpha_composite(glow_im)
    ImageDraw.Draw(im).ellipse([pad, pad, pad + size, pad + size], fill=tr.rgba(bg))
    im.alpha_composite(ic, (pad + (size - ic.width) // 2, pad + (size - ic.height) // 2))
    return im


# ------------------------------------------------------------------ animation helpers

def ease_out(u: float) -> float:
    u = min(1.0, max(0.0, u))
    return 1 - (1 - u) ** 3


def ease_back(u: float) -> float:
    u = min(1.0, max(0.0, u))
    c = 1.70158
    return 1 + (c + 1) * (u - 1) ** 3 + c * (u - 1) ** 2


def with_alpha(im: Image.Image, a: float) -> Image.Image:
    if a >= 0.999:
        return im
    out = im.copy()
    out.putalpha(im.getchannel("A").point(lambda v: int(v * max(0.0, a))))
    return out


def scaled(im: Image.Image, k: float) -> Image.Image:
    if abs(k - 1) < 0.01:
        return im
    return im.resize((max(1, int(im.width * k)), max(1, int(im.height * k))), Image.BILINEAR)


def place(canvas: Image.Image, im: Image.Image, cx: float, cy: float, alpha: float = 1.0, k: float = 1.0) -> None:
    if alpha <= 0.01 or im is None:
        return
    im2 = with_alpha(scaled(im, k), alpha)
    canvas.alpha_composite(im2, (int(cx - im2.width / 2), int(cy - im2.height / 2)))


def place_right(canvas: Image.Image, im: Image.Image, right: float, cy: float, alpha: float = 1.0) -> None:
    if alpha <= 0.01 or im is None:
        return
    im2 = with_alpha(im, alpha)
    canvas.alpha_composite(im2, (int(right - im2.width), int(cy - im2.height / 2)))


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
    if isinstance(s, dict):
        return str(s.get("text", ""))
    return str(s or "")


# ------------------------------------------------------------------ scenes

class Ctx:
    def __init__(self, W: int, H: int, fps: float, brand: dict, src: str | None = None):
        self.W, self.H, self.fps = W, H, fps
        self.s = H / 1080
        c = brand.get("colors", {})
        self.bg = c.get("bg", "#24103F")
        self.primary = c.get("primary", "#FFD400")
        self.accent = c.get("accent", "#E53935")
        self.text = c.get("text", "#FFFFFF")
        self.font = brand.get("title_font", "Vazirmatn")
        self.src = src

    def t(self, text: str, size: int, color: str | None = None, weight: str = "Black", max_w: float = 0.8, lines: int = 2,
          stroke: float = 0, shadow: bool = True, align: str = "center") -> Image.Image:
        return tr.text_block(text, family=self.font, weight=weight, size=int(size * self.s), color=color or self.text,
                             stroke=stroke * self.s, shadow=shadow, max_width=int(self.W * max_w), max_lines=lines, align=align)


class Scene:
    def __init__(self, ctx: Ctx, data: dict, dur: float):
        self.c, self.d, self.dur = ctx, data or {}, max(0.4, dur)
        self.prepare()

    def prepare(self) -> None:
        pass

    def env(self, t: float) -> float:
        """Global fade in/out of the scene."""
        return min(1.0, t / 0.22, (self.dur - t) / 0.22) if self.dur > 0.6 else 1.0

    def appear(self, t: float, i: int, n: int, start: float = 0.12, span: float = 0.55) -> float:
        gap = min(0.6, self.dur * span / max(1, n))
        return ease_out((t - start - i * gap) / 0.38)

    def draw(self, canvas: Image.Image, t: float) -> None:
        raise NotImplementedError


class TitleScene(Scene):
    def prepare(self):
        c = self.c
        self.title = c.t(self.d.get("title", ""), 96, lines=2)
        self.sub = c.t(self.d.get("subtitle", ""), 46, color="#D9D2F0", weight="Bold") if self.d.get("subtitle") else None
        self.icon = icon_badge(self.d.get("icon", ""), int(150 * c.s), c.primary, "#1A1033")

    def draw(self, cv, t):
        c, e = self.c, self.env(t)
        cy = c.H * 0.5
        if self.icon:
            a = self.appear(t, 0, 3)
            place(cv, self.icon, c.W / 2, cy - 190 * c.s, e * a, 0.6 + 0.4 * ease_back(min(1, (t - 0.12) / 0.45)))
        a = self.appear(t, 1, 3)
        place(cv, self.title, c.W / 2, cy + (30 * (1 - a)) * c.s + (10 if self.icon else -20) * c.s, e * a)
        if self.sub:
            a = self.appear(t, 2, 3)
            place(cv, self.sub, c.W / 2, cy + (self.title.height / 2 + 70 * c.s) + 20 * (1 - a), e * a)


class KeywordScene(Scene):
    def prepare(self):
        c = self.c
        self.main = c.t(self.d.get("text", ""), 128, color=c.primary, lines=2, stroke=0)
        self.sub = c.t(self.d.get("sub", ""), 48, weight="Bold") if self.d.get("sub") else None

    def draw(self, cv, t):
        c, e = self.c, self.env(t)
        a = ease_back(min(1, (t - 0.08) / 0.45))
        place(cv, self.main, c.W / 2, c.H * 0.46, e * min(1, a + 0.001), 0.7 + 0.3 * a)
        # underline bar grows
        u = ease_out((t - 0.3) / 0.5)
        if u > 0:
            w = self.main.width * 0.7 * u
            y = c.H * 0.46 + self.main.height / 2 + 18 * c.s
            with Layer(cv) as d:
                d.rounded_rectangle([c.W / 2 - w / 2, y, c.W / 2 + w / 2, y + 10 * c.s], radius=int(5 * c.s), fill=tr.rgba(c.primary, 0.9 * e))
        if self.sub:
            a2 = self.appear(t, 1, 2)
            place(cv, self.sub, c.W / 2, c.H * 0.46 + self.main.height / 2 + 90 * c.s, e * a2)


class BulletsScene(Scene):
    def prepare(self):
        c = self.c
        self.title = c.t(self.d.get("title", ""), 70, color=c.primary, lines=1) if self.d.get("title") else None
        items = (self.d.get("items") or [])[:4]
        self.items = []
        for it in items:
            txt = _txt(it)
            ic = it.get("icon") if isinstance(it, dict) else None
            img = c.t(txt, 62, weight="ExtraBold", max_w=0.62, lines=2, align="right" if is_persian(txt) else "left")
            badge = icon_badge(ic or "check_circle", int(96 * c.s), c.primary, "#1A1033", glow=False)
            self.items.append((img, badge, is_persian(txt) or True))

    def draw(self, cv, t):
        c, e = self.c, self.env(t)
        n = len(self.items)
        top = c.H * (0.26 if self.title else 0.2)
        if self.title:
            a = self.appear(t, 0, n + 1)
            place(cv, self.title, c.W / 2, c.H * 0.15, e * a)
        row_h = min(170 * c.s, (c.H * 0.72) / max(1, n))
        total = row_h * n
        y0 = top + (c.H * 0.78 - top - total) / 2 + row_h / 2
        right = c.W * 0.82
        for i, (img, badge, rtl) in enumerate(self.items):
            a = self.appear(t, i + (1 if self.title else 0), n + 1)
            dx = 60 * c.s * (1 - a)
            y = y0 + i * row_h
            if badge:
                place(cv, badge, right - badge.width / 2 + dx, y, e * a)
                place_right(cv, img, right - badge.width - 28 * c.s + dx, y, e * a)
            else:
                place_right(cv, img, right + dx, y, e * a)


class CompareScene(Scene):
    def prepare(self):
        c = self.c
        self.cols = []
        for key, col in (("right", c.primary), ("left", "#8FD3FF")):
            side = self.d.get(key) or {}
            head = tr.pill(side.get("title", ""), bg=col, color="#1A1033", size=int(50 * c.s), shadow=False) if side.get("title") else None
            items = [c.t(_txt(x), 42, weight="Bold", max_w=0.36, lines=2) for x in (side.get("items") or [])[:4]]
            self.cols.append((head, items))

    def draw(self, cv, t):
        c, e = self.c, self.env(t)
        for k, (head, items) in enumerate(self.cols):
            a = self.appear(t, k, 2, span=0.3)
            cx = c.W * (0.73 if k == 0 else 0.27)
            w, h = c.W * 0.4, c.H * 0.66
            y0 = c.H * 0.2 + 40 * c.s * (1 - a)
            with Layer(cv) as d:
                d.rounded_rectangle([cx - w / 2, y0, cx + w / 2, y0 + h], radius=int(30 * c.s), fill=(255, 255, 255, int(20 * e * a)),
                                    outline=(255, 255, 255, int(45 * e * a)), width=max(1, int(2 * c.s)))
            if head:
                place(cv, head, cx, y0 + 70 * c.s, e * a)
            for i, im in enumerate(items):
                ai = self.appear(t, i + 1, len(items) + 1, start=0.35)
                place(cv, im, cx, y0 + 170 * c.s + i * 110 * c.s, e * ai)
        # VS badge
        a = ease_back(min(1, (t - 0.3) / 0.4))
        if a > 0:
            vs = tr.pill("VS", bg=c.accent, color="#FFFFFF", size=int(44 * c.s), shadow=False)
            place(cv, vs, c.W / 2, c.H * 0.53, e, max(0.01, a))


class StatScene(Scene):
    def prepare(self):
        c = self.c
        v = str(self.d.get("value", ""))
        m = re.match(r"^([^\d]*)([\d.,]+)(.*)$", v)
        self.prefix, self.num, self.suffix = (m.group(1), m.group(2), m.group(3)) if m else ("", "", v)
        self.label = c.t(self.d.get("label", ""), 56, weight="ExtraBold", max_w=0.7)
        self.cache: dict = {}

    def draw(self, cv, t):
        c, e = self.c, self.env(t)
        u = ease_out((t - 0.1) / 0.9)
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
            im = tr.text_block(txt, family="Vazirmatn", weight="Black", size=int(210 * c.s), color=c.primary, max_lines=1, max_width=c.W)
            if len(self.cache) < 200:
                self.cache[txt] = im
        place(cv, im, c.W / 2, c.H * 0.42, e * min(1, u * 3))
        a = self.appear(t, 1, 2)
        place(cv, self.label, c.W / 2, c.H * 0.42 + im.height / 2 + 80 * c.s, e * a)


class FlowScene(Scene):
    def prepare(self):
        c = self.c
        steps = (self.d.get("steps") or [])[:4]
        n = max(1, len(steps))
        self.boxes = [c.t(_txt(s), 44 if n > 3 else 50, weight="ExtraBold", max_w=0.8 / n - 0.03, lines=3, shadow=False) for s in steps]

    def draw(self, cv, t):
        c, e = self.c, self.env(t)
        n = len(self.boxes)
        if not n:
            return
        slot = c.W * 0.86 / n
        bw, bh = slot * 0.78, c.H * 0.3
        rtl = True
        for i, im in enumerate(self.boxes):
            a = self.appear(t, i, n, span=0.7)
            k = i if not rtl else i
            cx = c.W * 0.93 - slot * (k + 0.5) if rtl else c.W * 0.07 + slot * (k + 0.5)
            cy = c.H * 0.5 + 40 * c.s * (1 - a)
            if a > 0.01:
                with Layer(cv) as d:
                    d.rounded_rectangle([cx - bw / 2, cy - bh / 2, cx + bw / 2, cy + bh / 2], radius=int(26 * c.s),
                                        fill=(255, 255, 255, int(26 * e * a)), outline=tr.rgba(c.primary, 0.85 * e * a), width=max(2, int(3 * c.s)))
                num = tr.pill(str(i + 1), bg=c.primary, color="#1A1033", size=int(34 * c.s), shadow=False)
                place(cv, num, cx, cy - bh / 2, e * a)
                place(cv, im, cx, cy + 6 * c.s, e * a)
            if i < n - 1:
                aa = self.appear(t, i + 0.6, n, span=0.7)
                if aa > 0.01:
                    x1 = cx - bw / 2 - 8 * c.s
                    x2 = cx - slot + bw / 2 + 8 * c.s
                    xm = x1 + (x2 - x1) * aa
                    y = c.H * 0.5
                    col = tr.rgba(c.primary, e * aa)
                    with Layer(cv) as d:
                        d.line([x1, y, xm, y], fill=col, width=max(3, int(6 * c.s)))
                        hs = 14 * c.s
                        d.polygon([(xm - hs * 0.2, y), (xm + hs, y - hs), (xm + hs, y + hs)], fill=col)


class IconScene(Scene):
    def prepare(self):
        c = self.c
        self.icon = icon_badge(self.d.get("icon", "auto_awesome"), int(260 * c.s), c.primary, "#1A1033")
        self.label = c.t(self.d.get("label", ""), 76, lines=2)

    def draw(self, cv, t):
        c, e = self.c, self.env(t)
        a = ease_back(min(1, (t - 0.05) / 0.5))
        bob = math.sin(t * 2.2) * 8 * c.s
        if self.icon:
            place(cv, self.icon, c.W / 2, c.H * 0.4 + bob, e, max(0.01, 0.5 + 0.5 * a))
        a2 = self.appear(t, 1, 2)
        place(cv, self.label, c.W / 2, c.H * 0.74 + 20 * c.s * (1 - a2), e * a2)


class TimelineScene(Scene):
    def prepare(self):
        c = self.c
        items = (self.d.get("items") or [])[:5]
        n = max(1, len(items))
        self.items = [c.t(_txt(x), 40, weight="ExtraBold", max_w=0.85 / n, lines=3, shadow=False) for x in items]

    def draw(self, cv, t):
        c, e = self.c, self.env(t)
        n = len(self.items)
        if not n:
            return
        y = c.H * 0.5
        x_r, x_l = c.W * 0.9, c.W * 0.1
        u = ease_out((t - 0.05) / max(0.5, self.dur * 0.6))
        with Layer(cv) as d:
            d.line([x_r, y, x_r - (x_r - x_l) * u, y], fill=tr.rgba("#FFFFFF", 0.35 * e), width=max(3, int(6 * c.s)))
        for i, im in enumerate(self.items):
            x = x_r - (x_r - x_l) * (i + 0.5) / n
            a = self.appear(t, i, n, span=0.6)
            r = 18 * c.s * (0.4 + 0.6 * a)
            if a > 0.01:
                with Layer(cv) as d:
                    d.ellipse([x - r, y - r, x + r, y + r], fill=tr.rgba(c.primary, e * a))
                off = -1 if i % 2 == 0 else 1
                place(cv, im, x, y + off * (110 * c.s + im.height / 4) + off * 20 * c.s * (1 - a), e * a)


class QuoteScene(Scene):
    def prepare(self):
        c = self.c
        self.text = c.t(self.d.get("text", ""), 62, weight="ExtraBold", max_w=0.72, lines=4)
        self.mark = tr.text_block("«", family="Vazirmatn", weight="Black", size=int(200 * c.s), color=c.primary, shadow=False)

    def draw(self, cv, t):
        c, e = self.c, self.env(t)
        a = self.appear(t, 0, 2)
        place(cv, self.mark, c.W * 0.82, c.H * 0.28, e * a * 0.9)
        a2 = self.appear(t, 1, 2)
        place(cv, self.text, c.W / 2, c.H * 0.52 + 30 * c.s * (1 - a2), e * a2)


class ToolScene(Scene):
    def prepare(self):
        c = self.c
        self.icon = icon_badge(self.d.get("icon", "smart_toy"), int(170 * c.s), c.primary, "#1A1033", glow=True)
        self.name = c.t(self.d.get("name", ""), 104, lines=1)
        self.tag = c.t(self.d.get("tagline", ""), 46, color="#D9D2F0", weight="Bold") if self.d.get("tagline") else None

    def draw(self, cv, t):
        c, e = self.c, self.env(t)
        a = ease_out((t - 0.05) / 0.45)
        w, h = c.W * 0.62, c.H * 0.5
        cx, cy = c.W / 2, c.H / 2 + 40 * c.s * (1 - a)
        with Layer(cv) as d:
            d.rounded_rectangle([cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2], radius=int(40 * c.s),
                                fill=(255, 255, 255, int(22 * e * a)), outline=(255, 255, 255, int(55 * e * a)), width=max(1, int(2 * c.s)))
        if self.icon:
            place(cv, self.icon, cx, cy - h * 0.22, e * a, 0.7 + 0.3 * ease_back(min(1, (t - 0.1) / 0.45)))
        a2 = self.appear(t, 1, 3)
        place(cv, self.name, cx, cy + h * 0.12, e * a2)
        if self.tag:
            a3 = self.appear(t, 2, 3)
            place(cv, self.tag, cx, cy + h * 0.32, e * a3)


class ExampleScene(Scene):
    """Plays a part of the screen recording inside a rounded window (used for intro teasers)."""

    def prepare(self):
        c = self.c
        self.label = tr.pill(self.d.get("label", ""), bg=c.primary, color="#1A1033", size=int(52 * c.s)) if self.d.get("label") else None
        self.w = int(c.W * 0.74) // 2 * 2
        self.h = int(self.w * 9 / 16) // 2 * 2
        self.gen = None
        self.last = None
        self.n = 0
        mask = Image.new("L", (self.w, self.h), 0)
        ImageDraw.Draw(mask).rounded_rectangle([0, 0, self.w - 1, self.h - 1], radius=int(28 * c.s), fill=255)
        self.mask = mask
        sh = Image.new("L", (self.w + 120, self.h + 120), 0)
        sh.paste(mask.point(lambda v: int(v * 0.65)), (60, 75))
        self.shadow = Image.new("RGBA", sh.size, (0, 0, 0, 0))
        self.shadow.putalpha(sh.filter(ImageFilter.GaussianBlur(26)))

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
        im = Image.fromarray(self.last[:, :, ::-1].copy(), "RGB").convert("RGBA")
        im.putalpha(self.mask)
        return im

    def draw(self, cv, t):
        c, e = self.c, self.env(t)
        a = ease_out((t - 0.02) / 0.4)
        k = 0.92 + 0.08 * a + 0.025 * (t / max(1, self.dur))  # gentle push-in
        cy = c.H * 0.54 + 30 * c.s * (1 - a)
        place(cv, self.shadow, c.W / 2, cy + 10, e * a, k)
        fr = self.frame(t)
        if fr is not None:
            place(cv, fr, c.W / 2, cy, e * a, k)
        if self.label:
            a2 = self.appear(t, 1, 2, start=0.2)
            place(cv, self.label, c.W / 2, cy - self.h * k / 2 - 10 * c.s, e * a2)

    def close(self):
        if self.gen is not None:
            try:
                self.gen.close()
            except Exception:
                pass


CLASSES = {"title": TitleScene, "keyword": KeywordScene, "bullets": BulletsScene, "compare": CompareScene,
           "stat": StatScene, "flow": FlowScene, "icon": IconScene, "timeline": TimelineScene, "quote": QuoteScene,
           "tool": ToolScene, "example": ExampleScene}


def validate(scene: dict) -> dict | None:
    """Clean an AI-provided scene; returns None when unusable."""
    typ = scene.get("type")
    d = scene.get("data") if isinstance(scene.get("data"), dict) else {k: v for k, v in scene.items() if k not in ("type", "start", "end", "s", "e")}
    if typ not in CLASSES:
        return None
    def s_(x, n=80):
        return str(x or "").strip()[:n]
    if typ == "title" and not d.get("title"):
        return None
    if typ == "keyword" and not d.get("text"):
        return None
    if typ in ("bullets", "timeline") and not d.get("items"):
        return None
    if typ == "flow" and len(d.get("steps") or []) < 2:
        return None
    if typ == "compare" and not (d.get("right") and d.get("left")):
        return None
    if typ == "stat" and not d.get("value"):
        return None
    if typ == "quote" and not d.get("text"):
        return None
    if typ == "tool" and not d.get("name"):
        return None
    for k in ("title", "subtitle", "text", "sub", "label", "name", "tagline", "value"):
        if k in d:
            d[k] = s_(d[k], 90)
    for k in ("items", "steps"):
        if k in d and isinstance(d[k], list):
            d[k] = [x if isinstance(x, dict) else s_(x, 70) for x in d[k]][:5]
    if d.get("icon") and d["icon"] not in _codepoints():
        d["icon"] = "auto_awesome"
    return {"type": typ, "data": d}


# ------------------------------------------------------------------ segment rendering

class _Bg:
    def __init__(self, W: int, H: int, brand: dict, work: Path):
        from .screen import background
        self.base = Image.open(background(W, H, brand.get("colors", {}), work / "mg_bg.png")).convert("RGBA")
        rng = np.random.default_rng(7)
        self.dots = [(rng.random() * W, rng.random() * H, 1.5 + rng.random() * 3, 0.2 + rng.random() * 0.5, rng.random() * 6.28)
                     for _ in range(40)]
        self.W, self.H = W, H

    def frame(self, t: float) -> Image.Image:
        im = self.base.copy()
        ly = Layer(im)
        d = ly.d
        for x, y, r, sp, ph in self.dots:
            yy = (y - t * 18 * sp) % self.H
            xx = x + math.sin(t * 0.6 + ph) * 12
            a = int(60 + 50 * math.sin(t * 1.3 + ph))
            d.ellipse([xx - r, yy - r, xx + r, yy + r], fill=(255, 255, 255, max(0, a)))
        ly.__exit__()
        return im


def render_segment(scenes: list[dict], duration: float, W: int, H: int, fps: float, brand: dict, out: Path,
                   src: str | None = None, progress=None) -> Path:
    """scenes: [{"type", "data", "s", "e"}] with s/e in seconds relative to the segment start."""
    out.parent.mkdir(parents=True, exist_ok=True)
    ctx = Ctx(W, H, fps, brand, src)
    bg = _Bg(W, H, brand, out.parent)
    built = []
    for sc in sorted(scenes, key=lambda x: x["s"]):
        cls = CLASSES.get(sc["type"])
        if not cls:
            continue
        try:
            built.append((sc["s"], sc["e"], cls(ctx, sc.get("data") or {}, sc["e"] - sc["s"])))
        except Exception as e:  # noqa: BLE001
            log.warning("scene %s failed to prepare: %s", sc.get("type"), e)
    frames = int(math.ceil(duration * fps))
    tmp = out.with_name(out.stem + ".part.mp4")
    cmd = [ffmpeg_path(), "-hide_banner", "-loglevel", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24",
           "-s", f"{W}x{H}", "-r", f"{fps:.5f}", "-i", "-", "-c:v", "libx264", "-preset", "veryfast", "-crf", "14",
           "-pix_fmt", "yuv420p", str(tmp)]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=subprocess.PIPE, **popen_kwargs())
    if progress is not None and hasattr(progress, "register_proc"):
        progress.register_proc(proc)
    try:
        for i in range(frames):
            t = i / fps
            cv = bg.frame(t)
            for s, e, scene in built:
                if s <= t < e:
                    scene.draw(cv, t - s)
            assert proc.stdin
            proc.stdin.write(cv.convert("RGB").tobytes())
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
    # RTL: icon on the right of the text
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
