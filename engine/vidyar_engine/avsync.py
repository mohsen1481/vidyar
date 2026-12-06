"""Lip-sync verification from the picture: mouth movement of the presenter vs. the voice (screen-recording mic).

For several speech windows, the camera frames that the sync map selects are analysed: motion energy inside the
mouth region (located with the face track) is cross-correlated with the change of voice loudness. A consistent
lag means picture and sound are not aligned; it is corrected (project sync "av_fix") and measured again.
"""
from __future__ import annotations

import json
import logging

import numpy as np

from . import graphics, project
from .audio import load_wav

log = logging.getLogger("vidyar.avsync")
FPS = 25.0


def lag_estimate(audio: np.ndarray, mouth: np.ndarray, max_lag: int = 10) -> tuple[float, float]:
    """Lag L (frames, float) maximising corr(audio[k], mouth[k + L]) and its correlation value."""
    n = min(len(audio), len(mouth))
    if n < 40:
        return 0.0, 0.0
    a = audio[:n] - audio[:n].mean()
    m = mouth[:n] - mouth[:n].mean()
    if a.std() < 1e-6 or m.std() < 1e-6:
        return 0.0, 0.0
    a /= a.std()
    m /= m.std()
    vals = []
    for L in range(-max_lag, max_lag + 1):
        if L >= 0:
            c = float(np.mean(a[: n - L] * m[L:]))
        else:
            c = float(np.mean(a[-L:] * m[: n + L]))
        vals.append(c)
    vals = np.array(vals)
    i = int(np.argmax(vals))
    best = vals[i]
    frac = 0.0
    if 0 < i < len(vals) - 1:  # parabolic interpolation for sub-frame precision
        y0, y1, y2 = vals[i - 1], vals[i], vals[i + 1]
        den = y0 - 2 * y1 + y2
        frac = 0.5 * (y0 - y2) / den if abs(den) > 1e-9 else 0.0
    return float(i - max_lag + frac), float(best)


def _audio_series(x: np.ndarray, sr: int, t0: float, dur: float) -> np.ndarray:
    hop = int(sr / FPS)
    seg = x[int(t0 * sr): int((t0 + dur) * sr)]
    n = len(seg) // hop
    if n < 2:
        return np.zeros(0)
    rms = np.sqrt(np.mean(seg[: n * hop].reshape(n, hop) ** 2, axis=1) + 1e-10)
    lr = np.log(rms + 1e-4)
    d = np.abs(np.diff(lr, prepend=lr[0]))
    return 0.6 * d + 0.4 * (lr - lr.min())


def _mouth_series(src: str, ft0: float, dur: float, track: list) -> np.ndarray:
    W, H = 320, 180
    pos = graphics._interp(track, ft0 + dur / 2)
    if not pos:
        return np.zeros(0)
    cx, cy, fh = pos
    mx, my = cx * W, (cy + 0.27 * fh) * H
    mw, mh = max(8, 0.55 * fh * H), max(6, 0.3 * fh * H)
    x0, x1 = int(max(0, mx - mw / 2)), int(min(W, mx + mw / 2))
    y0, y1 = int(max(0, my - mh / 2)), int(min(H, my + mh / 2))
    fx0, fx1 = int(max(0, cx * W - fh * H * 0.5)), int(min(W, cx * W + fh * H * 0.5))
    fy0, fy1 = int(max(0, (cy - 0.5 * fh) * H)), int(min(H, (cy + 0.5 * fh) * H))
    if x1 - x0 < 4 or y1 - y0 < 3:
        return np.zeros(0)
    prev, out = None, []
    for _, fr in graphics.stream_frames(src, FPS, W, H, gray=True, start=max(0.0, ft0), duration=dur):
        f = fr.astype(np.float32)
        if prev is None:
            out.append(0.0)
        else:
            d = np.abs(f - prev)
            mouth = d[y0:y1, x0:x1].mean()
            face = d[fy0:fy1, fx0:fx1].mean() if fy1 > fy0 and fx1 > fx0 else 0.0
            out.append(max(0.0, mouth - 0.6 * face))  # remove head movement
        prev = f
    return np.array(out, dtype=np.float32)


def measure(p: dict, windows: int = 8, win: float = 12.0, progress=None) -> dict:
    face = project.role_source(p, "face")
    m = project.master(p)
    if not face or face["id"] == m["id"]:
        return {"ok": False, "reason": "no_face"}
    tf = project.cache_dir(p["id"]) / f"facetrack_{face['id']}.json"
    try:
        track = json.loads(tf.read_text("utf-8"))
    except Exception:
        track = graphics.track_source(face["path"], face["probe"]["duration"], tf, progress)
    if len(track) < 4:
        return {"ok": False, "reason": "no_face_found"}
    src = project.source(p, p.get("audio_source")) or m
    from .pipeline import wav16, wav_to_master_fn
    x, sr = load_wav(wav16(p, src))
    to_m = wav_to_master_fn(p, src["id"])
    a_shift = to_m(0.0)  # master time of wav sample 0
    ff = project.face_time_fn(p)
    regs = p.get("speech") or []
    dur = m["probe"]["duration"]
    cand = [r for r in regs if r[1] - r[0] > 4] or [[t, t + win] for t in np.linspace(5, max(6, dur - win - 5), windows)]
    cand = sorted(cand, key=lambda r: -(r[1] - r[0]))[: windows * 3]
    cand = sorted(cand, key=lambda r: r[0])
    step = max(1, len(cand) // windows)
    lags = []
    for k, r in enumerate(cand[::step][:windows]):
        t0 = float(r[0])
        d = min(win, float(r[1] - r[0]) + 1.0)
        aud = _audio_series(x, sr, t0 - a_shift, d)
        mou = _mouth_series(face["path"], ff(t0), d, track)
        L, c = lag_estimate(aud, mou)
        if c > 0.18:
            lags.append((t0, L / FPS, c))
        if progress is not None:
            progress.update((k + 1) / windows, "بررسی هماهنگی لب و صدا")
    if len(lags) < 3:
        return {"ok": False, "reason": "not_enough", "windows": [(round(a, 1), round(b, 3), round(c, 2)) for a, b, c in lags]}
    vals = np.array([b for _, b, _ in lags])
    med = float(np.median(vals))
    mad = float(np.median(np.abs(vals - med)))
    return {"ok": True, "lag": round(med, 3), "spread": round(mad, 3), "n": len(lags),
            "windows": [(round(a, 1), round(b, 3), round(c, 2)) for a, b, c in lags]}


def verify_and_fix(p: dict, progress=None, tol: float = 0.04) -> dict:
    """Measure lip sync; when the picture is consistently early/late, correct it and measure once more."""
    res = measure(p, progress=progress.sub(0, 0.5) if progress else None)
    out = {"before": res, "fixed": 0.0}
    if res.get("ok") and abs(res["lag"]) >= tol and res["spread"] < 0.06:
        p["sync"]["av_fix"] = round(float(p["sync"].get("av_fix", 0)) + res["lag"], 3)
        res2 = measure(p, progress=progress.sub(0.5, 1) if progress else None)
        out.update({"after": res2, "fixed": res["lag"]})
        if res2.get("ok") and abs(res2["lag"]) > abs(res["lag"]):  # made it worse: revert
            p["sync"]["av_fix"] = round(float(p["sync"]["av_fix"]) - res["lag"], 3)
            out["fixed"] = 0.0
            out["reverted"] = True
    p["sync"]["lipsync"] = out
    return out
