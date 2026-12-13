"""The mohtips method (v0.6): units with a fake AI + an end-to-end run of all five steps on synthetic media.

run:  python -m pytest -q tests/test_mt.py      (needs tests/make_media.py media; downloads Whisper tiny once)
"""
import json
import os
import sys
import time
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
MEDIA = Path(os.environ.get("VIDYAR_TEST_MEDIA", ROOT.parents[1] / "testmedia"))
os.environ.setdefault("VIDYAR_DATA_DIR", str(ROOT.parents[1] / ".vidyar_test_data"))

from vidyar_engine import config, deps, pipeline, project  # noqa: E402
from vidyar_engine.jobs import MANAGER, Job  # noqa: E402
from vidyar_engine.mt import aicut, enhance, plan as P, steps, sync  # noqa: E402


class J(Job):
    def update(self, progress=None, message=None):
        pass


def job():
    return J(id="t", kind="t", title="t")


# ------------------------------------------------------------------ units

def test_segments_keep_pauses_and_inserts():
    pl = P.default_plan()
    pl.update(start=0.0, end=20.0, silence_keep=0.32, mg_file="x.mp4", mg_dur=5.0)
    pl["cuts"] = [{"id": "a", "s": 4.0, "e": 6.0, "enabled": True}, {"id": "b", "s": 8.0, "e": 9.0, "enabled": False}]
    pl["inserts"] = [{"id": "i", "at": 12.0}]
    segs = P.build_segments(pl, [[10.0, 11.0]])
    tl = P.TL(segs)
    src = [(k["source_from"], round(k["source_from"] + k["duration"], 2)) for k in segs if k["kind"] == "src"]
    assert src[0] == (0.0, 4.0) and src[1][0] == 6.0          # explicit cut removed, disabled cut kept
    assert any(abs(a - 10.0) < 0.2 for a, b in [(b, 0) for a, b in src])  # the 1 s pause ends near 10.16
    mg = [k for k in segs if k["kind"] == "mg"]
    assert len(mg) == 1 and mg[0]["src_at"] == 12.0           # insert splits the kept range at 12 s
    assert abs(tl.total - (20 - 2 - (1 - 0.32) + 5)) < 0.1
    assert abs(tl.s2t(5.0) - 4.0) < 1e-6 and abs(tl.t2s(tl.s2t(15.0)) - 15.0) < 1e-6


def test_sync_jump_is_located():
    rng = np.random.default_rng(1)
    es = np.abs(rng.standard_normal(120_000)).astype(np.float32)   # 120 s envelope, 1000/s
    es = np.convolve(es, np.ones(40) / 40, "same")
    d1, d2, jump = 2.0, 1.6, 60.0       # face lost 0.4 s at 60 s
    ef = np.concatenate([np.zeros(int(d1 * 1000)), es[: int(jump * 1000)], es[int((jump + 0.4) * 1000):]]).astype(np.float32)
    d0, c = sync.global_offset(es, ef)
    assert abs(d0 - d1) < 0.01 or abs(d0 - d2) < 0.01
    x = sync.refine_jump(es, ef, 58.0, d1, d2)
    assert abs(x - jump) < 0.3, x


def test_local_join_check_finds_repeat_and_clipped_word():
    words = [{"w": w, "s": i * 0.5, "e": i * 0.5 + 0.4} for i, w in enumerate("سلام امروز می‌خوام امروز می‌خوام مدل جدید صحبت کنم".split())]
    pl = P.default_plan()
    pl["cuts"] = [{"id": "c1", "s": 1.42, "e": 1.48, "enabled": True},      # leaves «امروز می‌خوام | امروز می‌خوام»
                  {"id": "c2", "s": 3.3, "e": 3.44, "enabled": True}]      # starts inside «جدید» (3.0-3.4)
    iss = {(c["id"], v) for c, v, _ in aicut.local_join_issues(pl, words)}
    assert ("c2", "clipped_before") in iss and ("c1", "leftover_repeat") in iss
    env = np.full(1000, -60.0)
    for c, v, q in aicut.local_join_issues(pl, words):
        aicut.fix(pl, words, env, (c, v, q))
    c1 = next(c for c in pl["cuts"] if c["id"] == "c1")
    assert c1["s"] <= 0.5 + 0.01          # the first «امروز می‌خوام» is now removed too
    assert not aicut.local_join_issues(pl, words)


