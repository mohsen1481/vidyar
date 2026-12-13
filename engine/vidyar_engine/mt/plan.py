"""The per-video edit plan (the skill's plan.py as data inside project.json) and the timeline mapping.

All times are SCREEN-RECORDING source seconds unless noted. Every list item has an `id` so the timeline UI can
select, drag and delete it.
"""
from __future__ import annotations

import copy
import uuid

FPS = 30
TAILF = 90          # 3 s outro tail after the last word
XF = 10             # crossfade frames between modes
CH = 600            # frames per render chunk
SILENCE_KEEP = 0.32
MUSIC_UNDER = 23.5

LISTS = ("cuts", "protect", "inserts", "talk", "broll", "chapters", "zooms", "cards", "tcards", "media", "mg_segs", "sync_fix")


def uid() -> str:
    return uuid.uuid4().hex[:8]


BG_PRESETS = {
    "purple": {"style": "glow", "top": "#10051E", "bottom": "#1E0932", "glow1": "#7828D2", "glow2": "#AA1E96", "glow3": "#3C146E"},
    "navy": {"style": "glow", "top": "#040A1E", "bottom": "#0A1A3A", "glow1": "#1E5ADC", "glow2": "#00A0C8", "glow3": "#142864"},
    "teal": {"style": "glow", "top": "#03141A", "bottom": "#06262C", "glow1": "#00B49B", "glow2": "#2878C8", "glow3": "#0A3C46"},
    "sunset": {"style": "glow", "top": "#1A0710", "bottom": "#2A0C14", "glow1": "#E0503C", "glow2": "#C8287A", "glow3": "#5A1428"},
    "forest": {"style": "glow", "top": "#06140C", "bottom": "#0C2416", "glow1": "#30A46C", "glow2": "#9AC832", "glow3": "#143C24"},
    "graphite": {"style": "linear", "top": "#111114", "bottom": "#24242A", "glow1": "#4A4A55", "glow2": "#2E2E36", "glow3": "#1A1A20"},
    "midnight": {"style": "mesh", "top": "#07060F", "bottom": "#121027", "glow1": "#6E56CF", "glow2": "#0090FF", "glow3": "#E5484D"},
}
EXPORT_HEIGHTS = (720, 1080, 1440, 2160)


def default_plan() -> dict:
    return {
        "asr_prompt": "",
        "watermark": "",                  # optional text top-left (empty = none; no name is ever added automatically)
        "dsync": [],                      # [[valid_until_src, base, ref_src, slope]]  face_time = src + d(src)
        "start": 0.0, "end": 0.0,         # first / last kept source second
        "silence_keep": SILENCE_KEEP,
        "cuts": [],                       # {id, s, e, reason, text, enabled, by: rule|ai|user, why}
        "protect": [],                    # {id, s, e}  demo playback with its own audio: no trimming, music muted
        "mg_file": "", "mg_dur": 0.0,
        "inserts": [],                    # {id, at}  the uploaded MG video plays full-screen from this source second
        "intro_end": 0.0,
        "talk": [],                       # {id, s, e}  full-screen face (+ side cards)
        "out_src": 0.0,
        "vert": None,                     # {s, e, crop: [x, y, w, h]}  9:16 content in a centred vertical window
        "title1": "", "title2": "",
        "sample_pill": {"text": "", "s": 0.0},
        "broll": [],                      # {id, s, e, kind: mg|vert|scr, src, crop: [x,y,w,h], label}
        "chapters": [],                   # {id, s, e, text}
        "zooms": [],                      # {id, s, e, cx, cy, z}   cx, cy on 1920x1032 (taskbar cropped)
        "cards": [],                      # {id, s, e, y: 120|330, title, value, sub, color}
        "tcards": [],                     # {id, s, e, side: L|R, title, value, sub, color, w}
        "media": [],                      # {id, s, e, path, kind: image|video, note, label, mode: window|full, src}
        "outro": {"like": 0.0, "sub": 0.0, "bell": 0.0, "comment": 0.0, "comment_text": "نظرتون رو حتماً زیر ویدیو بنویسید"},
        "splits": [],                     # razor marks on the timeline (source seconds), UI only
        "aoff": {"screen": 0.0, "face": 0.0},   # audio start - video start inside each file (s)
        "sync_fix": [],                   # {id, s, e, d, by}  local face offset overriding dsync (per kept piece / by hand)
        "sync_check": [],                 # {s, e, d, corr, ok}  measured after the cuts (shown on the timeline)
        "bg": dict(BG_PRESETS["purple"], preset="purple"),
        "export_h": 1080,
        "mg_segs": [],                    # {id, s, e, scenes:[{type,data,s,e (source s)}], style:{...}, why, by}
        "directives": [],                 # what was understood from the notes and what was done
        "music_under": MUSIC_UNDER,
        "screen_rows": 1032,              # rows of the 1920x1080-scaled screen that are shown (taskbar cropped)
    }


