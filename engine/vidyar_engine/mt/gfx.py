"""(ported from the skill) Drawing helpers: shaped Persian text (Raqm), rounded rects, shadows, alpha blits, easing, brand background, cards, pills."""
import re, os
import numpy as np, cv2
from PIL import Image, ImageDraw, ImageFont, ImageFilter

from ..config import assets_dir

W, H = 1920, 1080
_fc = {}
_FILES = {'laz': 'Lalezar-Regular.ttf', 'v9': 'Vazirmatn-Black.ttf', 'v8': 'Vazirmatn-ExtraBold.ttf',
          'v7': 'Vazirmatn-Bold.ttf', 'v6': 'Vazirmatn-Bold.ttf', 'v5': 'Vazirmatn-Medium.ttf'}


def font(kind, size):
    """kind: 'laz' = Lalezar, 'v5'..'v9' = Vazirmatn 500..900 (bundled fonts)."""
    key = (kind, size)
    if key not in _fc:
        path = os.environ.get('FONT_DIR', '').rstrip('/')
        fp = (path + '/' + _FILES[kind]) if path and os.path.exists(path + '/' + _FILES[kind]) else str(assets_dir() / 'fonts' / _FILES[kind])
        try:
            _fc[key] = ImageFont.truetype(fp, size, layout_engine=ImageFont.Layout.RAQM)
        except Exception:  # Raqm missing: basic layout (the app preloads FriBiDi, so this is only a safety net)
            _fc[key] = ImageFont.truetype(fp, size)
    return _fc[key]

AR = re.compile('[\u0600-\u06FF]')
YEL = (255, 210, 63); RED = (255, 64, 76); WHT = (255, 255, 255); PUR = (150, 90, 255); GRN = (61, 220, 151)
DARK = (24, 10, 40)

def _dir(t):
    return 'rtl' if AR.search(t) else 'ltr'

def text_rgba(text, kind, size, color, stroke=0, stroke_color=(0, 0, 0), shadow=0):
    f = font(kind, size)
    d = ImageDraw.Draw(Image.new('RGBA', (4, 4)))
    bb = d.textbbox((0, 0), text, font=f, direction=_dir(text), language='fa', stroke_width=stroke)
    pad = 6 + stroke + shadow * 2
    w, h = bb[2] - bb[0] + 2 * pad, bb[3] - bb[1] + 2 * pad
    im = Image.new('RGBA', (w, h), (0, 0, 0, 0))
    dd = ImageDraw.Draw(im)
    org = (pad - bb[0], pad - bb[1])
    if shadow:
        sh = Image.new('RGBA', (w, h), (0, 0, 0, 0))
        ImageDraw.Draw(sh).text(org, text, font=f, fill=(0, 0, 0, 170), direction=_dir(text), language='fa', stroke_width=stroke)
        sh = sh.filter(ImageFilter.GaussianBlur(shadow))
        im = Image.alpha_composite(im, sh); dd = ImageDraw.Draw(im)
    dd.text(org, text, font=f, fill=tuple(color) + (255,), direction=_dir(text), language='fa',
            stroke_width=stroke, stroke_fill=tuple(stroke_color) + (255,))
    return np.array(im)

def rich_rgba(segs, kind, size, gap=0):
    """segs: list of (text, color) in reading order; laid out right-to-left."""
    ims = [text_rgba(t, kind, size, c) for t, c in segs]
    h = max(i.shape[0] for i in ims); w = sum(i.shape[1] for i in ims) + gap * (len(ims) - 1)
    out = np.zeros((h, w, 4), np.uint8); x = w
    for im in ims:
        x -= im.shape[1]
        y = (h - im.shape[0]) // 2
        out[y:y + im.shape[0], x:x + im.shape[1]] = np.maximum(out[y:y + im.shape[0], x:x + im.shape[1]], im)
        x -= gap
    return out

def rrect_rgba(w, h, r, fill, outline=None, width=0, ss=2):
    im = Image.new('RGBA', (w * ss, h * ss), (0, 0, 0, 0))
    ImageDraw.Draw(im).rounded_rectangle((0, 0, w * ss - 1, h * ss - 1), r * ss, fill=fill, outline=outline, width=width * ss)
    return np.array(im.resize((w, h), Image.LANCZOS))

def rmask(w, h, r, ss=3):
    im = Image.new('L', (w * ss, h * ss), 0)
    ImageDraw.Draw(im).rounded_rectangle((0, 0, w * ss - 1, h * ss - 1), r * ss, fill=255)
    return np.array(im.resize((w, h), Image.LANCZOS)).astype(np.float32) / 255.0