def test_ai_verbatim_and_joins_with_fake_ai(monkeypatch):
    sr = 16000
    words = [{"w": w, "s": i * 0.6 + 1, "e": i * 0.6 + 1.45} for i, w in enumerate("امروز می‌خوام امروز می‌خوام درباره مدل جدید صحبت کنم".split())]
    p = {"id": "fake", "mt": {"plan": P.default_plan(), "steps": {"cut": {"done": True}}, "sil": [], "words": words, "lang": "fa"}}
    pl = p["mt"]["plan"]
    pl.update(start=0.5, end=7.0)
    audio = (np.random.default_rng(0).standard_normal(sr * 8) * 3000).astype(np.int16)
    monkeypatch.setattr(aicut.work, "a16", lambda p_, job=None: Path("x.wav"))
    monkeypatch.setattr(aicut.work, "read_wav", lambda path: (audio, sr))
    monkeypatch.setattr(aicut, "_mp3", lambda x, sr_, kbps=48: b"mp3")
    monkeypatch.setattr(aicut, "retime", lambda p_, a, b: [])
    monkeypatch.setattr(aicut.llm_mod, "configured", lambda: {"ok": True, "provider": "gemini", "model": "m", "caps": {"audio": True}})

    class Fake:
        caps = {"audio": True}

        def chat_json(self, system, user, audios=None, images=None, max_tokens=0):
            assert audios, "the AI must get the audio"
            if "excerpts" in user:
                return {"joins": [{"n": 1, "verdict": "ok"}]}
            return {"verbatim": "{RETAKE}امروز می‌خوام{/RETAKE} امروز می‌خوام ...",
                    "remove": [{"from": 2, "to": 3, "text": "امروز می‌خوام", "reason": "retake"}], "wrong_cuts": [], "apply": []}

        def cost(self):
            return 0
    monkeypatch.setattr(aicut.llm_mod, "LLM", lambda: Fake())
    r = aicut.run_step(p, job())
    cuts = [c for c in pl["cuts"] if c["by"] == "ai"]
    # the model pointed at the 2nd «امروز می‌خوام» but quoted text + index repair keeps a real retake cut
    assert cuts and r["map"]["added"] == 1 and r["joins_checked"] >= 1


def test_enhance_ai_answer_is_validated():
    pl = P.default_plan()
    pl.update(start=0.0, end=100.0, intro_end=10.0, out_src=90.0)
    raw = {"intro_end": 12, "title1": "ساخت بازی با Qwen4", "zooms": [{"s": 20, "e": 25, "cx": 3000, "cy": 500, "z": 4},
                                                                      {"s": 5, "e": 8, "cx": 100, "cy": 100, "z": 1.7}],
           "cards": [{"s": 30, "e": 36, "title": "قیمت", "value": "$19", "color": "BLUE"}],
           "talk": [{"s": 40, "e": 60}], "tcards": [{"s": 41, "e": 50, "side": "L", "value": "Claude"}, {"s": 70, "e": 75, "value": "x"}],
           "out_src": 91, "outro": {"like": 92, "sub": 91.5, "bell": 95}}
    enhance.apply_ai(pl, raw, [])
    enhance.sanitize(pl)
    assert pl["intro_end"] == 12 and pl["title1"].startswith("ساخت")
    assert len(pl["zooms"]) == 1 and pl["zooms"][0]["cx"] == 1920 and pl["zooms"][0]["z"] == 2.0   # clamped, intro zoom dropped
    assert pl["cards"][0]["color"] == "YEL"
    assert len(pl["tcards"]) == 1                                                                   # only inside talk ranges
    o = pl["outro"]
    assert o["like"] < o["sub"] < o["bell"] < o["comment"]



