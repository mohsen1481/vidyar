"""Units for v0.4: lip-sync lag, piecewise sync map, per-range camera frames, word refinement, crossfade joins."""
import sys
from pathlib import Path

import numpy as np
import soundfile as sf

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from vidyar_engine import avsync, cutter, render, sync  # noqa: E402
from vidyar_engine.audio import assemble  # noqa: E402


def test_lag_estimate():
    rng = np.random.default_rng(3)
    a = np.convolve(rng.random(400), np.ones(5) / 5, mode="same")
    m = np.roll(a, 3) + rng.normal(0, 0.02, 400)
    lag, c = avsync.lag_estimate(a, m)
    assert abs(lag - 3) < 0.6 and c > 0.5, (lag, c)


def test_offset_map_finds_step():
    sr = 8000
    rng = np.random.default_rng(5)
    dur = 200
    gate = np.repeat(rng.random(dur * 4) > 0.45, sr // 4)
    master = (rng.standard_normal(dur * sr) * gate).astype(np.float32) * 0.3
    # camera: starts 1.0 s earlier, and loses 0.3 s at t=100 s (dropped frames / pause)
    cut = 100 * sr
    other = np.concatenate([np.zeros(sr, np.float32), master[:cut], master[cut + int(0.3 * sr):]])
    res = sync.synchronize(master, other, sr)
    assert not res["linear"] and res["map"], res
    early = [o for t, o in res["map"] if t < 90]
    late = [o for t, o in res["map"] if t > 110]
    assert early and all(abs(o - 1.0) < 0.02 for o in early), res["map"]
    assert late and all(abs(o - 0.7) < 0.02 for o in late), res["map"]
    step = [t for (t, o), (t2, o2) in zip(res["map"], res["map"][1:]) if abs(o2 - o) > 0.1]
    assert step and abs(step[0] - 100) < 6, res["map"]


def test_face_select_exact_frames():
    fps = 30.0
    keep = [(0.0, 5.0), (7.0, 30.0), (40.0, 41.0)]
    fmap = lambda t: t + 1.25 + (0.3 if t > 20 else 0)  # noqa: E731
    pad, expr, err = render.face_select(keep, fmap, fps)
    assert pad == 0 and err < 1e-6
    parts = expr.split("+")
    assert len(parts) >= 4  # long piece split into chunks
    total = 0
    for ptxt in parts:
        a, b = [float(x) for x in ptxt[len("between(t,"):-1].split(",")]
        total += round((b - a) * fps)
    assert total == round(sum(b - a for a, b in keep) * fps)


def test_refine_words():
    hop = 0.01
    env = np.full(300, -60.0)
    env[100:150] = -20.0      # the real word: 1.00 - 1.50 s
    words = [{"w": "سلام", "s": 1.15, "e": 1.38}]
    out = cutter.refine_words(words, env, hop)
    assert abs(out[0]["s"] - 1.0) < 0.02 and abs(out[0]["e"] - 1.5) < 0.02, out


def test_crossfade_length(tmp_path):
    sr = 48000
    x = np.sin(np.arange(sr * 4) / sr * 2 * np.pi * 220).astype(np.float32) * 0.5
    src = tmp_path / "x.wav"
    sf.write(src, x, sr)
    dst = tmp_path / "y.wav"
    ranges = [(0.0, 1.0), (1.5, 2.2), (3.0, 3.9)]
    assemble(src, ranges, dst)
    y, _ = sf.read(dst)
    assert len(y) == sum(int(round(b * sr)) - int(round(a * sr)) for a, b in ranges)
    j = int(sr * 1.0)
    assert np.max(np.abs(np.diff(y[j - 50:j + 50]))) < 0.08  # no click at the join
