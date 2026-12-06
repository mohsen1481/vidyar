"""Screen activity analysis for zooms and intro examples (no AI needed).

The recording is scanned at 5 fps (384x216, taskbar excluded) on a 48x27 grid of cells (40 px at 1080p).
  * lasting changes - computed on a temporal median of the frames (1.4 s window), which removes the moving
    mouse cursor and short flickers: typed text, opened menus/dialogs, results of a click
  * playback        - a large area changing continuously in the raw frames (video, game, animation playing)
Lasting changes close in time and space become zoom zones; playback stretches become intro examples.
Results are cached per project.
"""
from __future__ import annotations

import json
import logging
from collections import deque
from pathlib import Path

import numpy as np

from . import graphics

log = logging.getLogger("vidyar.activity")
FPS = 5.0
W, H, CELL = 384, 216, 8


def _cells(diff: np.ndarray, gw: int, gh: int, frac: float = 0.04) -> np.ndarray:
    return diff[: gh * CELL, : gw * CELL].reshape(gh, CELL, gw, CELL).mean(axis=(1, 3)) > frac


def _blobs(mask: np.ndarray) -> list[tuple[int, int, int, int, int]]:
    import cv2
    n, _, stats, _ = cv2.connectedComponentsWithStats(mask.astype(np.uint8), connectivity=8)
    return [(int(stats[k, 0]), int(stats[k, 1]), int(stats[k, 2]), int(stats[k, 3]), int(stats[k, 4])) for k in range(1, n)]