def ensure(p: dict) -> dict:
    """The project's mt state: {"plan", "steps", "sil", "report"}; created with defaults when missing."""
    mt = p.setdefault("mt", {})
    pl = mt.setdefault("plan", default_plan())
    for k, v in default_plan().items():
        pl.setdefault(k, copy.deepcopy(v))
    for k in LISTS:
        for it in pl.get(k) or []:
            it.setdefault("id", uid())
    mt.setdefault("steps", {})
    mt.setdefault("sil", [])
    mt.setdefault("pool", [])            # user images/videos to show, with a description: placed by the enhance step
    if not isinstance(pl.get("bg"), dict) or "top" not in pl["bg"]:
        pl["bg"] = dict(BG_PRESETS["purple"], preset="purple")
    if pl.get("watermark") == "mohtips":   # older projects: no personal name on the video
        pl["watermark"] = ""
    return mt


# ------------------------------------------------------------------ cut list -> segments (build_cut.py)

def inside(t: float, rs) -> bool:
    return any(a <= t <= b for a, b in rs)


def build_segments(pl: dict, sil: list) -> list[dict]:
    """Explicit CUTS + silence trimming (keep `silence_keep` of every pause) + full-screen MG inserts."""
    prot = [(x["s"], x["e"]) for x in pl.get("protect", [])]
    start, end = float(pl["start"]), float(pl["end"])
    keep = float(pl.get("silence_keep", SILENCE_KEEP))
    rem = []
    for a, b in sil:
        if b <= start or a >= end:
            continue
        a, b = max(a, start), min(b, end)
        if inside((a + b) / 2, prot):
            continue
        if b - a > keep + 0.12:
            rem.append((a + keep / 2, b - keep / 2))
    rem += [(c["s"], c["e"]) for c in pl.get("cuts", []) if c.get("enabled", True)]
    rem.sort()
    merged: list[list[float]] = []
    for a, b in rem:
        if merged and a <= merged[-1][1] + 0.02:
            merged[-1][1] = max(merged[-1][1], b)
        else:
            merged.append([a, b])
    kept, t = [], start
    for a, b in merged:
        if a > t:
            kept.append([t, a])
        t = max(t, b)
    if t < end:
        kept.append([t, end])
    ins = sorted(float(x["at"]) for x in pl.get("inserts", [])) if pl.get("mg_file") and pl.get("mg_dur") else []
    # an insert inside a kept range splits it (the skill requires inserts at cut starts; this makes it robust)
    for at in ins:
        for k, (a, b) in enumerate(kept):
            if a + 0.05 < at < b - 0.05:
                kept[k:k + 1] = [[a, at], [at, b]]
                break
    out, tl = [], 0.0
    for a, b in kept:
        a, b = round(a * FPS) / FPS, round(b * FPS) / FPS
        while ins and ins[0] <= a + 1e-6:
            out.append({"kind": "mg", "source_from": 0.0, "duration": float(pl["mg_dur"]), "timeline_at": round(tl, 4), "src_at": ins[0]})
            tl += float(pl["mg_dur"])
            ins.pop(0)
        if b - a < 0.2:
            continue
        out.append({"kind": "src", "source_from": round(a, 4), "duration": round(b - a, 4), "timeline_at": round(tl, 4)})
        tl += b - a
    return out


class TL:
    """Timeline mapping (tl.py) + frame bookkeeping (render.py)."""

    def __init__(self, segs: list[dict]):
        self.segs = segs
        self.src = [k for k in segs if k["kind"] == "src"]
        self.total = (segs[-1]["timeline_at"] + segs[-1]["duration"]) if segs else 0.0
        self.ints, cum = [], 0
        for k in segs:
            n = int(round(k["duration"] * FPS))
            self.ints.append((cum, n, k["kind"], k["source_from"]))
            cum += n
        self.nf_main = cum
        last = self.src[-1] if self.src else {"source_from": 0.0, "duration": 0.0}
        self.end_src = last["source_from"] + last["duration"]
        self.ints.append((self.nf_main, TAILF, "tail", self.end_src))
        self.nf = self.nf_main + TAILF
        self.t_end = self.nf / FPS
        self.mg_ranges = [(fa, fa + n) for fa, n, kd, _ in self.ints if kd == "mg"]

    def s2t(self, s: float) -> float:
        """Source seconds -> timeline seconds (snaps forward into the next kept interval if s was cut)."""
        for k in self.src:
            a = k["source_from"]
            b = a + k["duration"]
            if s < a:
                return k["timeline_at"]
            if s <= b:
                return k["timeline_at"] + (s - a)
        return self.total

    def t2s(self, t: float) -> float:
        for k in self.src:
            if t < k["timeline_at"] + k["duration"]:
                return k["source_from"] + max(0.0, t - k["timeline_at"])
        if not self.src:
            return 0.0
        k = self.src[-1]
        return k["source_from"] + k["duration"] + max(0.0, t - self.total)

    def kept(self, s: float) -> bool:
        return any(k["source_from"] <= s < k["source_from"] + k["duration"] for k in self.src)


def dsync(pl: dict, s: float) -> float:
    """face_time(audio) = s + dsync. A local fix (measured per kept piece, or set by hand) wins over the global map."""
    for f in pl.get("sync_fix") or []:
        if f["s"] <= s < f["e"]:
            return float(f["d"])
    ds = pl.get("dsync") or []
    if not ds:
        return 0.0
    for until, base, ref, slope in ds:
        if s < until:
            return base + (s - ref) * slope
    u = ds[-1]
    return u[1] + (s - u[2]) * u[3]