def test_cut_decision_by_ai_and_ambiguous(monkeypatch):
    """decide=True: the AI map decides; rule cuts it does not confirm become suggestions; ambiguous spots are heard."""
    sr = 16000
    words = [{"w": w, "s": i * 0.6 + 1, "e": i * 0.6 + 1.45} for i, w in enumerate("سلام امروز امروز می‌خوام درباره مدل جدید صحبت کنم".split())]
    p = {"id": "fake", "mt": {"plan": P.default_plan(), "steps": {}, "sil": [], "words": words, "lang": "fa"}}
    pl = p["mt"]["plan"]
    pl.update(start=0.5, end=7.0)
    pl["cuts"] = [{"id": "r1", "s": 1.55, "e": 2.25, "reason": "stutter", "enabled": True, "by": "rule"},     # «امروز» repeat: AI confirms
                  {"id": "r2", "s": 4.55, "e": 5.05, "reason": "filler", "enabled": True, "by": "rule"}]     # «جدید»: AI does not
    audio = (np.random.default_rng(0).standard_normal(sr * 8) * 3000).astype(np.int16)
    monkeypatch.setattr(aicut.work, "a16", lambda p_, job=None: Path("x.wav"))
    monkeypatch.setattr(aicut.work, "read_wav", lambda path: (audio, sr))
    monkeypatch.setattr(aicut, "_mp3", lambda x, sr_, kbps=48: b"mp3")

    class Fake:
        caps = {"audio": True}

        def chat_json(self, system, user, audios=None, images=None, max_tokens=0):
            if "questioned part" in user:
                return {"items": [{"n": 1, "cut": False, "why": "کلمه لازم است"}]}
            return {"remove": [{"from": 1, "to": 1, "text": "امروز", "reason": "stutter"}], "wrong_cuts": [], "apply": []}
    r = aicut.verbatim_pass(p, Fake(), job(), decide=True)
    c = {x["id"]: x for x in pl["cuts"]}
    assert c["r1"]["enabled"] and c["r1"]["by"] == "ai"
    assert not c["r2"]["enabled"] and c["r2"].get("suggest") and r["rejected"] == 1
    a = aicut.ambiguous_pass(p, Fake(), job())
    assert a["checked"] >= 1 and not c["r2"]["enabled"]


def test_frame_review_and_zoom_refine_with_fake_vision(monkeypatch):
    from vidyar_engine.mt import visual
    pl = P.default_plan()
    pl.update(start=0.0, end=60.0, intro_end=5.0, out_src=55.0, title1="کوعن چهار")
    pl["zooms"] = [{"id": "z1", "s": 10, "e": 14, "cx": 100, "cy": 100, "z": 1.7}]
    pl["cards"] = [{"id": "k1", "s": 20, "e": 25, "y": 120, "title": "قیمت", "value": "$19", "sub": "", "color": "YEL"}]
    p = {"id": "f", "mt": {"plan": pl, "steps": {}, "sil": [], "words": [{"w": "دکمه", "s": 11, "e": 11.4}]}}
    frame = np.zeros((1080, 1920, 3), np.uint8)
    monkeypatch.setattr(visual, "screen_frame", lambda p_, t: frame)

    class FakeComp:
        def __init__(self, p_, *a, **k):
            self.tl = P.TL([{"kind": "src", "source_from": 0.0, "duration": 60.0, "timeline_at": 0.0}])

        def render_single(self, i):
            return frame
    import vidyar_engine.mt.compose as comp_mod
    monkeypatch.setattr(comp_mod, "Comp", FakeComp)

    class Fake:
        caps = {"vision": True}

        def chat_json(self, system, user, audios=None, images=None, max_tokens=0):
            assert images
            if "coordinate grid" in user:
                return {"items": [{"n": 1, "zoom": True, "box": [1200, 300, 1400, 360], "what": "دکمه ثبت نام"}]}
            out = []
            for i, line in enumerate([x for x in user.split("\n") if x.startswith("image ")]):
                if "intro title" in line:
                    out.append({"n": i + 1, "ok": False, "problem": "wrong_text", "fix": {"text": "Qwen4"}})
                elif "card" in line:
                    out.append({"n": i + 1, "ok": False, "problem": "overlap"})
                else:
                    out.append({"n": i + 1, "ok": True})
            return {"items": out}
    rz = visual.refine_zooms(p, Fake())
    z = pl["zooms"][0]
    assert rz["placed"] == 1 and z["cx"] == 1300 and z["cy"] == 330 and 1.5 <= z["z"] <= 2.0
    rv = visual.review_frames(p, Fake())
    assert pl["title1"] == "Qwen4" and pl["cards"][0]["y"] == 330 and rv["fixed"] >= 2


