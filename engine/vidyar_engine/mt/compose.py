"""Step 5a - the tutorial-edit compositor (the skill's render.py, values from the project's plan), any output size.

Layout constants are the skill's 1920x1080 values; everything is multiplied by k = output height / 1080 so 720p,
1080p, 1440p and 4K look identical (4K takes the screen from the source at full quality).
Modes per source second: intro (full-screen face + titles + b-roll windows), main (screen window + small face frame
+ chapter pill + cards + zooms), talk (full-screen face + side cards), mgfx (full-screen motion graphics, no face),
outro (full-screen face + Like/Sub/Bell), plus full-screen inserts of an uploaded video. 10-frame crossfades.
Rendered in 600-frame chunks; a chunk is only rendered again when something visible in it changed.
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
from .gfx import (GRN, PUR, RED, WHT, YEL, background_spec, blit, blit4, blit_c, card_rgba, clamp01, ease_back, ease_io,
                  ease_out, env, pill_rgba, rich_rgba, rmask, rrect_rgba, shadow_rgba, text_rgba)

FPS, TAILF, XF, CH = P.FPS, P.TAILF, P.XF, P.CH
COL = dict(YEL=YEL, RED=RED, GRN=GRN, PUR=PUR, WHT=WHT)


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
        if img.shape[:2] != (h, w):
            img = cv2.resize(img, (w, h), interpolation=cv2.INTER_AREA)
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
    """Raw RGB frames from ffmpeg; a negative start (camera started later) repeats the first frame."""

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


def _pil_np(im, sz):
    return cv2.resize(np.array(im.convert("RGBA")), (sz, sz), interpolation=cv2.INTER_AREA)


def face_vf(W: int, H: int) -> str:
    return f"scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H}"


def mg_brand(pl: dict, seg: dict | None = None) -> dict:
    """Colours/style for a motion-graphics segment: the reference style if any, otherwise the edit's background."""
    bg = pl.get("bg") or P.BG_PRESETS["purple"]
    st = (seg or {}).get("style") or {}
    b = {"colors": {"bg": st.get("bg") or bg.get("bottom"), "primary": st.get("primary") or "#FFD400", "accent": st.get("accent") or "#E53935",
                    "text": st.get("text") or "#FFFFFF"},
         "bg_glows": st.get("glows") or [bg.get("glow1"), bg.get("glow2")], "box": st.get("box", "glass"), "card": st.get("card", "#1D1330"),
         "title_font": "Vazirmatn"}
    return b


def mg_scenes_out(seg: dict, tl: P.TL) -> tuple[list[dict], float, float]:
    """Scenes of a motion-graphics segment in segment-relative output seconds."""
    a, b = tl.s2t(seg["s"]), tl.s2t(seg["e"])
    out = []
    for sc in seg.get("scenes") or []:
        s0, s1 = max(a, tl.s2t(sc["s"])) - a, min(b, tl.s2t(sc["e"])) - a
        if s1 - s0 >= 0.5:
            out.append({"type": sc["type"], "data": sc.get("data") or {}, "s": round(s0, 3), "e": round(s1, 3)})
    return out, a, b


def mg_words(mt: dict, seg: dict, tl: P.TL, a: float) -> list[dict]:
    return [{"w": w["w"], "s": tl.s2t(w["s"]) - a, "e": tl.s2t(w["e"]) - a} for w in mt.get("words") or []
            if seg["s"] <= w["s"] < seg["e"] and tl.kept((w["s"] + w["e"]) / 2)]


