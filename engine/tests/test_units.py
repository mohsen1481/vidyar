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


def test_textrender_layout_and_track(tmp_path):
    from vidyar_engine import textrender as tr
    if not tr.raqm_ok():
        return
    f = tr.font("Vazirmatn", "Black", 40)
    toks = "این تست ChatGPT Pro است".split()
    pos, _ = tr.layout(toks, f, rtl=True)
    x = {toks[i]: px for i, px, _w in pos}
    assert x["این"] > x["تست"] > x["ChatGPT"]          # RTL order of Persian words
    assert x["است"] < x["ChatGPT"] < x["Pro"] < x["تست"]   # Latin run keeps left-to-right order inside the RTL line
    img = tr.text_block("سلام دنیا", size=48, stroke=3, active=1)
    assert img.width > 50 and img.height > 30
    cues = [{"s": 0.5, "e": 1.5, "text": "سلام دنیا", "words": [{"w": "سلام", "s": 0.5, "e": 1.0}, {"w": "دنیا", "s": 1.0, "e": 1.5}]}]
    cp, band = tr.subtitle_track(cues, 1280, {"karaoke": True, "size": 50}, 1.0, tmp_path)
    text = cp.read_text()
    assert text.count("duration") >= 3 and band > 50