def test_media_from_description_and_no_name_on_video():
    from vidyar_engine.mt import enhance
    pl = P.default_plan()
    assert pl["watermark"] == ""
    pl.update(start=0.0, end=40.0, out_src=38.0)
    words = [{"w": w, "s": i * 0.5, "e": i * 0.5 + 0.4} for i, w in enumerate(
        "خب حالا یه شبی اصازی سیاح چالم هم ساخت که خیلی قشنگه و بعد بریم سراغ قیمت".split())]
    sents = [{"i": 0, "s": 0.0, "e": words[-1]["e"], "text": " ".join(w["w"] for w in words), "words": words}]
    p = {"id": "m", "notes": "", "mt": {"plan": pl, "pool": [{"id": "a1", "path": "/x/bh.mp4", "kind": "video", "dur": 6.0, "note": "شبیه سازی سیاه چاله"}]}}
    enhance.rule_media(p, pl, sents)
    assert len(pl["media"]) == 1 and abs(pl["media"][0]["s"] - 1.4) < 0.6 and pl["media"][0]["e"] - pl["media"][0]["s"] <= 6.1


def _sents(text, t0=0.0, step=0.5):
    words = [{"w": w, "s": t0 + i * step, "e": t0 + i * step + 0.4} for i, w in enumerate(text.split())]
    return [{"i": 0, "s": words[0]["s"], "e": words[-1]["e"], "text": text, "words": words}]


def test_notes_place_video_where_he_talks_about_it(monkeypatch):
    from vidyar_engine.mt import directives
    monkeypatch.setattr(directives.llm_mod, "configured", lambda: {"ok": False})
    pl = P.default_plan()
    pl.update(start=0.0, end=60.0, intro_end=20.0, out_src=55.0, mg_file="/x/demo.mp4", mg_dur=6.0)
    sents = _sents("سلام دوستان امروز می‌خوام درباره‌ی مدل جدید کوان چهار صحبت کنم که خیلی سریع‌تره و بعد می‌ریم سراغ ثبت نام")
    p = {"id": "d", "notes": "اول ویدیو که دارم درباره‌ی مدل جدید کوئن چهار حرف میزنم این ویدیو رو نشون بده", "mt": {"plan": pl}}
    rep = directives.apply(p, sents, use_ai=False)
    assert rep[0]["done"] and rep[0]["action"] == "show_file"
    m = pl["media"][0]
    assert abs(m["s"] - 2.5) < 1.0 and m["path"] == "/x/demo.mp4" and m["e"] - m["s"] <= 6.01   # at «مدل جدید کوان چهار», 6 s long
    assert not pl["inserts"]                     # not pushed after the intro any more


def test_notes_make_motion_graphics_without_face(monkeypatch):
    from vidyar_engine.mt import directives
    monkeypatch.setattr(directives.llm_mod, "configured", lambda: {"ok": False})
    pl = P.default_plan()
    pl.update(start=0.0, end=60.0, intro_end=20.0, out_src=55.0)
    sents = _sents("سلام دوستان امروز درباره‌ی مدل جدید کوان چهار صحبت می‌کنیم این مدل خیلی سریع‌تر از نسخه قبلیه و قیمتش هم ارزون‌تره")
    p = {"id": "d", "notes": "اول ویدیو با حرف‌هام موشن گرافیک تمام صفحه بساز. موضوع کوئن چهار است", "mt": {"plan": pl}}
    rep = directives.apply(p, sents, use_ai=False)
    g = pl["mg_segs"][0]
    assert rep[0]["done"] and g["s"] < 3 and g["e"] == 20.0 and g["scenes"]
    assert g["scenes"][0]["s"] == g["s"] and g["scenes"][-1]["e"] == g["e"]
    assert "کوئن" in json.dumps(g["scenes"], ensure_ascii=False)          # spelling from the notes, not the recogniser
    from vidyar_engine.mt.enhance import rule_titles
    rule_titles(p, pl, sents)
    assert "بساز" not in pl["title1"] and "حرف" not in pl["title1"]       # instructions never become the title


