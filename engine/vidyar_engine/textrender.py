"""Persian-correct text & frame graphics with Pillow + Raqm (HarfBuzz shaping, FriBiDi).

Everything drawn on the video (subtitles, titles, lower thirds, pills, frames, shadows, outro buttons) is
rendered here as transparent PNGs and composited by FFmpeg. Lines are laid out word by word so the
active word can be highlighted (karaoke) while Persian/Latin/number runs keep the correct order.
"""
from __future__ import annotations

import logging
import os
import sys
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont, features

from .config import IS_WIN, fonts_dir
from .persian import is_persian, normalize

log = logging.getLogger("vidyar.text")

WEIGHTS = ["Black", "ExtraBold", "Bold", "Medium", "Regular"]
FAMILIES = ["Vazirmatn", "Lalezar"]


def _prepare_dll_path() -> None:
    """FriBiDi (needed by Raqm on Windows/macOS) is shipped next to the engine executable."""
    dirs = [Path(sys.executable).parent, Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent))]
    for d in dirs:
        os.environ["PATH"] = str(d) + os.pathsep + os.environ.get("PATH", "")
        if IS_WIN and hasattr(os, "add_dll_directory"):
            try:
                os.add_dll_directory(str(d))
            except Exception:
                pass


_prepare_dll_path()


@lru_cache(maxsize=1)
def status() -> dict:
    ok = bool(features.check("raqm"))
    return {"raqm": ok, "fribidi": features.version("fribidi") if ok else None,
            "harfbuzz": features.version("harfbuzz") if ok else None,
            "pillow": Image.__version__ if hasattr(Image, "__version__") else None}


def raqm_ok() -> bool:
    return status()["raqm"]


def font_path(family: str = "Vazirmatn", weight: str = "Black") -> Path:
    d = fonts_dir()
    if family.lower().startswith("lalezar"):
        return d / "Lalezar-Regular.ttf"
    if family.lower().startswith("vazir"):
        w = weight if weight in WEIGHTS else "Bold"
        return d / f"Vazirmatn-{w}.ttf"
    # any other installed font file path
    p = Path(family)
    return p if p.exists() else d / "Vazirmatn-Bold.ttf"


@lru_cache(maxsize=64)
def font(family: str, weight: str, size: int) -> ImageFont.FreeTypeFont:
    engine = ImageFont.Layout.RAQM if raqm_ok() else ImageFont.Layout.BASIC
    return ImageFont.truetype(str(font_path(family, weight)), max(6, int(size)), layout_engine=engine)


def rgba(color: str, alpha: float | None = None) -> tuple[int, int, int, int]:
    h = (color or "#FFFFFF").lstrip("#")
    r, g, b = int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
    a = int(h[6:8], 16) if len(h) == 8 else 255
    if alpha is not None:
        a = int(255 * alpha)
    return r, g, b, a


def _dir(tok: str) -> str:
    return "rtl" if is_persian(tok) else "ltr"


def _tok_width(f: ImageFont.FreeTypeFont, tok: str) -> float:
    kw = {"direction": _dir(tok)} if raqm_ok() else {}
    return f.getlength(tok, **kw)


def layout(tokens: list[str], f: ImageFont.FreeTypeFont, rtl: bool) -> tuple[list[tuple[int, float, float]], float]:
    """Visual placement of tokens: returns [(token_index, x, width)] and line width.

    Simple bidi: in an RTL line, consecutive non-Persian tokens (Latin words, numbers) form an LTR run
    that keeps its internal left-to-right order; runs are placed right to left.
    """
    space = f.getlength(" ")
    widths = [_tok_width(f, t) for t in tokens]
    total = sum(widths) + space * max(0, len(tokens) - 1)
    out: list[tuple[int, float, float]] = []
    if not rtl:
        x = 0.0
        for i, w in enumerate(widths):
            out.append((i, x, w))
            x += w + space
        return out, total
    runs: list[list[int]] = []
    for i, t in enumerate(tokens):
        if is_persian(t) or not runs or is_persian(tokens[runs[-1][-1]]):
            runs.append([i])
        else:
            runs[-1].append(i)
    x = total
    for run in runs:
        rw = sum(widths[i] for i in run) + space * (len(run) - 1)
        left = x - rw
        cx = left
        for i in run:
            out.append((i, cx, widths[i]))
            cx += widths[i] + space
        x = left - space
    return out, total


def wrap(tokens: list[str], f: ImageFont.FreeTypeFont, max_w: float, max_lines: int = 2) -> list[list[int]]:
    """Split token indices into balanced lines that fit max_w."""
    space = f.getlength(" ")
    widths = [_tok_width(f, t) for t in tokens]
    total = sum(widths) + space * max(0, len(tokens) - 1)
    if total <= max_w or len(tokens) < 2:
        return [list(range(len(tokens)))]
    if max_lines >= 2:
        best, score = None, 1e18
        acc = 0.0
        for k in range(1, len(tokens)):
            acc += widths[k - 1] + (space if k > 1 else 0)
            w1, w2 = acc, total - acc - space
            s = abs(w1 - w2) + (0 if max(w1, w2) <= max_w else 1e9)
            if s < score:
                best, score = k, s
        if score < 1e9 or max_lines == 2:
            return [list(range(best)), list(range(best, len(tokens)))]
    lines, cur, cw = [], [], 0.0
    for i, w in enumerate(widths):
        if cur and cw + space + w > max_w:
            lines.append(cur)
            cur, cw = [], 0.0
        cw = cw + (space if cur else 0) + w
        cur.append(i)
    if cur:
        lines.append(cur)
    return lines