def shadow_rgba(w, h, r, blur=26, alpha=150, spread=0):
    pad = blur * 3
    im = Image.new('RGBA', (w + 2 * pad, h + 2 * pad), (0, 0, 0, 0))
    ImageDraw.Draw(im).rounded_rectangle((pad - spread, pad - spread, pad + w + spread, pad + h + spread), r, fill=(0, 0, 0, alpha))
    return np.array(im.filter(ImageFilter.GaussianBlur(blur))), pad

def blit(dst, spr, x, y, op=1.0):
    if op <= 0.003: return
    x, y = int(round(x)), int(round(y))
    h, w = spr.shape[:2]
    x0, y0, x1, y1 = max(x, 0), max(y, 0), min(x + w, dst.shape[1]), min(y + h, dst.shape[0])
    if x1 <= x0 or y1 <= y0: return
    s = spr[y0 - y:y1 - y, x0 - x:x1 - x]
    a = s[..., 3:4].astype(np.float32) * (op / 255.0)
    d = dst[y0:y1, x0:x1]
    d[:] = (d * (1.0 - a) + s[..., :3] * a).astype(np.uint8)

def blit_c(dst, spr, cx, cy, op=1.0, sc=1.0, rot=0.0):
    """Blit centred at (cx, cy) with scale and rotation (degrees)."""
    if op <= 0.003 or sc <= 0.01: return
    if abs(sc - 1) > 1e-3 or rot:
        h, w = spr.shape[:2]
        if rot:
            M = cv2.getRotationMatrix2D((w / 2, h / 2), rot, sc)
            nw, nh = int(w * sc * 1.3) + 2, int(h * sc * 1.3) + 2
            M[0, 2] += nw / 2 - w / 2; M[1, 2] += nh / 2 - h / 2
            spr = cv2.warpAffine(spr, M, (nw, nh), flags=cv2.INTER_LINEAR, borderValue=(0, 0, 0, 0))
        else:
            spr = cv2.resize(spr, (max(1, int(w * sc)), max(1, int(h * sc))), interpolation=cv2.INTER_AREA if sc < 1 else cv2.INTER_LINEAR)
    h, w = spr.shape[:2]
    blit(dst, spr, cx - w / 2, cy - h / 2, op)

def clamp01(x): return max(0.0, min(1.0, x))
def ease_out(x): x = clamp01(x); return 1 - (1 - x) ** 3
def ease_io(x): x = clamp01(x); return 4 * x ** 3 if x < .5 else 1 - (-2 * x + 2) ** 3 / 2
def ease_back(x):
    x = clamp01(x); c1 = 1.70158; c3 = c1 + 1
    return 1 + c3 * (x - 1) ** 3 + c1 * (x - 1) ** 2

def env(t, t0, t1, fin=0.35, fout=0.25):
    """Opacity envelope 0..1 for an element visible in [t0, t1]."""
    if t < t0 or t > t1: return 0.0
    return min(ease_out((t - t0) / fin), ease_out((t1 - t) / fout))

def background(seed=1):
    """mohtips dark-purple gradient with soft glows."""
    y = np.linspace(0, 1, H, dtype=np.float32)[:, None, None]
    top = np.array([16, 5, 30], np.float32); bot = np.array([30, 9, 50], np.float32)
    img = np.repeat(top * (1 - y) + bot * y, W, axis=1)
    yy, xx = np.mgrid[0:H, 0:W].astype(np.float32)
    for cx, cy, r, col, a in [(260, 160, 780, (120, 40, 210), .40), (1720, 980, 720, (170, 30, 150), .28), (1000, 560, 1100, (60, 20, 110), .25)]:
        g = np.exp(-((xx - cx) ** 2 + (yy - cy) ** 2) / (2 * (r / 2) ** 2))[..., None] * a
        img = img * (1 - g) + np.array(col, np.float32) * g
    rng = np.random.default_rng(seed)
    img += rng.normal(0, 1.2, img.shape).astype(np.float32)
    return np.clip(img, 0, 255).astype(np.uint8)

def blit4(dst, spr, x, y):
    """Alpha-over onto an RGBA destination."""
    h, w = spr.shape[:2]
    d = dst[y:y + h, x:x + w].astype(np.float32); s = spr[:d.shape[0], :d.shape[1]].astype(np.float32)
    sa = s[..., 3:4] / 255.0; da = d[..., 3:4] / 255.0
    oa = sa + da * (1 - sa)
    oc = (s[..., :3] * sa + d[..., :3] * da * (1 - sa)) / np.maximum(oa, 1e-6)
    dst[y:y + h, x:x + w] = np.concatenate([oc, oa * 255], -1).astype(np.uint8)