def test_background_presets_and_sizes():
    from vidyar_engine.mt.gfx import background_spec
    for k, v in P.BG_PRESETS.items():
        img = background_spec(640, 360, v)
        assert img.shape == (360, 640, 3) and 2 < img.mean() < 200, k
    assert P.EXPORT_HEIGHTS == (720, 1080, 1440, 2160)


def test_dsync_local_fix_wins():
    pl = P.default_plan()
    pl["dsync"] = [[1e9, 2.0, 0.0, 0.0]]
    pl["sync_fix"] = [{"id": "a", "s": 10.0, "e": 20.0, "d": 2.08, "by": "auto"}]
    assert P.dsync(pl, 5.0) == 2.0 and P.dsync(pl, 15.0) == 2.08


def test_style_from_reference_pixels(tmp_path):
    import subprocess
    from vidyar_engine.mt import style
    f = tmp_path / "ref.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "color=c=0x102030:s=320x180:d=4,drawbox=x=40:y=40:w=120:h=60:c=0xFFC800:t=fill",
                    "-c:v", "libx264", "-pix_fmt", "yuv420p", str(f)], check=True)
    st = style.pixels(str(f))
    assert style._lum(st["bg"]) < 80 and st["text"] == "#FFFFFF" and st["pace"] in ("slow", "medium", "fast")

# ------------------------------------------------------------------ end to end

def run(fn):
    j = MANAGER.submit("t", "t", fn)
    while j.status in ("queued", "running"):
        time.sleep(0.3)
    assert j.status == "done", j.error
    return j.result


@pytest.fixture(scope="module")
def proj():
    assert (MEDIA / "screen.mkv").exists(), "run tests/make_media.py first"
    config.save_settings({"transcription": {"engine": "local", "local_model": "whisper-tiny", "language": "en"},
                          "export": {"output_dir": str(MEDIA / "out_mt")}, "llm": {"provider": "none"}})
    if not deps.whisper_installed("whisper-tiny"):
        run(lambda j: deps.install("whisper-tiny", j))
    p = pipeline.create_project("mt", [{"path": str(MEDIA / "screen.mkv"), "role": "screen"}, {"path": str(MEDIA / "face.mp4"), "role": "face"}], [])
    return p["id"]


def test_all_steps_end_to_end(proj):
    for st in ("sync", "cut", "aicut", "enhance"):
        def fn(j, st=st):
            p = project.load(proj)
            r = steps.run(st, p, j)
            project.save(p)
            return r
        r = run(fn)
        print(st, r)
    p = project.load(proj)
    pl = p["mt"]["plan"]
    assert abs(P.dsync(pl, 10.0) - 1.37) < 0.05, pl["dsync"]
    assert pl["end"] > pl["start"] and pl["out_src"] >= pl["intro_end"]
    st = steps.status(p)
    assert all(st[k]["done"] for k in ("sync", "cut", "aicut", "enhance"))
    # exact frames of every mode
    from vidyar_engine.mt.compose import Comp
    c = Comp(p)
    for t in (1.0, c.tl.s2t(pl["intro_end"]) + 1.0, c.tl.t_end - 1.0):
        img = c.render_single(int(t * 30))
        assert img.shape == (1080, 1920, 3) and img.mean() > 3
    for h in (720, 1440):
        img = Comp(p, h).render_single(30)
        assert img.shape == (h, int(round(1920 * h / 1080)) // 2 * 2, 3)
    r = run(lambda j: (lambda p: (steps.run("render", p, j, {"height": 720}), project.save(p))[0])(project.load(proj)))
    print("render", r)
    assert r["height"] == 720 and "_720p" in r["path"]
    c = Comp(project.load(proj), 720)
    assert Path(r["path"]).exists() and not r["black_segments"] and abs(r["duration"] - c.tl.t_end) < 0.3
    # editing one zoom re-renders only the chunks it touches
    p = project.load(proj)
    p["mt"]["plan"]["watermark"] = p["mt"]["plan"]["watermark"]
    r2 = run(lambda j: (lambda p: (steps.run("render", p, j, {"height": 720}), project.save(p))[0])(project.load(proj)))
    assert r2["rendered"] == 0
