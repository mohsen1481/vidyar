"""Step 5a - the mohtips compositor, 1920x1080 @ 30 fps (the skill's render.py, values from the project's plan).

Modes per source second: intro (full-screen face + titles + b-roll windows), main (screen window + small face
frame + chapter pill + cards + zooms), talk (full-screen face + side cards), outro (full-screen face + Like/Sub/Bell),
plus full-screen 'mg' inserts of the uploaded video. 10-frame crossfades between modes. Rendered in 600-frame
chunks; a chunk is only rendered again when something that is visible in it changed.
"""
from __future__ import annotations

import hashlib
import json
import os
import subprocess as sp

import cv2
import numpy as np

from .. import config
from ..ffmpeg_utils import ffmpeg_path, popen_kwargs
from . import plan as P
from . import work
from .gfx import (GRN, H, PUR, RED, WHT, YEL, W, background, blit, blit4, blit_c, card_rgba, clamp01, ease_back, ease_io,
                  ease_out, env, pill_rgba, rich_rgba, rmask, rrect_rgba, shadow_rgba, text_rgba)

FPS, TAILF, XF, CH = P.FPS, P.TAILF, P.XF, P.CH
COL = dict(YEL=YEL, RED=RED, GRN=GRN, PUR=PUR, WHT=WHT)

# ---------------- layout (render.py)
WX, WY, WW, WH, WR = 32, 110, 1600, 860, 22     # screen window
FX, FY, FW, FH, FR = 1652, 650, 240, 320, 20    # small portrait face frame, bottom-right
P_LIKE, P_SUB, P_BELL = (600, 905), (960, 905), (1320, 905)


def make_bg(rects, watermark: str):
    bg = background(1).copy()
    for (x, y, w, h, r) in rects:
        s, pad = shadow_rgba(w, h, r, 24, 170)
        blit(bg, s, x - pad, y - pad + 10)
    if watermark:
        blit(bg, rrect_rgba(14, 14, 7, YEL + (255,)), 44, 56, 0.95)
        blit(bg, rich_rgba([(watermark, WHT)], "v8", 30), 64, 44, 0.85)
    return bg


def ring_parts(w, h, r, col, width):
    ring = rrect_rgba(w, h, r, None, outline=col, width=width)
    k = r + 3
    return [(ring[:k], 0, 0), (ring[h - k:], 0, h - k), (ring[k:h - k, :width + 2], 0, k), (ring[k:h - k, w - width - 2:], w - width - 2, k)]


class Frame:
    """Rounded window with a ring; place() masks only the corners (fast)."""

    def __init__(s, w, h, r, col=(255, 255, 255, 45), width=2):
        s.w, s.h = w, h
        s.m = rmask(w, h, r)[..., None]
        s.k = r + 2
        s.ring = ring_parts(w, h, r, col, width)

    def place(s, out, img, x, y, op=1.0):
        k, w, h = s.k, s.w, s.h
        reg = out[y:y + h, x:x + w]
        if op < 1:
            reg[:] = (reg * (1 - s.m * op) + img * (s.m * op)).astype(np.uint8)
        else:
            corners = [(slice(0, k), slice(0, k)), (slice(0, k), slice(w - k, w)), (slice(h - k, h), slice(0, k)), (slice(h - k, h), slice(w - k, w))]
            saved = [reg[c].copy() for c in corners]
            reg[:] = img
            for c, b in zip(corners, saved):
                m = s.m[c]
                reg[c] = (b * (1 - m) + reg[c] * m).astype(np.uint8)
        for (spr, ox, oy) in s.ring:
            blit(out, spr, x + ox, y + oy, op)


class Dec:
    """Raw RGB frames from ffmpeg; a negative start (face cam started later) repeats the first frame."""

    def __init__(s, path, ss, n, vf, w, h):
        s.sz = w * h * 3
        s.w, s.h = w, h
        s.last = None
        s.hold = int(round(max(0.0, -ss) * FPS))
        s.p = sp.Popen([ffmpeg_path(), "-v", "error", "-ss", f"{max(ss, 0):.3f}", "-i", path, "-frames:v", str(max(1, n)), "-an",
                        "-vf", vf, "-f", "rawvideo", "-pix_fmt", "rgb24", "-"], stdout=sp.PIPE, stderr=sp.DEVNULL, bufsize=s.sz * 2,
                       **popen_kwargs())

    def read(s):
        if s.hold > 0 and s.last is not None:
            s.hold -= 1
            return s.last
        b = s.p.stdout.read(s.sz)
        if len(b) == s.sz:
            s.last = np.frombuffer(b, np.uint8).reshape(s.h, s.w, 3)
        elif s.last is None:
            s.last = np.zeros((s.h, s.w, 3), np.uint8)
        if s.hold > 0:
            s.hold -= 1
        return s.last

    def close(s):
        try:
            s.p.kill()
            s.p.wait()
        except Exception:
            pass