def mg_key(pl: dict, seg: dict, tl: P.TL, H: int) -> str:
    sc, a, b = mg_scenes_out(seg, tl)
    return hashlib.sha1(json.dumps([sc, round(b - a, 3), H, mg_brand(pl, seg), "m1"], sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:14]


class Comp:
    def __init__(self, p: dict, height: int | None = None, still: bool = False):
        mt = P.ensure(p)
        self.p, self.mt, self.pl = p, mt, mt["plan"]
        pl = self.pl
        H = int(height or pl.get("export_h") or 1080)
        H = max(360, H) // 2 * 2
        k = self.k = H / 1080
        W = self.W = int(round(1920 * k)) // 2 * 2
        self.H = H
        q = self.q = lambda x: int(round(x * k))
        self.still = still
        self.segs = P.build_segments(pl, mt["sil"])
        self.tl = P.TL(self.segs)
        T = self.T = self.tl.s2t
        scr, fac = work.screen_src(p), work.need_face(p)
        self.SCR, self.FAC = scr["path"], fac["path"]
        ao = pl.get("aoff") or {}
        self.aoS, self.aoF = float(ao.get("screen", 0.0)), float(ao.get("face", 0.0))
        self.MGF = pl.get("mg_file") or ""
        self.rows = int(pl.get("screen_rows") or 1032)
        from .sync import facetrack
        self.FT = np.array(facetrack(p))
        self.intro_end, self.out_src = pl["intro_end"], pl["out_src"]
        self.talk_src = [(t["s"], t["e"]) for t in pl["talk"]]
        self.mg_src = [(g["s"], g["e"]) for g in pl.get("mg_segs") or []]
        # ---- layout (skill values x k)
        self.WX, self.WY, self.WW, self.WH, self.WR = q(32), q(110), q(1600) // 2 * 2, q(860) // 2 * 2, q(22)
        self.FX, self.FY, self.FW, self.FH, self.FR = q(1652), q(650), q(240) // 2 * 2, q(320) // 2 * 2, q(20)
        self.P_LIKE, self.P_SUB, self.P_BELL = (q(600), q(905)), (q(960), q(905)), (q(1320), q(905))
        WX, WY, WW, WH, WR = self.WX, self.WY, self.WW, self.WH, self.WR
        FX, FY, FW, FH, FR = self.FX, self.FY, self.FW, self.FH, self.FR
        vert = pl.get("vert")
        self.VCROP = tuple(int(round(v * k)) for v in (vert["crop"] if vert else (656, 0, 608, 1040)))
        self.VW = int(round(self.VCROP[2] * WH / max(1, self.VCROP[3]))) // 2 * 2
        self.VX, self.VY = WX + (WW - self.VW) // 2, WY
        wm = pl.get("watermark", "")
        bgimg = background_spec(W, H, pl.get("bg") or P.BG_PRESETS["purple"])
        self.BG_MAIN = self.make_bg(bgimg, [(WX, WY, WW, WH, WR), (FX, FY, FW, FH, FR)], wm)
        self.BG_VERT = self.make_bg(bgimg, [(self.VX, self.VY, self.VW, WH, WR), (FX, FY, FW, FH, FR)], wm)
        lw = max(1, q(2))
        self.WIN = Frame(WW, WH, WR, (255, 255, 255, 45), lw)
        self.VWIN = Frame(self.VW, WH, WR, (255, 210, 63, 120), max(1, q(3)))
        self.FACEF = Frame(FW, FH, FR, (255, 255, 255, 230), max(1, q(3)))
        self.BWIN = Frame(WW, WH, WR, (255, 255, 255, 60), lw)
        self.CHAP = [(T(c["s"]), T(c["e"]), pill_rgba(c["text"], YEL, k=k)) for c in pl["chapters"] if c.get("text")]
        self.ZOOMS = [(T(z["s"]), T(z["e"]), z["cx"] * k, z["cy"] * k, z["z"]) for z in pl["zooms"]]
        self.CARDS = [(T(c["s"]), T(c["e"]), c.get("y", 120), card_rgba(c["title"], c["value"], c["sub"], COL.get(c["color"], YEL), w=236, vsize=50, tsize=22, k=k))
                      for c in pl["cards"]]
        self.TCARDS = [(T(c["s"]), T(c["e"]), c.get("side", "R"), card_rgba(c["title"], c["value"], c["sub"], COL.get(c["color"], YEL), w=int(c.get("w", 420)), k=k))
                       for c in pl["tcards"]]
        self.TALK_T = [(T(a), T(b)) for a, b in self.talk_src]
        self.BROLL = [(round(T(b["s"]) * FPS), round(T(b["e"]) * FPS), b["kind"], float(b["src"]), tuple(int(round(v * k)) for v in b["crop"]),
                       pill_rgba(b["label"], RED, k=k) if b.get("label") else None)
                      for b in pl["broll"] if b["kind"] != "mg" or self.MGF]
        self.TITLE1 = text_rgba(pl["title1"], "laz", q(112), YEL, shadow=max(1, q(8))) if pl.get("title1") else None
        self.TITLE2 = text_rgba(pl["title2"], "laz", q(62), WHT, shadow=max(1, q(6))) if pl.get("title2") else None
        gh = q(460)
        yy = np.linspace(0, 1, gh, dtype=np.float32)[:, None]
        self.GRAD = np.zeros((gh, W, 4), np.uint8)
        self.GRAD[..., 3] = (np.clip(yy * 1.1, 0, 1) ** 1.4 * 190).astype(np.uint8).repeat(W, 1)
        spl = pl.get("sample_pill") or {}
        self.SAMPLE = pill_rgba(spl["text"], RED, 34, 70, k=k) if spl.get("text") else None
        self.T_SAMPLE = (T(spl.get("s", 0)), T(self.intro_end))
        self.T_INTRO = T(self.intro_end)
        brand = config.load_settings()["brand"]
        from ..motion import icon_badge
        from ..outro import _draw_bell, _draw_cursor
        s170, s96 = q(170), q(96)
        self.THUMB = _icon(brand.get("like_icon", ""), s170)
        if self.THUMB is None:
            self.THUMB = _pil_np(icon_badge("thumb_up", s170, "#1E88E5", "#FFFFFF", glow=False), s170)
        self.BELL = _icon(brand.get("bell_icon", ""), s170)
        if self.BELL is None:
            self.BELL = _pil_np(_draw_bell(s170, "#FFD400"), s170)
        self.CURSOR = _icon(brand.get("cursor_icon", ""), s96)
        if self.CURSOR is None:
            self.CURSOR = _pil_np(_draw_cursor(s96), s96)
        self.SUB1, self.SUB2 = self._sub("SUBSCRIBE", (225, 25, 40)), self._sub("SUBSCRIBED", (70, 66, 82))
        O = pl["outro"]
        self.COMMENT = pill_rgba(O.get("comment_text") or "", YEL, 34, 70, k=k) if O.get("comment_text") else None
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
                    kk = q(1280) / max(w0, h0)
                    dims = (max(2, int(w0 * kk)) // 2 * 2, max(2, int(h0 * kk)) // 2 * 2)
                except Exception:
                    continue
            self.MEDIA.append((T(m["s"]), T(m["e"]), m, pill_rgba(m["label"], RED, k=k) if m.get("label") else None, dims))
        # ---- full-screen motion graphics segments
        self.MGFX = []
        for g in pl.get("mg_segs") or []:
            path = work.wd(p) / "motion" / f"mg_{mg_key(pl, g, self.tl, H)}.mp4"
            self.MGFX.append({"seg": g, "a": T(g["s"]), "b": T(g["e"]), "path": str(path)})
        self._mgdec: dict = {}
        self._painter: dict = {}
        self._bounds()
        self._frozen: dict = {}

    # ---------------- helpers
    def make_bg(self, bgimg, rects, watermark: str):
        q = self.q
        bg = bgimg.copy()
        for (x, y, w, h, r) in rects:
            s, pad = shadow_rgba(w, h, r, max(2, q(24)), 170)
            blit(bg, s, x - pad, y - pad + q(10))
        if watermark:
            blit(bg, rrect_rgba(q(14), q(14), q(7), YEL + (255,)), q(44), q(56), 0.95)
            blit(bg, rich_rgba([(watermark, WHT)], "v8", q(30)), q(64), q(44), 0.85)
        return bg

    def _sub(self, txt, col):
        q = self.q
        b = rrect_rgba(q(430), q(108), q(54), col + (255,), outline=(255, 255, 255, 80), width=max(1, q(2)))
        tt = text_rgba(txt, "v9", q(48), WHT)
        blit4(b, tt, (b.shape[1] - tt.shape[1]) // 2, (b.shape[0] - tt.shape[0]) // 2)
        return b

    def src_mode(self, s):
        if s < self.intro_end and not any(a <= s < b for a, b in self.mg_src):
            return "intro"
        if s >= self.out_src:
            return "outro"
        for a, b in self.mg_src:
            if a <= s < b:
                return "mgfx"
        if s < self.intro_end:
            return "intro"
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
        return float(np.median(FT[m, 1])) * self.k, float(np.median(FT[m, 2])) * self.k

    def face_full(self, img, tf, S):
        """Full-screen face, subject centred (head at ~42% height), slow push-in via S."""
        W, H = self.W, self.H
        cx, cy = self.face_pos(tf)
        w, h = W / S, H / S
        x0 = min(max(cx - w / 2, 0), W - w)
        y0 = min(max(cy - 0.42 * h, 0), H - h)
        return cv2.resize(img[int(y0):int(y0 + h), int(x0):int(x0 + w)], (W, H), interpolation=cv2.INTER_LINEAR)

    def face_small(self, img, tf):
        """600x800 portrait crop centred on the face -> the small frame."""
        q, W, H = self.q, self.W, self.H
        cx, cy = self.face_pos(tf)
        cw, chh = q(600), q(800)
        x0 = int(min(max(cx - cw / 2, 0), W - cw))
        y0 = int(min(max(cy - q(330), 0), H - chh))
        return cv2.resize(img[y0:y0 + chh, x0:x0 + cw], (self.FW, self.FH), interpolation=cv2.INTER_AREA)

    def side_card(self, out, spr, t, a, b, y, side):
        op = env(t, a, b, .4, .3)
        if op <= 0:
            return
        q = self.q
        dx = q(70) * (1 - ease_out((t - a) / .45))
        blit(out, spr, q(80) - dx if side == "L" else self.W - q(80) - spr.shape[1] + dx, y, op)

    def zoom_rect(self, t):
        W, rows = self.W, self.rows * self.k
        base = np.array([0, 0, W, rows], np.float32)
        for a, b, cx, cy, z in self.ZOOMS:
            if a <= t <= b:
                p = min(ease_io((t - a) / .6), ease_io((b - t) / .6))
                w, h = W / z, rows / z
                x0 = min(max(cx - w / 2, 0), W - w)
                y0 = min(max(cy - h / 2, 0), rows - h)
                return base + (np.array([x0, y0, w, h], np.float32) - base) * p
        return base

    def is_vert(self, t):
        v = self.pl.get("vert")
        return bool(v) and self.T(v["s"]) <= t < self.T(v["e"])

    # ---------------- layouts
    def main_layout(self, t, scr, fsm, force_vert=None):
        q = self.q
        vert = self.is_vert(t) if force_vert is None else force_vert
        if vert:
            out = self.BG_VERT.copy()
            x, y, w, h = self.VCROP
            self.VWIN.place(out, cv2.resize(scr[y:y + h, x:x + w], (self.VW, self.WH), interpolation=cv2.INTER_AREA), self.VX, self.VY)
        else:
            out = self.BG_MAIN.copy()
            x0, y0, w, h = self.zoom_rect(t)
            crop = scr[int(y0):int(y0 + h), int(x0):int(x0 + w)]
            self.WIN.place(out, cv2.resize(crop, (self.WW, self.WH), interpolation=cv2.INTER_AREA if w > self.WW else cv2.INTER_CUBIC), self.WX, self.WY)
        self.FACEF.place(out, fsm, self.FX, self.FY)
        for a, b, spr in self.CHAP:
            if a <= t <= b:
                blit(out, spr, self.WX + self.WW - spr.shape[1], q(30) + q(14) * (1 - ease_out((t - a) / .4)), env(t, a, b, .4, .25))
        for a, b, y, spr in self.CARDS:
            if a <= t <= b:
                blit(out, spr, q(1892) - spr.shape[1] + q(60) * (1 - ease_out((t - a) / .45)), self.WY + q(y) - q(120), env(t, a, b, .4, .3))
        return out

    def talk_layout(self, t, face, tf):
        S = 1.10
        for ta, tb in self.TALK_T:
            if ta - 1 <= t <= tb + 1:
                S = 1.08 + 0.06 * clamp01((t - ta) / max(tb - ta, 1))
        out = self.face_full(face, tf, S)
        for a, b, side, spr in self.TCARDS:
            self.side_card(out, spr, t, a, b, self.q(330), side)
        return out

    def broll_frame(self, bimg, kind, label, fsm):
        if kind == "vert":
            out = self.BG_VERT.copy()
            self.VWIN.place(out, bimg, self.VX, self.VY)
        else:
            out = self.BG_MAIN.copy()
            self.BWIN.place(out, bimg, self.WX, self.WY)
        self.FACEF.place(out, fsm, self.FX, self.FY)
        if label is not None:
            blit(out, label, self.WX + self.WW - label.shape[1], self.q(30))
        return out

    def compose_intro(self, i, t, face, tf, bimg, bk):
        q, H = self.q, self.H
        base = self.face_full(face, tf, 1.10 + 0.07 * (t / max(self.T_INTRO, 1)))
        if t < 6.8 and (self.TITLE1 is not None or self.TITLE2 is not None):
            op = env(t, 0.25, 6.6, .5, .5)
            blit(base, self.GRAD, 0, H - self.GRAD.shape[0], op)
            if self.TITLE1 is not None:
                blit_c(base, self.TITLE1, q(960), q(830) + q(30) * (1 - ease_out((t - .25) / .6)), op)
            if self.TITLE2 is not None:
                blit_c(base, self.TITLE2, q(960), q(960) + q(30) * (1 - ease_out((t - .5) / .6)), env(t, .5, 6.6, .5, .5))
        a, b = self.T_SAMPLE
        if self.SAMPLE is not None and a <= t <= b + 1:
            blit_c(base, self.SAMPLE, q(960), q(960) + q(20) * (1 - ease_out((t - a) / .4)), env(t, a, b + 1, .4, .3))
        if bk is None:
            return base
        b0, b1, kind, cs, cr, lab = self.BROLL[bk]
        fr = self.broll_frame(bimg, kind, lab, self.face_small(face, tf))
        kk = 1.0
        if bk == 0 or self.BROLL[bk - 1][1] != b0:
            kk = min(kk, ease_io((i - b0) / 9.0))
        if bk == len(self.BROLL) - 1 or self.BROLL[bk + 1][0] != b1:
            kk = min(kk, ease_io((b1 - i) / 9.0))
        return fr if kk >= 1 else cv2.addWeighted(base, 1 - kk, fr, kk, 0)

    def compose_outro(self, t, face, tf):
        q, H = self.q, self.H
        T_LIKE, T_SUB, T_BELL, T_COM, T_END = self.T_LIKE, self.T_SUB, self.T_BELL, self.T_COM, self.T_END
        P_LIKE, P_SUB, P_BELL = self.P_LIKE, self.P_SUB, self.P_BELL
        out = self.face_full(face, tf, 1.12 + 0.04 * clamp01((t - self.T_OUT0) / max(T_END - self.T_OUT0, 1)))
        if t > T_LIKE - 0.9:
            op = env(t, T_LIKE - .9, T_END + 1, .5, .5)
            blit(out, self.GRAD, 0, H - self.GRAD.shape[0], op)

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
                pts = [(T_LIKE - .6, (P_LIKE[0] + q(260), q(1100))), (T_LIKE, P_LIKE), (T_LIKE + .35, P_LIKE), (T_SUB, P_SUB),
                       (T_SUB + .35, P_SUB), (T_BELL, P_BELL), (T_BELL + .7, P_BELL)]
                px, py = P_BELL
                for (ta, pa), (tb, pb) in zip(pts, pts[1:]):
                    if ta <= t <= tb:
                        kk = ease_io((t - ta) / max(tb - ta, 1e-3))
                        px = pa[0] + (pb[0] - pa[0]) * kk
                        py = pa[1] + (pb[1] - pa[1]) * kk
                        break
                csc = .85 if any(abs(t - c) < .1 for c in (T_LIKE, T_SUB, T_BELL)) else 1.0
                cs = max(2, int(self.CURSOR.shape[1] * csc))
                blit(out, cv2.resize(self.CURSOR, (cs, cs)), px + q(10) - q(23) * csc, py + q(25) - q(10) * csc,
                     env(t, T_LIKE - .6, T_BELL + .7, .2, .3))
            if t > T_COM and self.COMMENT is not None:
                blit_c(out, self.COMMENT, q(960), q(745) + q(20) * (1 - ease_out((t - T_COM) / .4)), env(t, T_COM, T_END + 1, .4, .5))
        if t > T_END - .8:
            out = (out * clamp01((T_END - t) / .8)).astype(np.uint8)
        return out

    # ---------------- full-screen motion graphics
    def mg_entry(self, t):
        return next((m for m in self.MGFX if m["a"] - 1e-6 <= t < m["b"] + XF / FPS), None)

    def mgfx_frame(self, i, t):
        m = self.mg_entry(t) or min(self.MGFX, key=lambda x: min(abs(t - x["a"]), abs(t - x["b"])))
        lt = max(0.0, min(t, m["b"] - 1 / FPS) - m["a"])
        j = int(round(lt * FPS))
        if os.path.exists(m["path"]) and not self.still:
            c = self._mgdec.get(m["path"])
            if c is None or c[1] != j:
                if c is not None:
                    c[0].close()
                c = [Dec(m["path"], j / FPS, int((m["b"] - m["a"]) * FPS) - j + 2, f"scale={self.W}:{self.H}", self.W, self.H), j]
                self._mgdec[m["path"]] = c
            img = c[0].read()
            c[1] = j + 1
            return img
        pt = self._painter.get(m["path"])
        if pt is None:
            from ..motion import Painter
            sc, a, _ = mg_scenes_out(m["seg"], self.tl)
            pt = Painter(sc, self.W, self.H, FPS, mg_brand(self.pl, m["seg"]), self.SCR, mg_words(self.mt, m["seg"], self.tl, a))
            self._painter[m["path"]] = pt
        img = pt.frame(lt)
        return img if img.shape[:2] == (self.H, self.W) else cv2.resize(img, (self.W, self.H))

    def ensure_mgfx(self, job=None) -> int:
        """Pre-render the motion-graphics segments (word-synced) at the output size."""
        from ..motion import render_segment
        from pathlib import Path
        n = 0
        for k, m in enumerate(self.MGFX):
            if os.path.exists(m["path"]):
                continue
            sc, a, b = mg_scenes_out(m["seg"], self.tl)
            if not sc:
                continue
            render_segment(sc, b - a, self.W, self.H, FPS, mg_brand(self.pl, m["seg"]), Path(m["path"]), src=self.SCR,
                           words=mg_words(self.mt, m["seg"], self.tl, a),
                           progress=job.sub(k / len(self.MGFX), (k + 1) / len(self.MGFX)) if job is not None and hasattr(job, "sub") else None)
            n += 1
        return n

    # ---------------- media overlays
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
        return image(m["path"]), 1.0 + 0.06 * clamp01((t - a) / max(1.0, b - a))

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
            out = fit(src, self.W, self.H, zoom)
        else:
            out = self.BG_MAIN.copy()
            self.BWIN.place(out, fit(src, self.WW, self.WH, zoom), self.WX, self.WY)
            self.FACEF.place(out, self.face_small(face, tf), self.FX, self.FY)
        if lab is not None:
            blit(out, lab, self.WX + self.WW - lab.shape[1], self.q(30) + self.q(14) * (1 - ease_out((t - a) / .4)), env(t, a, b, .35, .25))
        kk = env(t, a, b, .3, .3)
        return out if kk >= 0.999 else cv2.addWeighted(base, 1 - kk, out, kk, 0)

    def compose_mode(self, md, i, t, scr, face, tf, bimg=None, bk=None, force_vert=None):
        if md == "intro":
            return self.compose_intro(i, t, face, tf, bimg, bk)
        if md == "talk":
            return self.talk_layout(t, face, tf)
        if md == "outro":
            return self.compose_outro(t, face, tf)
        if md == "mgfx":
            return self.mgfx_frame(i, t)
        return self.main_layout(t, scr, self.face_small(face, tf), force_vert)

    # ---------------- decoding
    def mg_still(self, sec):
        d = Dec(self.MGF, sec, 1, f"fps=30,scale={self.W}:{self.H}", self.W, self.H)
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
        W, H = self.W, self.H
        enc = None
        if out_path is not None:
            from ..ffmpeg_utils import encoder_args, working_encoder
            ve = working_encoder(config.get("export.encoder", "auto") or "auto")
            enc = sp.Popen([ffmpeg_path(), "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-r", "30", "-i", "-",
                            *encoder_args(ve, "high", 30), str(out_path)], stdin=sp.PIPE, **popen_kwargs())
            if job is not None and hasattr(job, "register_proc"):
                job.register_proc(enc)

        def emit(i, img):
            if frames is not None:
                frames[i] = img.copy()
            else:
                enc.stdin.write(np.ascontiguousarray(img).tobytes())
        fvf = face_vf(W, H)
        try:
            for fa, n, kd, sf in self.tl.ints:
                a, b = max(c0, fa), min(c1, fa + n)
                if a >= b:
                    continue
                if kd == "mg":        # full-screen uploaded video, crossfade in from the last frame before it
                    d = Dec(self.MGF, (a - fa) / FPS, b - a, f"fps=30,scale={W}:{H}", W, H)
                    for i in range(a, b):
                        img = d.read()
                        j = i - fa
                        if j < XF and fa > 0:
                            kk = ease_io((j + 1) / (XF + 1))
                            img = cv2.addWeighted(self.frozen_before(fa), 1 - kk, img, kk, 0)
                        emit(i, img)
                    d.close()
                    continue
                ss = sf + (a - fa) / FPS
                ds = Dec(self.SCR, work.vpos(ss, self.aoS), b - a, f"fps=30,scale={W}:{H}", W, H)
                df = Dec(self.FAC, work.vpos(ss + self.dsync(ss), self.aoF), b - a, f"fps=30,{fvf}", W, H)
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
                        for kx, (b0, b1, kind, cs, cr, lab) in enumerate(self.BROLL):
                            if b0 <= i < b1:
                                if kx not in bdec:
                                    x, y, w, h = cr
                                    tw, th = (self.VW, self.WH) if kind == "vert" else (self.WW, self.WH)
                                    src = self.MGF if kind == "mg" else self.SCR
                                    pos = cs + (i - b0) / FPS
                                    if kind != "mg":
                                        pos = work.vpos(pos, self.aoS)
                                    bdec[kx] = Dec(src, pos, b1 - i, f"fps=30,scale={W}:{H},crop={w}:{h}:{x}:{y},scale={tw}:{th}:flags=lanczos", tw, th)
                                bimg, bk = bdec[kx].read(), kx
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
                    if self.MEDIA and md not in ("outro", "mgfx"):
                        img = self.compose_media(img, i, t, face, tf, mcache)
                    emit(i, img)
                for d in [ds, df] + list(bdec.values()) + [c[0] for c in mcache.values()]:
                    d.close()
        finally:
            for c in self._mgdec.values():
                c[0].close()
            self._mgdec = {}
            if enc:
                enc.stdin.close()
                enc.wait()

    # ---------------- chunk signatures (only re-render what changed)
    def chunk_sig(self, ci: int) -> str:
        pl, T = self.pl, self.T
        t0, t1 = ci * CH / FPS - 1.0, (ci + 1) * CH / FPS + 1.0

        def vis(items, a="s", b="e"):
            return [x for x in items if T(x[a]) <= t1 and T(x[b]) >= t0]
        ints = [x for x in self.tl.ints if x[0] < (ci + 1) * CH + XF and x[0] + x[1] > ci * CH - XF]
        g = {k: pl.get(k) for k in ("title1", "title2", "watermark", "intro_end", "out_src", "outro", "sample_pill", "vert",
                                     "dsync", "screen_rows", "mg_file", "mg_dur", "bg", "aoff")}
        mgs = [mg_key(pl, x, self.tl, self.H) for x in vis(pl.get("mg_segs") or [])]
        brand = config.load_settings()["brand"]
        data = [g, ints, vis(pl["zooms"]), vis(pl["chapters"]), vis(pl["cards"]), vis(pl["tcards"]), vis(pl["talk"]), vis(pl["broll"]),
                vis(pl.get("media") or []), vis(pl.get("sync_fix") or []), mgs, self.tl.nf, self.H,
                brand.get("like_icon"), brand.get("bell_icon"), "v3"]
        return hashlib.sha1(json.dumps(data, sort_keys=True, default=str, ensure_ascii=False).encode()).hexdigest()[:16]
