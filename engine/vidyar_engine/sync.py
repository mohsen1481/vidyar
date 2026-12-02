"""Audio-based synchronisation of two recordings (screen recording + camera), with drift correction.

Convention: face_time = offset + master_time * (1 + drift)
"""
from __future__ import annotations

import logging

import numpy as np

log = logging.getLogger("vidyar.sync")


def _envelope(x: np.ndarray, sr: int, rate: int = 200) -> np.ndarray:
    hop = sr // rate
    n = len(x) // hop
    if n == 0:
        return np.zeros(1)
    y = np.abs(x[: n * hop]).reshape(n, hop).mean(axis=1)
    y = np.log1p(y * 100)
    # onset-like: positive derivative emphasises transients common to both mics
    d = np.diff(y, prepend=y[0])
    d[d < 0] = 0
    out = 0.5 * (y - y.mean()) / (y.std() + 1e-9) + (d - d.mean()) / (d.std() + 1e-9)
    return out.astype(np.float32)


def _xcorr(a: np.ndarray, b: np.ndarray, max_lag: int | None = None) -> tuple[int, float]:
    """Return lag L (in samples) maximizing corr where b[t + L] ~ a[t], and a confidence ratio."""
    n = len(a) + len(b) - 1
    nfft = 1 << (n - 1).bit_length()
    fa = np.fft.rfft(a, nfft)
    fb = np.fft.rfft(b, nfft)
    c = np.fft.irfft(np.conj(fa) * fb, nfft)
    # lags 0..len(b)-1 at c[0..], negative lags at the end
    lags = np.concatenate([np.arange(0, len(b)), np.arange(-(len(a) - 1), 0)])
    vals = np.concatenate([c[: len(b)], c[nfft - (len(a) - 1):]])
    if max_lag is not None:
        m = np.abs(lags) <= max_lag
        lags, vals = lags[m], vals[m]
    i = int(np.argmax(vals))
    peak = vals[i]
    # confidence: peak vs. second peak outside a neighbourhood
    excl = np.abs(lags - lags[i]) > max(5, len(vals) // 500)
    second = vals[excl].max() if excl.any() else 0
    conf = float(peak / (abs(second) + 1e-9)) if peak > 0 else 0.0
    return int(lags[i]), conf


def find_offset(master: np.ndarray, other: np.ndarray, sr: int, max_offset_s: float = 600.0,
                analyze_s: float = 300.0) -> tuple[float, float]:
    """Coarse (envelope) + fine (waveform) offset such that other(t + offset) ~ master(t)."""
    rate = 200
    ea = _envelope(master[: int(sr * analyze_s)], sr, rate)
    eb = _envelope(other[: int(sr * (analyze_s + max_offset_s))], sr, rate)
    lag, conf = _xcorr(ea, eb, int(max_offset_s * rate))
    coarse = lag / rate
    # fine: correlate waveforms in a 60 s window around coarse estimate with +-30 ms search
    fine = coarse
    try:
        seg = 60.0
        start = 5.0
        a = master[int(start * sr): int((start + seg) * sr)]
        bs = int((start + coarse - 0.05) * sr)
        if bs >= 0 and len(a) > sr:
            b = other[bs: bs + len(a) + int(0.1 * sr)]
            if len(b) > len(a) // 2:
                l2, _ = _xcorr(a - a.mean(), b - b.mean(), int(0.1 * sr))
                fine = (bs + l2) / sr - start
                if abs(fine - coarse) > 0.06:
                    fine = coarse
    except Exception as e:  # noqa: BLE001
        log.debug("fine sync skipped: %s", e)
    return fine, conf


def find_drift(master: np.ndarray, other: np.ndarray, sr: int, offset: float, windows: int = 8,
               win_s: float = 20.0) -> tuple[float, float, list]:
    """Measure offset at several points along the recording and fit a line."""
    dur = min(len(master) / sr, (len(other) / sr) - offset)
    if dur < 120:
        return offset, 0.0, []
    pts = []
    for k in range(windows):
        t = 10 + (dur - win_s - 20) * k / max(1, windows - 1)
        a = master[int(t * sr): int((t + win_s) * sr)]
        bs = int((t + offset - 1.0) * sr)
        if bs < 0:
            continue
        b = other[bs: bs + len(a) + 2 * sr]
        if len(b) < len(a) or np.sqrt(np.mean(a ** 2)) < 1e-3:
            continue
        ea, eb = _envelope(a, sr, 1000), _envelope(b, sr, 1000)
        lag, conf = _xcorr(ea, eb, 2000)
        if conf < 1.2:
            continue
        local = (bs / sr + lag / 1000) - t
        pts.append((t, local))
    if len(pts) < 3:
        return offset, 0.0, pts
    ts = np.array([p[0] for p in pts])
    os_ = np.array([p[1] for p in pts])
    # robust fit: drop outliers
    for _ in range(2):
        A = np.vstack([ts, np.ones_like(ts)]).T
        drift, off0 = np.linalg.lstsq(A, os_, rcond=None)[0]
        resid = np.abs(os_ - (drift * ts + off0))
        keep = resid < max(0.02, np.median(resid) * 3)
        if keep.sum() < 3:
            break
        ts, os_ = ts[keep], os_[keep]
    if abs(drift) < 1e-5:  # < 36 ms per hour: ignore
        return float(np.median(os_ - drift * ts)) if abs(drift) < 1e-5 else offset, 0.0, pts
    return float(off0), float(drift), pts


def synchronize(master: np.ndarray, other: np.ndarray, sr: int, progress=None) -> dict:
    if progress:
        progress.update(0.1, "پیدا کردن اختلاف زمانی دو ویدیو")
    offset, conf = find_offset(master, other, sr)
    if progress:
        progress.update(0.6, "بررسی دریفت زمانی")
    off2, drift, pts = find_drift(master, other, sr, offset)
    if drift:
        offset = off2
    return {"offset": round(offset, 4), "drift": drift, "confidence": round(conf, 2),
            "reliable": conf >= 1.5, "points": [(round(a, 2), round(b, 4)) for a, b in pts]}