def _icon(path: str, sz: int):
    if path and os.path.exists(path):
        im = cv2.imread(path, cv2.IMREAD_UNCHANGED)
        if im is not None:
            if im.ndim == 2:
                im = cv2.cvtColor(im, cv2.COLOR_GRAY2BGRA)
            elif im.shape[2] == 3:
                im = cv2.cvtColor(im, cv2.COLOR_BGR2BGRA)
            im = cv2.cvtColor(im, cv2.COLOR_BGRA2RGBA)
            return cv2.resize(im, (sz, sz), interpolation=cv2.INTER_AREA)
    return None


def _default_like(sz: int):
    from ..motion import icon_badge
    im = icon_badge("thumb_up", sz, "#1E88E5", "#FFFFFF", glow=False)
    return cv2.resize(np.array(im.convert("RGBA")), (sz, sz), interpolation=cv2.INTER_AREA)


def _pil_np(im, sz):
    return cv2.resize(np.array(im.convert("RGBA")), (sz, sz), interpolation=cv2.INTER_AREA)


class Comp:
    def __init__(self, p: dict):
        mt = P.ensure(p)
        self.p, self.pl = p, mt["plan"]
        pl = self.pl
        self.segs = P.build_segments(pl, mt["sil"])
        self.tl = P.TL(self.segs)
        T = self.T = self.tl.s2t
        self.SCR = work.screen_src(p)["path"]
        self.FAC = work.need_face(p)["path"]
        self.MGF = pl.get("mg_file") or ""
        self.rows = int(pl.get("screen_rows") or 1032)
        from .sync import facetrack
        self.FT = np.array(facetrack(p))
        self.intro_end, self.out_src = pl["intro_end"], pl["out_src"]
        self.talk_src = [(t["s"], t["e"]) for t in pl["talk"]]
        vert = pl.get("vert")
        self.VCROP = tuple(vert["crop"]) if vert else (656, 0, 608, 1040)
        self.VW = int(round(self.VCROP[2] * WH / self.VCROP[3])) // 2 * 2
        self.VX, self.VY = WX + (WW - self.VW) // 2, WY
        wm = pl.get("watermark", "mohtips")
        self.BG_MAIN = make_bg([(WX, WY, WW, WH, WR), (FX, FY, FW, FH, FR)], wm)
        self.BG_VERT = make_bg([(self.VX, self.VY, self.VW, WH, WR), (FX, FY, FW, FH, FR)], wm)
        self.WIN = Frame(WW, WH, WR)
        self.VWIN = Frame(self.VW, WH, WR, (255, 210, 63, 120), 3)
        self.FACEF = Frame(FW, FH, FR, (255, 255, 255, 230), 3)
        self.BWIN = Frame(WW, WH, WR, (255, 255, 255, 60), 2)
        self.CHAP = [(T(c["s"]), T(c["e"]), pill_rgba(c["text"], YEL)) for c in pl["chapters"] if c.get("text")]
        self.ZOOMS = [(T(z["s"]), T(z["e"]), z["cx"], z["cy"], z["z"]) for z in pl["zooms"]]
        self.CARDS = [(T(c["s"]), T(c["e"]), c.get("y", 120), card_rgba(c["title"], c["value"], c["sub"], COL.get(c["color"], YEL), w=236, vsize=50, tsize=22))
                      for c in pl["cards"]]
        self.TCARDS = [(T(c["s"]), T(c["e"]), c.get("side", "R"), card_rgba(c["title"], c["value"], c["sub"], COL.get(c["color"], YEL), w=int(c.get("w", 420))))
                       for c in pl["tcards"]]
        self.TALK_T = [(T(a), T(b)) for a, b in self.talk_src]
        self.BROLL = [(round(T(b["s"]) * FPS), round(T(b["e"]) * FPS), b["kind"], float(b["src"]), tuple(b["crop"]), pill_rgba(b["label"], RED) if b.get("label") else None)
                      for b in pl["broll"] if b["kind"] != "mg" or self.MGF]
        self.TITLE1 = text_rgba(pl["title1"], "laz", 112, YEL, shadow=8) if pl.get("title1") else None
        self.TITLE2 = text_rgba(pl["title2"], "laz", 62, WHT, shadow=6) if pl.get("title2") else None
        yy = np.linspace(0, 1, 460, dtype=np.float32)[:, None]
        self.GRAD = np.zeros((460, W, 4), np.uint8)
        self.GRAD[..., 3] = (np.clip(yy * 1.1, 0, 1) ** 1.4 * 190).astype(np.uint8).repeat(W, 1)
        spl = pl.get("sample_pill") or {}
        self.SAMPLE = pill_rgba(spl["text"], RED, 34, 70) if spl.get("text") else None
        self.T_SAMPLE = (T(spl.get("s", 0)), T(self.intro_end))
        self.T_INTRO = T(self.intro_end)
        brand = config.load_settings()["brand"]
        from ..outro import _draw_bell, _draw_cursor
        self.THUMB = _icon(brand.get("like_icon", ""), 170)
        if self.THUMB is None:
            self.THUMB = _default_like(170)
        self.BELL = _icon(brand.get("bell_icon", ""), 170)
        if self.BELL is None:
            self.BELL = _pil_np(_draw_bell(170, "#FFD400"), 170)
        self.CURSOR = _icon(brand.get("cursor_icon", ""), 96)
        if self.CURSOR is None:
            self.CURSOR = _pil_np(_draw_cursor(96), 96)
        self.SUB1, self.SUB2 = self._sub("SUBSCRIBE", (225, 25, 40)), self._sub("SUBSCRIBED", (70, 66, 82))
        O = pl["outro"]
        self.COMMENT = pill_rgba(O.get("comment_text") or "", YEL, 34, 70) if O.get("comment_text") else None
        self.T_OUT0 = T(self.out_src)
        self.T_LIKE, self.T_SUB, self.T_BELL, self.T_COM = T(O["like"]), T(O["sub"]), T(O["bell"]), T(O["comment"])
        self.T_END = self.tl.t_end
        self.MG_LAST = self.mg_still(float(pl["mg_dur"]) - 0.05) if (self.MGF and self.tl.mg_ranges) else None
        self.MG_ENDS = {e for _, e in self.tl.mg_ranges}
        self.VB = [round(T(vert["s"]) * FPS)] if vert else []
        from ..ffmpeg_utils import probe
        self.MEDIA = []
        for m in pl.get("media") or []:
            if not os.path.exists(m.get("path", "")):
                continue
            dims = None
            if m.get("kind") == "video":
                try:
                    pr = probe(m["path"])
                    w0, h0 = int(pr.get("width") or 1280), int(pr.get("height") or 720)
                    k = 1280 / max(w0, h0)
                    dims = (max(2, int(w0 * k)) // 2 * 2, max(2, int(h0 * k)) // 2 * 2)
                except Exception:
                    continue
            self.MEDIA.append((T(m["s"]), T(m["e"]), m, pill_rgba(m["label"], RED) if m.get("label") else None, dims))
        self._bounds()
        self._frozen: dict = {}

    # ---------------- helpers
    def _sub(self, txt, col):
        b = rrect_rgba(430, 108, 54, col + (255,), outline=(255, 255, 255, 80), width=2)
        tt = text_rgba(txt, "v9", 48, WHT)
        blit4(b, tt, (430 - tt.shape[1]) // 2, (108 - tt.shape[0]) // 2)
        return b

    def src_mode(self, s):
        if s < self.intro_end:
            return "intro"
        if s >= self.out_src:
            return "outro"
        for a, b in self.talk_src:
            if a <= s < b:
                return "talk"
        return "main"

    def dsync(self, s):
        return P.dsync(self.pl, s)

    def face_pos(self, tf):
        FT = self.FT
        m = np.abs(FT[:, 0] - tf) < 20
        if m.sum() < 3:
            m = np.abs(FT[:, 0] - tf) < 60
        if m.sum() == 0:
            m = np.ones(len(FT), bool)
        return float(np.median(FT[m, 1])), float(np.median(FT[m, 2]))

    def face_full(self, img, tf, S):
        """Full-screen face, subject centred (head at ~42% height), slow push-in via S."""
        cx, cy = self.face_pos(tf)
        w, h = 1920 / S, 1080 / S
        x0 = min(max(cx - w / 2, 0), 1920 - w)
        y0 = min(max(cy - 0.42 * h, 0), 1080 - h)
        return cv2.resize(img[int(y0):int(y0 + h), int(x0):int(x0 + w)], (1920, 1080), interpolation=cv2.INTER_LINEAR)

    def face_small(self, img, tf):
        """600x800 portrait crop centred on the face -> 240x320."""
        cx, cy = self.face_pos(tf)
        x0 = int(min(max(cx - 300, 0), 1320))
        y0 = int(min(max(cy - 330, 0), 280))
        return cv2.resize(img[y0:y0 + 800, x0:x0 + 600], (FW, FH), interpolation=cv2.INTER_AREA)

    def side_card(self, out, spr, t, a, b, y, side):
        op = env(t, a, b, .4, .3)
        if op <= 0:
            return
        dx = 70 * (1 - ease_out((t - a) / .45))
        blit(out, spr, 80 - dx if side == "L" else W - 80 - spr.shape[1] + dx, y, op)

    def zoom_rect(self, t):
        rows = self.rows
        base = np.array([0, 0, 1920, rows], np.float32)
        for a, b, cx, cy, z in self.ZOOMS:
            if a <= t <= b:
                p = min(ease_io((t - a) / .6), ease_io((b - t) / .6))
                w, h = 1920 / z, rows / z
                x0 = min(max(cx - w / 2, 0), 1920 - w)
                y0 = min(max(cy - h / 2, 0), rows - h)
                return base + (np.array([x0, y0, w, h], np.float32) - base) * p
        return base

    def is_vert(self, t):
        v = self.pl.get("vert")
        return bool(v) and self.T(v["s"]) <= t < self.T(v["e"])

    # ---------------- layouts
    def main_layout(self, t, scr, fsm, force_vert=None):
        vert = self.is_vert(t) if force_vert is None else force_vert
        if vert:
            out = self.BG_VERT.copy()
            x, y, w, h = self.VCROP
            self.VWIN.place(out, cv2.resize(scr[y:y + h, x:x + w], (self.VW, WH), interpolation=cv2.INTER_AREA), self.VX, self.VY)
        else:
            out = self.BG_MAIN.copy()
            x0, y0, w, h = self.zoom_rect(t)
            crop = scr[int(y0):int(y0 + h), int(x0):int(x0 + w)]
            self.WIN.place(out, cv2.resize(crop, (WW, WH), interpolation=cv2.INTER_AREA if w > WW else cv2.INTER_CUBIC), WX, WY)
        self.FACEF.place(out, fsm, FX, FY)
        for a, b, spr in self.CHAP:
            if a <= t <= b:
                blit(out, spr, WX + WW - spr.shape[1], 30 + 14 * (1 - ease_out((t - a) / .4)), env(t, a, b, .4, .25))
        for a, b, y, spr in self.CARDS:
            if a <= t <= b:
                blit(out, spr, 1892 - spr.shape[1] + 60 * (1 - ease_out((t - a) / .45)), WY + y - 120, env(t, a, b, .4, .3))
        return out

    def talk_layout(self, t, face, tf):
        S = 1.10
        for ta, tb in self.TALK_T:
            if ta - 1 <= t <= tb + 1:
                S = 1.08 + 0.06 * clamp01((t - ta) / max(tb - ta, 1))
        out = self.face_full(face, tf, S)
        for a, b, side, spr in self.TCARDS:
            self.side_card(out, spr, t, a, b, 330, side)
        return out

    def broll_frame(self, bimg, kind, label, fsm):
        if kind == "vert":
            out = self.BG_VERT.copy()
            self.VWIN.place(out, bimg, self.VX, self.VY)
        else:
            out = self.BG_MAIN.copy()
            self.BWIN.place(out, bimg, WX, WY)
        self.FACEF.place(out, fsm, FX, FY)
        if label is not None:
            blit(out, label, WX + WW - label.shape[1], 30)
        return out

    def compose_intro(self, i, t, face, tf, bimg, bk):
        base = self.face_full(face, tf, 1.10 + 0.07 * (t / max(self.T_INTRO, 1)))
        if t < 6.8 and (self.TITLE1 is not None or self.TITLE2 is not None):
            op = env(t, 0.25, 6.6, .5, .5)
            blit(base, self.GRAD, 0, H - 460, op)
            if self.TITLE1 is not None:
                blit_c(base, self.TITLE1, 960, 830 + 30 * (1 - ease_out((t - .25) / .6)), op)
            if self.TITLE2 is not None:
                blit_c(base, self.TITLE2, 960, 960 + 30 * (1 - ease_out((t - .5) / .6)), env(t, .5, 6.6, .5, .5))
        a, b = self.T_SAMPLE
        if self.SAMPLE is not None and a <= t <= b + 1:
            blit_c(base, self.SAMPLE, 960, 960 + 20 * (1 - ease_out((t - a) / .4)), env(t, a, b + 1, .4, .3))
        if bk is None:
            return base
        b0, b1, kind, cs, cr, lab = self.BROLL[bk]
        fr = self.broll_frame(bimg, kind, lab, self.face_small(face, tf))
        k = 1.0
        if bk == 0 or self.BROLL[bk - 1][1] != b0:
            k = min(k, ease_io((i - b0) / 9.0))
        if bk == len(self.BROLL) - 1 or self.BROLL[bk + 1][0] != b1:
            k = min(k, ease_io((b1 - i) / 9.0))
        return fr if k >= 1 else cv2.addWeighted(base, 1 - k, fr, k, 0)

    def compose_outro(self, t, face, tf):
        T_LIKE, T_SUB, T_BELL, T_COM, T_END = self.T_LIKE, self.T_SUB, self.T_BELL, self.T_COM, self.T_END
        out = self.face_full(face, tf, 1.12 + 0.04 * clamp01((t - self.T_OUT0) / max(T_END - self.T_OUT0, 1)))
        if t > T_LIKE - 0.9:
            op = env(t, T_LIKE - .9, T_END + 1, .5, .5)
            blit(out, self.GRAD, 0, H - 460, op)

            def popsc(t0):
                p = (t - t0) / .45
                return 0 if p < 0 else (0.5 + 0.5 * ease_back(p) if p < 1 else 1.0)
            sc = popsc(T_LIKE - .7) * (1 + 0.18 * max(0, 1 - abs(t - T_LIKE - .08) / .15))
            blit_c(out, self.THUMB, *P_LIKE, op if sc else 0, sc)
            sc = popsc(T_SUB - .6)
            if sc:
                blit_c(out, self.SUB2 if t >= T_SUB else self.SUB1, *P_SUB, op, sc * (1 - 0.08 * max(0, 1 - abs(t - T_SUB) / .12)))
            sc = popsc(T_BELL - .6)
            if sc:
                rot = 18 * np.sin((t - T_BELL) * 20) * np.exp(-(t - T_BELL) * 2.2) if t >= T_BELL else 0.0
                blit_c(out, self.BELL, *P_BELL, op, sc, rot)
            if T_LIKE - .6 <= t <= T_BELL + .7:      # cursor visits like -> subscribe -> bell
                pts = [(T_LIKE - .6, (P_LIKE[0] + 260, 1100)), (T_LIKE, P_LIKE), (T_LIKE + .35, P_LIKE), (T_SUB, P_SUB),
                       (T_SUB + .35, P_SUB), (T_BELL, P_BELL), (T_BELL + .7, P_BELL)]
                px, py = P_BELL
                for (ta, pa), (tb, pb) in zip(pts, pts[1:]):
                    if ta <= t <= tb:
                        k = ease_io((t - ta) / max(tb - ta, 1e-3))
                        px = pa[0] + (pb[0] - pa[0]) * k
                        py = pa[1] + (pb[1] - pa[1]) * k
                        break
                csc = .85 if any(abs(t - c) < .1 for c in (T_LIKE, T_SUB, T_BELL)) else 1.0
                blit(out, cv2.resize(self.CURSOR, (int(96 * csc), int(96 * csc))), px + 10 - 23 * csc, py + 25 - 10 * csc,
                     env(t, T_LIKE - .6, T_BELL + .7, .2, .3))
            if t > T_COM and self.COMMENT is not None:
                blit_c(out, self.COMMENT, 960, 745 + 20 * (1 - ease_out((t - T_COM) / .4)), env(t, T_COM, T_END + 1, .4, .5))
        if t > T_END - .8:
            out = (out * clamp01((T_END - t) / .8)).astype(np.uint8)
        return out

    def media_at(self, t):
        return next((x for x in self.MEDIA if x[0] <= t < x[1]), None)

    def media_src(self, entry, i, t, mcache):
        a, b, m, lab, dims = entry
        lt = max(0.0, t - a) + float(m.get("src") or 0)
        if m.get("kind") == "video":
            c = mcache.get(m["id"])
            if c is None or c[1] != i:
                if c is not None:
                    c[0].close()
                n = max(1, int(round((b - t) * FPS)) + 1)
                c = [Dec(m["path"], lt, n, f"fps=30,scale={dims[0]}:{dims[1]}", dims[0], dims[1]), i]
                mcache[m["id"]] = c
            img = c[0].read()
            c[1] = i + 1
            return img, 1.0
        from .media import image
        img = image(m["path"])
        return img, 1.0 + 0.06 * clamp01((t - a) / max(1.0, b - a))   # slow push-in on stills

    def compose_media(self, base, i, t, face, tf, mcache):
        e = self.media_at(t)
        if e is None:
            return base
        a, b, m, lab, dims = e
        src, zoom = self.media_src(e, i, t, mcache)
        if src is None:
            return base
        from .media import fit
        if m.get("mode") == "full":
            out = fit(src, 1920, 1080, zoom)
        else:
            out = self.BG_MAIN.copy()
            self.BWIN.place(out, fit(src, WW, WH, zoom), WX, WY)
            self.FACEF.place(out, self.face_small(face, tf), FX, FY)
        if lab is not None:
            blit(out, lab, WX + WW - lab.shape[1], 30 + 14 * (1 - ease_out((t - a) / .4)), env(t, a, b, .35, .25))
        k = env(t, a, b, .3, .3)
        return out if k >= 0.999 else cv2.addWeighted(base, 1 - k, out, k, 0)

    def compose_mode(self, md, i, t, scr, face, tf, bimg=None, bk=None, force_vert=None):
        if md == "intro":
            return self.compose_intro(i, t, face, tf, bimg, bk)
        if md == "talk":
            return self.talk_layout(t, face, tf)
        if md == "outro":
            return self.compose_outro(t, face, tf)
        return self.main_layout(t, scr, self.face_small(face, tf), force_vert)

    # ---------------- decoding
    def mg_still(self, sec):
        d = Dec(self.MGF, sec, 1, "fps=30,scale=1920:1080", 1920, 1080)
        f = d.read().copy()
        d.close()
        return f

    def _bounds(self):
        self.BOUNDS, prev = [], None
        for fa, n, kd, sf in self.tl.ints:
            if kd != "src":
                if kd == "mg":
                    prev = None
                continue
            for j in range(n):
                m = self.src_mode(sf + j / FPS)
                if prev is not None and m != prev:
                    self.BOUNDS.append((fa + j, prev, m))
                prev = m
        if prev not in (None, "outro"):
            self.BOUNDS.append((self.tl.nf_main, prev, "outro"))

    def trans_for(self, i):
        for fb, ma, mb in self.BOUNDS:
            if fb <= i < fb + XF:
                return ma, ease_io((i - fb + 1) / (XF + 1)), fb
        return None, 1.0, None

    def frozen_before(self, fa):
        if fa not in self._frozen:
            self._frozen[fa] = self.render_single(fa - 1)
        return self._frozen[fa]

    def render_single(self, i):
        res = {}
        self.render_range(i, i + 1, None, res)
        return res[i]

    def render_range(self, c0, c1, out_path, frames=None, job=None):
        enc = None
        if out_path is not None:
            enc = sp.Popen([ffmpeg_path(), "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", "1920x1080", "-r", "30", "-i", "-",
                            "-c:v", "libx264", "-preset", "veryfast", "-crf", "19", "-pix_fmt", "yuv420p", "-g", "120", str(out_path)],
                           stdin=sp.PIPE, **popen_kwargs())
            if job is not None and hasattr(job, "register_proc"):
                job.register_proc(enc)

        def emit(i, img):
            if frames is not None:
                frames[i] = img.copy()
            else:
                enc.stdin.write(np.ascontiguousarray(img).tobytes())
        rows = self.rows
        try:
            for fa, n, kd, sf in self.tl.ints:
                a, b = max(c0, fa), min(c1, fa + n)
                if a >= b:
                    continue
                if kd == "mg":        # full-screen uploaded video, crossfade in from the last frame before it
                    d = Dec(self.MGF, (a - fa) / FPS, b - a, "fps=30,scale=1920:1080", 1920, 1080)
                    for i in range(a, b):
                        img = d.read()
                        j = i - fa
                        if j < XF and fa > 0:
                            k = ease_io((j + 1) / (XF + 1))
                            img = cv2.addWeighted(self.frozen_before(fa), 1 - k, img, k, 0)
                        emit(i, img)
                    d.close()
                    continue
                ss = sf + (a - fa) / FPS
                ds = Dec(self.SCR, ss, b - a, "fps=30,scale=1920:1080", 1920, 1080)
                df = Dec(self.FAC, ss + self.dsync(ss), b - a, f"fps=30,{work.FACE_VF}", 1920, 1080)
                bdec, mcache = {}, {}
                for i in range(a, b):
                    if job is not None and i % 30 == 0:
                        job.check()
                    t = i / FPS
                    s_src = sf + (i - fa) / FPS
                    tf = s_src + self.dsync(s_src)
                    scr = ds.read()
                    face = df.read()
                    md = "outro" if kd == "tail" else self.src_mode(s_src)
                    bimg = bk = None
                    if md == "intro":
                        for k, (b0, b1, kind, cs, cr, lab) in enumerate(self.BROLL):
                            if b0 <= i < b1:
                                if k not in bdec:
                                    x, y, w, h = cr
                                    tw, th = (self.VW, WH) if kind == "vert" else (WW, WH)
                                    bdec[k] = Dec(self.MGF if kind == "mg" else self.SCR, cs + (i - b0) / FPS, b1 - i,
                                                  f"fps=30,scale=1920:1080,crop={w}:{h}:{x}:{y},scale={tw}:{th}:flags=lanczos", tw, th)
                                bimg, bk = bdec[k].read(), k
                    img = self.compose_mode(md, i, t, scr, face, tf, bimg, bk)
                    ma, kx, fb = self.trans_for(i)
                    if ma is not None:
                        fv = self.is_vert((fb - 1) / FPS) if ma == "main" else None
                        img = cv2.addWeighted(self.compose_mode(ma, i, t, scr, face, tf, None, None, fv), 1 - kx, img, kx, 0)
                    if self.VB and self.VB[0] <= i < self.VB[0] + XF and md == "main":
                        k2 = ease_io((i - self.VB[0] + 1) / (XF + 1))
                        img = cv2.addWeighted(self.main_layout(t, scr, self.face_small(face, tf), False), 1 - k2, img, k2, 0)
                    if self.MG_LAST is not None and fa in self.MG_ENDS and i - fa < XF:
                        k3 = ease_io((i - fa + 1) / (XF + 1))
                        img = cv2.addWeighted(self.MG_LAST, 1 - k3, img, k3, 0)
                    if self.MEDIA and md != "outro":
                        img = self.compose_media(img, i, t, face, tf, mcache)
                    emit(i, img)
                for d in [ds, df] + list(bdec.values()) + [c[0] for c in mcache.values()]:
                    d.close()
        finally:
            if enc:
                enc.stdin.close()
                enc.wait()
        _ = rows

    # ---------------- chunk signatures (only re-render what changed)
    def chunk_sig(self, ci: int) -> str:
        pl, T = self.pl, self.T
        t0, t1 = ci * CH / FPS - 1.0, (ci + 1) * CH / FPS + 1.0

        def vis(items, a="s", b="e"):
            return [x for x in items if T(x[a]) <= t1 and T(x[b]) >= t0]
        ints = [x for x in self.tl.ints if x[0] < (ci + 1) * CH + XF and x[0] + x[1] > ci * CH - XF]
        g = {k: pl.get(k) for k in ("title1", "title2", "watermark", "intro_end", "out_src", "outro", "sample_pill", "vert",
                                     "dsync", "screen_rows", "mg_file", "mg_dur")}
        data = [g, ints, vis(pl["zooms"]), vis(pl["chapters"]), vis(pl["cards"]), vis(pl["tcards"]), vis(pl["talk"]), vis(pl["broll"]), vis(pl.get("media") or []),
                self.tl.nf, config.load_settings()["brand"].get("like_icon"), config.load_settings()["brand"].get("bell_icon"), "v2"]
        return hashlib.sha1(json.dumps(data, sort_keys=True, default=str, ensure_ascii=False).encode()).hexdigest()[:16]