def card_rgba(title, value, sub, accent, w=380, vsize=78, tsize=30, k=1.0):
    """Info card: small title, big value (Lalezar if Persian), sub line; dark fill, accent outline + bar. k = scale."""
    q = lambda x: max(1, int(round(x * k)))
    t = text_rgba(title, 'v7', q(tsize), (225, 215, 240)) if title else None
    v = text_rgba(value, 'laz' if AR.search(value) else 'v9', q(vsize), accent) if value else None
    s = text_rgba(sub, 'v6', q(tsize - 4), (200, 190, 220)) if sub else None
    parts = [p for p in (t, v, s) if p is not None] or [text_rgba(' ', 'v7', q(tsize), WHT)]
    w = max(q(w), max(p.shape[1] for p in parts) + q(50))
    h = sum(p.shape[0] for p in parts) + q(36)
    out = rrect_rgba(w, h, q(24), (20, 8, 36, 236), outline=tuple(accent) + (255,), width=q(3))
    blit4(out, rrect_rgba(q(8), h - q(40), q(4), tuple(accent) + (255,)), w - q(22), q(20))
    y = q(16)
    for p in parts:
        blit4(out, p, (w - q(14) - p.shape[1]) // 2, y); y += p.shape[0]
    return out

def pill_rgba(text, dot=YEL, size=30, h=60, fill=(18, 7, 32, 235), k=1.0):
    """Dark capsule with a coloured dot on the right (RTL) — chapter/label pill. k = scale."""
    q = lambda x: max(1, int(round(x * k)))
    t = text_rgba(text, 'v7', q(size), WHT)
    h = q(h)
    w = t.shape[1] + q(80)
    out = rrect_rgba(w, h, h // 2, fill, outline=(255, 255, 255, 40), width=q(2))
    blit4(out, rrect_rgba(q(16), q(16), q(8), tuple(dot) + (255,)), w - q(34), (h - q(16)) // 2)
    blit4(out, t, w - q(50) - t.shape[1], (h - t.shape[0]) // 2 + 1)
    return out


def _rgb(hx):
    hx = str(hx).lstrip('#')
    return np.array([int(hx[i:i + 2], 16) for i in (0, 2, 4)], np.float32)


def background_spec(w, h, bg, seed=1):
    """Brand background of any size from a spec {style: glow|linear|radial|mesh, top, bottom, glow1..3}.
    Computed small and upscaled (smooth gradients), light grain against banding."""
    lw, lh = 480, 270
    y = np.linspace(0, 1, lh, dtype=np.float32)[:, None, None]
    top, bot = _rgb(bg.get('top', '#10051E')), _rgb(bg.get('bottom', '#1E0932'))
    img = np.repeat(top * (1 - y) + bot * y, lw, axis=1)
    yy, xx = np.mgrid[0:lh, 0:lw].astype(np.float32)
    xx, yy = xx * (1920 / lw), yy * (1080 / lh)
    g1, g2, g3 = (_rgb(bg.get(k, '#000000')) for k in ('glow1', 'glow2', 'glow3'))
    st = bg.get('style', 'glow')
    if st == 'glow':
        glows = [(260, 160, 780, g1, .40), (1720, 980, 720, g2, .28), (1000, 560, 1100, g3, .25)]
    elif st == 'radial':
        glows = [(960, 480, 1300, g1, .45), (960, 1080, 900, g3, .25)]
    elif st == 'mesh':
        glows = [(0, 0, 900, g1, .45), (1920, 0, 900, g2, .35), (1920, 1080, 900, g3, .35), (0, 1080, 900, g2, .25)]
    else:
        glows = [(1920, 0, 1600, g1, .18)]
    for cx, cy, r, col, a in glows:
        gg = np.exp(-((xx - cx) ** 2 + (yy - cy) ** 2) / (2 * (r / 2) ** 2))[..., None] * a
        img = img * (1 - gg) + col * gg
    big = cv2.resize(np.clip(img, 0, 255).astype(np.uint8), (w, h), interpolation=cv2.INTER_CUBIC)
    rng = np.random.default_rng(seed)
    noise = rng.integers(-2, 3, size=(h, w, 1), dtype=np.int16)
    return np.clip(big.astype(np.int16) + noise, 0, 255).astype(np.uint8)
