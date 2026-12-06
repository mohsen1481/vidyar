"""v0.5 units: held-hesitation detector, AI cut index repair, failed-chunk safety, motion scenes, callouts."""
import math

import numpy as np
from PIL import Image

from vidyar_engine import cutreview, cutter, motion


def _vowel(sr=16000, dur=0.7, f0=115.0):
    t = np.arange(int(dur * sr)) / sr
    ph = 2 * np.pi * np.cumsum(f0 * (1 + 0.01 * np.sin(2 * np.pi * 5 * t))) / sr
    return sum(np.sin(k * ph) / k for k in range(1, 25)).astype(np.float32) * 0.05


def _speechlike(sr=16000, dur=0.7, seed=0):
    rng = np.random.default_rng(seed)
    out = []
    n = int(0.08 * sr)
    for k in range(int(dur / 0.08)):  # a new "phoneme" every 80 ms
        f0 = 100 + rng.random() * 80
        t = np.arange(n) / sr
        if rng.random() < 0.35:
            seg = rng.standard_normal(n) * 0.03                       # fricative
        else:
            seg = sum(np.sin(2 * np.pi * f0 * h * t) * rng.random() / h for h in range(1, 20)) * 0.05
        out.append(seg)
    return np.concatenate(out).astype(np.float32)


def test_held_sound_is_flatter_than_speech():
    sr = 16000
    held = cutter.spectral_flux(np.concatenate([np.zeros(1600), _vowel()]), sr, 0, 0.8)
    sp = [cutter.spectral_flux(_speechlike(seed=s), sr, 0, 0.7) for s in range(5)]
    assert held < 0.55 * float(np.median(sp))


def test_fix_range_uses_quoted_text():
    words = [{"w": w, "s": i, "e": i + 0.5} for i, w in enumerate("سلام دوستان امروز می‌خوام درباره امروز می‌خوام درباره مدل جدید".split())]
    # the model points two words too late, but quotes the right words
    assert cutreview._fix_range(words, 4, 6, "امروز می‌خوام درباره") == (2, 4)
    # no quote -> unchanged
    assert cutreview._fix_range(words, 4, 6, "") == (4, 6)


class _Job:
    def update(self, *a, **k):
        pass


def test_failed_chunk_keeps_rule_cuts(monkeypatch):
    words = [{"w": f"w{i}", "s": i * 0.5, "e": i * 0.5 + 0.4} for i in range(40)]
    p = {"id": "x", "transcript": {"words": words},
         "cuts": {"removals": [{"s": 3.0, "e": 4.4, "reason": "retake", "enabled": True},
                               {"s": 10.0, "e": 10.3, "reason": "filler", "enabled": True, "island": True}]}}
    monkeypatch.setattr(cutreview.llm_mod, "configured", lambda: {"ok": True, "provider": "x", "model": "m", "caps": {}})

    class Boom:
        small = False

        def chat_json(self, *a, **k):
            raise cutreview.UserError("down")

        def cost(self):
            return 0
    monkeypatch.setattr(cutreview.llm_mod, "LLM", lambda: Boom())
    cutreview.review(p, _Job())
    rs = [(r["s"], r["reason"]) for r in p["cuts"]["removals"]]
    assert (3.0, "retake") in rs and (10.0, "filler") in rs


def test_all_scenes_draw():
    brand = {"colors": {"bg": "#24103F", "primary": "#FFD400", "accent": "#E53935", "text": "#FFFFFF"}}
    ctx = motion.Ctx(640, 360, 30, brand)
    bg = motion.Background(640, 360, brand)
    samples = {
        "title": {"title": "عنوان", "subtitle": "زیر", "icon": "bolt"}, "words": {"phrases": ["یک دو", "سه چهار", "پنج"]},
        "keyword": {"text": "Qwen4"}, "bullets": {"items": ["الف", "ب"]}, "checklist": {"items": ["الف", "ب"]},
        "cards": {"items": [{"title": "الف", "icon": "bolt"}, {"title": "ب"}]},
        "compare": {"right": {"title": "A", "items": ["x"]}, "left": {"title": "B", "items": ["y"]}},
        "stat": {"value": "70%", "label": "دقت"}, "bars": {"items": [{"label": "a", "value": 3}, {"label": "b", "value": 5}]},
        "flow": {"steps": ["a", "b", "c"]}, "icon": {"icon": "bolt", "label": "سریع"}, "timeline": {"items": ["a", "b"]},
        "quote": {"text": "یک جمله کوتاه"}, "tool": {"name": "Tool"},
    }
    for typ, data in samples.items():
        v = motion.validate({"type": typ, "data": data})
        assert v, typ
        sc = motion.CLASSES[typ](ctx, v["data"], 3.0, [{"w": "یک", "s": 0.2, "e": 0.5}])
        for t in (0.1, 1.0, 2.9):
            cv = bg.frame(t)
            ctx.bgframe = cv
            sc.draw(cv, t)
        assert cv.size == (640, 360)


def test_word_times_follow_speech():
    words = [{"w": "سلام", "s": 0.3, "e": 0.6}, {"w": "دوستان", "s": 0.7, "e": 1.1}, {"w": "عزیز", "s": 1.5, "e": 1.8}]
    tt = motion.word_times("سلام دوستان عزیز", words)
    assert abs(tt[0] - 0.3) < 1e-6 and abs(tt[2] - 1.5) < 1e-6


def test_callouts_render(tmp_path):
    brand = {"colors": {"primary": "#FFD400", "accent": "#E53935"}}
    out = motion.render_callouts([{"s": 0.1, "e": 0.9, "text": "Qwen4", "x": 0.8, "y": 0.3, "style": "box"}], 1.0, 320, 180, 10, brand,
                                 tmp_path / "c.mov")
    assert out.exists() and out.stat().st_size > 0
    assert len(motion.callout_positions(5)) == 5