def _shadow(img: Image.Image, color: str, dx: int, dy: int, blur: float, opacity: float) -> Image.Image:
    a = img.getchannel("A")
    sh = Image.new("RGBA", img.size, rgba(color, 0))
    sh.putalpha(a.point(lambda v: int(v * opacity)))
    r, g, b, _ = rgba(color)
    solid = Image.new("RGBA", img.size, (r, g, b, 255))
    solid.putalpha(sh.getchannel("A"))
    solid = solid.filter(ImageFilter.GaussianBlur(blur)) if blur > 0 else solid
    out = Image.new("RGBA", img.size, (0, 0, 0, 0))
    out.alpha_composite(solid, (dx, dy))
    out.alpha_composite(img)
    return out


def text_block(text: str, *, family: str = "Vazirmatn", weight: str = "Black", size: int = 60, color: str = "#FFFFFF",
               highlight: str = "#FFD400", active: int | None = None, stroke: float = 0, stroke_color: str = "#000000",
               shadow: bool = True, shadow_color: str = "#000000", box: str | None = None, box_radius: int = 14,
               max_width: int = 1600, max_lines: int = 2, line_gap: float = 1.0, align: str = "center",
               tokens: list[str] | None = None) -> Image.Image:
    """Render (possibly multi-line) text to a tight RGBA image. `active` = token index to highlight."""
    text = normalize(text, fix_zwnj=False) if text else ""
    toks = tokens if tokens is not None else text.split()
    if not toks:
        return Image.new("RGBA", (2, 2), (0, 0, 0, 0))
    f = font(family, weight, size)
    rtl = is_persian(" ".join(toks))
    sw = int(round(stroke))
    lines = wrap(toks, f, max_width - 2 * sw, max_lines)
    asc, desc = f.getmetrics()
    lh = int((asc + desc) * line_gap)
    placed = [layout([toks[i] for i in ln], f, rtl) for ln in lines]
    width = int(max(w for _, w in placed)) + 2 * sw
    pad = int(size * 0.35) if box else 0
    sh_pad = int(size * 0.18) if shadow else 0
    W = width + 2 * (pad + sh_pad) + 4
    H = lh * len(lines) + 2 * (pad + sh_pad) + int(desc * 0.3) + 4
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    for li, (ln, (pos, lw)) in enumerate(zip(lines, placed)):
        off_x = pad + sh_pad + sw + 2 + ((width - 2 * sw - lw) / 2 if align == "center" else (width - 2 * sw - lw) if (align == "right" or (align == "start" and rtl)) else 0)
        y = pad + sh_pad + 2 + li * lh
        if box:
            d.rounded_rectangle([off_x - pad, y - pad * 0.35, off_x + lw + pad, y + lh + pad * 0.2], radius=box_radius, fill=rgba(box))
        for k, x, _w in pos:
            ti = ln[k]
            tok = toks[ti]
            kw = {"direction": _dir(tok), "language": "fa" if _dir(tok) == "rtl" else "en"} if raqm_ok() else {}
            fill = rgba(highlight) if active is not None and ti == active else rgba(color)
            d.text((off_x + x, y), tok, font=f, fill=fill, stroke_width=sw, stroke_fill=rgba(stroke_color), **kw)
    if shadow:
        img = _shadow(img, shadow_color, max(1, size // 22), max(2, size // 16), size / 14, 0.75)
    bbox = img.getbbox()
    return img.crop(bbox) if bbox else img


def pill(text: str, *, bg: str = "#FFD400", color: str = "#1A1033", family: str = "Vazirmatn", weight: str = "Black",
         size: int = 58, pad_x: float = 0.9, pad_y: float = 0.42, shadow: bool = True) -> Image.Image:
    t = text_block(text, family=family, weight=weight, size=size, color=color, shadow=False, max_lines=1, max_width=4000)
    px, py = int(size * pad_x), int(size * pad_y)
    w, h = t.width + 2 * px, t.height + 2 * py
    sp = int(size * 0.3) if shadow else 0
    img = Image.new("RGBA", (w + 2 * sp, h + 2 * sp), (0, 0, 0, 0))
    ImageDraw.Draw(img).rounded_rectangle([sp, sp, sp + w, sp + h], radius=h // 2, fill=rgba(bg))
    img.alpha_composite(t, (sp + px, sp + py))
    if shadow:
        img = _shadow(img, "#000000", 0, sp // 2, sp / 2, 0.55)
    return img


# ------------------------------------------------------------------ frames (rounded windows + shadows)

def _rounded(w: int, h: int, r: float, fill=255, ss: int = 3) -> Image.Image:
    m = Image.new("L", (w * ss, h * ss), 0)
    ImageDraw.Draw(m).rounded_rectangle([0, 0, w * ss - 1, h * ss - 1], radius=int(r * ss), fill=fill)
    return m.resize((w, h), Image.LANCZOS)


def frame_assets(w: int, h: int, radius: float, out_dir: Path, name: str, circle: bool = False, border: int = 0,
                 border_color: str = "#FFFFFF", shadow_blur: int = 18, shadow_opacity: float = 0.55) -> dict:
    """Mask, border and drop-shadow PNGs for a rounded video window."""
    out_dir.mkdir(parents=True, exist_ok=True)
    r = min(w, h) / 2 if circle else radius
    mask = _rounded(w, h, r)
    mp = out_dir / f"{name}_mask.png"
    mask.save(mp)
    res = {"mask": mp, "border": None, "shadow": None, "shadow_pad": 0}
    if border > 0:
        ring = Image.new("RGBA", (w, h), rgba(border_color))
        inner = _rounded(w - 2 * border, h - 2 * border, max(0, r - border))
        a = mask.copy()
        a.paste(0, (border, border), inner)
        ring.putalpha(a)
        bp = out_dir / f"{name}_border.png"
        ring.save(bp)
        res["border"] = bp
    if shadow_blur > 0:
        pad = shadow_blur * 2
        sh = Image.new("RGBA", (w + 2 * pad, h + 2 * pad), (0, 0, 0, 0))
        a = Image.new("L", sh.size, 0)
        a.paste(mask.point(lambda v: int(v * shadow_opacity)), (pad, pad + shadow_blur // 3))
        sh.putalpha(a.filter(ImageFilter.GaussianBlur(shadow_blur)))
        spth = out_dir / f"{name}_shadow.png"
        sh.save(spth)
        res["shadow"], res["shadow_pad"] = spth, pad
    return res


# ------------------------------------------------------------------ subtitle track (concat of PNG states)

def _concat_escape(p: Path) -> str:
    return str(p).replace("\\", "/").replace("'", "'\\''")


def subtitle_track(cues: list[dict], W: int, style: dict, scale: float, out_dir: Path, max_width_ratio: float = 0.86,
                   progress=None) -> tuple[Path, int] | None:
    """Render cues (output timeline, with optional word timings) to PNGs + an ffconcat list.

    All frames share the same size (W x band_h) so FFmpeg overlays one constant-size stream.
    Returns (concat_path, band_height) or None.
    """
    if not cues:
        return None
    out_dir.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("s*.png"):
        old.unlink(missing_ok=True)
    size = int(style.get("size", 58) * scale)
    max_lines = int(style.get("max_lines", 2))
    common = dict(family=style.get("font", "Vazirmatn"), weight=style.get("weight", "Black"), size=size,
                  color=style.get("color", "#FFFFFF"), highlight=style.get("highlight", "#FFD400"),
                  stroke=float(style.get("outline", 3)) * scale, stroke_color=style.get("outline_color", "#000000"),
                  shadow=bool(style.get("shadow", 1)), box=(style.get("box_color", "#000000AA") if style.get("box") else None),
                  max_width=int(W * max_width_ratio), max_lines=max_lines)
    band_h = int(size * 1.5 * max_lines + size * 0.7)
    karaoke = bool(style.get("karaoke"))
    states: list[tuple[float, float, Image.Image]] = []
    for ci, c in enumerate(cues):
        toks = c["text"].split()
        words = c.get("words") or []
        if karaoke and words and len(words) == len(toks):
            for i, w in enumerate(words):
                s = c["s"] if i == 0 else w["s"]
                e = words[i + 1]["s"] if i + 1 < len(words) else c["e"]
                if e - s > 0.01:
                    states.append((s, e, text_block("", tokens=toks, active=i, **common)))
        else:
            states.append((c["s"], c["e"], text_block(c["text"], **common)))
        if progress is not None and ci % 25 == 0:
            progress.update(ci / len(cues), "ساخت تصویر زیرنویس‌ها")
    blank = out_dir / "s_blank.png"
    Image.new("RGBA", (W, band_h), (0, 0, 0, 0)).save(blank)
    lines = ["ffconcat version 1.0"]
    t = 0.0
    for n, (s, e, im) in enumerate(states):
        if s > t + 0.001:
            lines += [f"file '{_concat_escape(blank)}'", f"duration {s - t:.4f}"]
        canvas = Image.new("RGBA", (W, band_h), (0, 0, 0, 0))
        im = im if im.width <= W else im.resize((W, int(im.height * W / im.width)))
        canvas.alpha_composite(im, ((W - im.width) // 2, max(0, (band_h - im.height) // 2)))
        p = out_dir / f"s{n:06d}.png"
        canvas.save(p, compress_level=1)
        lines += [f"file '{_concat_escape(p)}'", f"duration {max(0.001, e - max(s, t)):.4f}"]
        t = max(t, e)
    lines += [f"file '{_concat_escape(blank)}'", "duration 1.0", f"file '{_concat_escape(blank)}'"]
    cp = out_dir / "subs.ffconcat"
    cp.write_text("\n".join(lines) + "\n", "utf-8")
    return cp, band_h