def analyze(src: str, duration: float, width: int, height: int, taskbar_px: int, cache: Path, progress=None) -> dict:
    if cache.exists():
        try:
            return json.loads(cache.read_text("utf-8"))
        except Exception:
            pass
    gw, gh = W // CELL, H // CELL
    tb_rows = int(np.ceil(taskbar_px / max(1, height) * H / CELL)) + (1 if taskbar_px else 0)
    valid = np.ones((gh, gw), bool)
    if tb_rows:
        valid[gh - tb_rows:, :] = False
    frames: deque = deque(maxlen=7)
    meds: deque = deque(maxlen=6)
    raw_counts, raw_masks, lasting = [], [], []
    prev = None
    k = 0
    for t, fr in graphics.stream_frames(src, FPS, W, H, gray=True, progress=progress):
        f = fr.astype(np.int16)
        if prev is not None:
            m = _cells(np.abs(f - prev) > 22, gw, gh) & valid
            raw_masks.append((round(t, 2), m))
        prev = f
        frames.append(f)
        if len(frames) == 7:
            med = np.median(np.stack(frames), axis=0)
            tc = round(t - 3 / FPS, 2)          # centre time of the median window
            if len(meds) == 6:
                d = _cells(np.abs(med - meds[0]) > 22, gw, gh, 0.06) & valid
                lasting.append((tc, d))
            meds.append(med)
        k += 1
        if progress is not None and k % 60 == 0 and duration:
            progress.update(min(0.98, t / duration), "تحلیل فعالیت صفحه")
    # ---- playback: many cells changing in most steps of a 1.2 s window
    play_t = []
    for i in range(len(raw_masks)):
        win = raw_masks[max(0, i - 3): i + 3]
        busy = sum(1 for _, mm in win if mm.sum() >= 10)
        if busy >= 0.7 * len(win) and len(win) >= 4:
            union = np.zeros((gh, gw), int)
            for _, mm in win:
                union += mm
            core = union >= max(2, len(win) // 3)
            ys, xs = np.nonzero(core)
            if len(xs) >= 12 and (xs.max() - xs.min() + 1) * (ys.max() - ys.min() + 1) / (gw * gh) > 0.08:
                play_t.append((raw_masks[i][0], [xs.min() / gw, ys.min() / gh, (xs.max() + 1) / gw, (ys.max() + 1) / gh]))
    playback = []
    for t, box in play_t:
        if playback and t - playback[-1]["t1"] < 0.8:
            pb = playback[-1]
            pb["t1"] = t
            pb["box"] = [min(pb["box"][0], box[0]), min(pb["box"][1], box[1]), max(pb["box"][2], box[2]), max(pb["box"][3], box[3])]
        else:
            playback.append({"t0": t, "t1": t, "box": box})
    playback = [p for p in playback if p["t1"] - p["t0"] >= 1.5]

    def in_play(t, x, y):
        return any(p["t0"] - 1.0 <= t <= p["t1"] + 1.0 and p["box"][0] - 0.02 <= x <= p["box"][2] + 0.02
                   and p["box"][1] - 0.02 <= y <= p["box"][3] + 0.02 for p in playback)

    # ---- lasting changes -> events
    events = []
    for t, d in lasting:
        for x, y, w, h, area in _blobs(d):
            box = [x / gw, y / gh, (x + w) / gw, (y + h) / gh]
            cx, cy = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
            if in_play(t, cx, cy) or (w * h) / (gw * gh) > 0.25:
                continue
            events.append({"t": t, "kind": "ui" if area >= 3 else "typing", "box": [round(v, 4) for v in box], "area": area})
    res = {"events": events, "duration": duration, "grid": [gw, gh], "playback": playback, "zones": _zones(events)}
    cache.parent.mkdir(parents=True, exist_ok=True)
    cache.write_text(json.dumps(res), "utf-8")
    return res


def _zones(events: list[dict]) -> list[dict]:
    """Group lasting changes close in time and space into zoom zones."""
    zones: list[dict] = []
    for e in sorted(events, key=lambda e: e["t"]):
        cx, cy = (e["box"][0] + e["box"][2]) / 2, (e["box"][1] + e["box"][3]) / 2
        z = next((z for z in reversed(zones) if e["t"] - z["t1"] < 1.8 and abs(cx - z["cx"]) < 0.22 and abs(cy - z["cy"]) < 0.16), None)
        if z:
            nb = [min(z["box"][0], e["box"][0]), min(z["box"][1], e["box"][1]), max(z["box"][2], e["box"][2]), max(z["box"][3], e["box"][3])]
            grew = nb != z["box"] or e["area"] >= 3
            z["t1"] = e["t"]
            if grew:  # a blinking caret keeps changing the same cell but does not grow the zone
                z["t_grow"] = e["t"]
                z["grow"] += 1
            z["box"] = nb
            z["n"] += 1
            z["area"] += e["area"]
            z["amax"] = max(z.get("amax", 0), e["area"])
            z["cx"], z["cy"] = (z["box"][0] + z["box"][2]) / 2, (z["box"][1] + z["box"][3]) / 2
        else:
            zones.append({"t0": e["t"], "t1": e["t"], "t_grow": e["t"], "grow": 1 if e["area"] >= 3 else 0,
                          "box": list(e["box"]), "n": 1, "area": e["area"], "amax": e["area"], "cx": cx, "cy": cy})
    out = []
    for z in zones:
        bw, bh = z["box"][2] - z["box"][0], z["box"][3] - z["box"][1]
        if z["grow"] < 2 and z.get("amax", 0) < 3:
            continue  # caret blink or a single stray cell
        if bw > 0.6 or bh > 0.5:
            continue
        out.append({"t0": z["t0"], "t1": max(z["t0"] + 1.0, z["t_grow"] + 0.6), "box": [round(v, 4) for v in z["box"]], "n": z["n"],
                    "score": z["grow"] + z["area"] / 3})
    return out


def zoom_for(zone: dict, max_scale: float = 2.0) -> dict:
    """Zoom centre and scale so the active element plus context fills the view (readable, never too tight)."""
    x0, y0, x1, y1 = zone["box"]
    bw, bh = max(0.06, x1 - x0), max(0.05, y1 - y0)
    vis = min(1.0, max(0.42, bw / 0.5, bh / 0.45))
    scale = float(np.clip(1.0 / vis, 1.25, max_scale))
    return {"x": round((x0 + x1) / 2, 4), "y": round((y0 + y1) / 2, 4), "z": round(scale, 2)}
