"""Fast unit tests (no media or models needed)."""
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from vidyar_engine import cutter, persian, subtitles, sync  # noqa: E402


def test_persian_normalize():
    assert persian.normalize("مي خواهم كتاب ها") == "می\u200cخواهم کتاب\u200cها"
    assert persian.is_persian("سلام ChatGPT")
    assert persian.is_filler("اِ") and persian.is_filler("um")


def test_keep_ranges_and_timemap():
    rem = [{"s": 1.0, "e": 2.0, "enabled": True}, {"s": 5.0, "e": 6.0, "enabled": False}]
    keep = cutter.keep_ranges(rem, 10.0, fps=30)
    assert keep == [(0.0, 1.0), (2.0, 10.0)]
    tm = cutter.TimeMap(keep)
    assert abs(tm.duration - 9.0) < 1e-6
    assert abs(tm.to_out(3.0) - 2.0) < 1e-6
    assert tm.to_out(1.5) is None
    assert tm.range_to_out(0.5, 3.0) == [(0.5, 2.0)]


def test_retake_detection():
    words = []
    t = 0.0
    for phrase in (["today", "we", "learn", "how", "to"], ["today", "we", "learn", "how", "to", "edit", "videos."]):
        for w in phrase:
            words.append({"w": w, "s": t, "e": t + 0.3})
            t += 0.35
        t += 1.0
    rem = cutter.detect_retakes(words)
    assert rem and rem[0]["s"] == 0.0


def test_subtitle_cues_and_srt():
    words = [{"w": w, "s": i * 0.4, "e": i * 0.4 + 0.35} for i, w in enumerate("این یک تست زیرنویس فارسی است.".split())]
    cues = subtitles.build_cues(words)
    assert len(cues) == 1
    srt = subtitles.to_srt(cues)
    assert "00:00:00,000 -->" in srt


def test_sync_offset():
    sr = 8000
    rng = np.random.default_rng(1)
    base = rng.standard_normal(sr * 60).astype(np.float32) * np.repeat(rng.random(60 * 10) > 0.5, sr // 10)
    shifted = np.concatenate([np.zeros(int(sr * 2.5), np.float32), base])[: len(base)]
    off, conf = sync.find_offset(base, shifted, sr, max_offset_s=10, analyze_s=50)
    assert abs(off - 2.5) < 0.02, off
