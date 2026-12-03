"""End-to-end engine test on synthetic media (run: python -m pytest -s tests/test_pipeline.py).

Requires ffmpeg on PATH and downloads Whisper tiny (75 MB) on first run.
"""
import os
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
MEDIA = Path(os.environ.get("VIDYAR_TEST_MEDIA", ROOT.parents[1] / "testmedia"))
os.environ.setdefault("VIDYAR_DATA_DIR", str(ROOT.parents[1] / ".vidyar_test_data"))

from vidyar_engine import config, deps, pipeline, project, render, smart, nle_export, reels  # noqa: E402
from vidyar_engine.jobs import MANAGER  # noqa: E402


def run_job(kind, fn):
    j = MANAGER.submit(kind, kind, fn)
    while j.status in ("queued", "running"):
        time.sleep(0.3)
    assert j.status == "done", j.error
    return j.result


@pytest.fixture(scope="module")
def proj():
    assert (MEDIA / "screen.mkv").exists(), "run tests/make_media.py first"
    config.save_settings({"transcription": {"engine": "local", "local_model": "whisper-tiny", "language": "en"},
                          "export": {"output_dir": str(MEDIA / "out")}})
    if not deps.whisper_installed("whisper-tiny"):
        run_job("install", lambda j: deps.install("whisper-tiny", j))
    p = pipeline.create_project("test", [{"path": str(MEDIA / "screen.mkv")}, {"path": str(MEDIA / "face.mp4")}], [])
    return p["id"]


def test_roles_and_sync(proj):
    p = project.load(proj)
    roles = {s["name"]: s["role"] for s in p["sources"]}
    print("roles", roles)
    # synthetic media has no faces: force roles like the UI does
    for s in p["sources"]:
        s["role"] = "screen" if s["name"] == "screen.mkv" else "face"
    p["master"] = next(s["id"] for s in p["sources"] if s["role"] == "screen")
    project.save(p)
    res = run_job("sync", lambda j: pipeline.do_sync(project.load(proj), j)["sync"])
    print("sync", res)
    assert abs(res["offset"] - 1.37) < 0.03, res


def test_auto_edit(proj):
    p = project.load(proj)
    p["audio_locked"] = True
    p["audio_source"] = p["master"]
    project.save(p)
    res = run_job("auto", lambda j: pipeline.auto_edit(project.load(proj), j, {"subtitles": True, "auto_zoom": True}))
    p = project.load(proj)
    words = p["transcript"]["words"]
    print("words:", " ".join(w["w"] for w in words))
    for r in p["cuts"]["removals"]:
        print(f"  cut {r['s']:.2f}-{r['e']:.2f} {r['reason']} {r.get('text', '')}")
    print("stats", res["stats"])
    reasons = {r["reason"] for r in p["cuts"]["removals"]}
    assert "silence" in reasons
    assert "retake" in reasons
    assert res["stats"]["final"] < res["stats"]["original"] - 3


def _fake_music(path: Path) -> str:
    import numpy as np
    import soundfile as sf
    sr = 48000
    t = np.arange(sr * 8) / sr
    x = 0.2 * (np.sin(2 * np.pi * 220 * t) + np.sin(2 * np.pi * 277 * t) + np.sin(2 * np.pi * 330 * t)) / 3
    sf.write(str(path), x.astype("float32"), sr)
    return str(path)


def test_render(proj):
    config.save_settings({"brand": {"music": _fake_music(MEDIA / "music.wav"), "outro": True, "outro_seconds": 5}})
    p = project.load(proj)
    # simulate a moving face track to exercise the face-following crop (sendcmd)
    face = next(s for s in p["sources"] if s["role"] == "face")
    import json
    track = [[t / 2, 0.3 + 0.4 * (t / 60), 0.4, 0.3] for t in range(0, 60)]
    (project.cache_dir(proj) / f"facetrack_{face['id']}.json").write_text(json.dumps(track))
    p["layout"]["face_ranges"] = [{"id": "x", "s": 5.0, "e": 7.0}]
    p["overlays"].append({"id": "t1", "type": "text", "s": 1.5, "e": 4.0, "text": "سلام دنیا ChatGPT 2025", "enabled": True})
    p["zooms"].append({"id": "z1", "s": 9.0, "e": 13.0, "x": 0.3, "y": 0.3, "z": 1.8, "enabled": True})
    project.save(p)
    res = run_job("render", lambda j: render.render(project.load(proj), j))
    print("render", res)
    assert Path(res["path"]).exists()
    from vidyar_engine.ffmpeg_utils import probe
    info = probe(res["path"])
    assert abs(info["duration"] - res["duration"]) < 0.25, (info["duration"], res["duration"])
    assert res["outro"], res


def test_finalize_with_qc(proj):
    from vidyar_engine import qc
    p = project.load(proj)
    # sabotage: cut into the middle of a kept word so the QC must find and fix it
    w = next(w for w in p["transcript"]["words"] if w["w"].lower().startswith("application"))
    p["cuts"]["removals"].append({"id": "bad1", "s": round((w["s"] + w["e"]) / 2 + 0.02, 3), "e": round(w["e"] + 0.3, 3),
                                  "reason": "manual", "enabled": True})
    project.save(p)
    out = run_job("final", lambda j: qc.finalize(project.load(proj), j, use_ai=False))
    rep = project.load(proj)["qc"]
    print("qc", out["qc"], [(i["kind"], i["t"], i["msg"]) for i in rep.get("fixed", [])][:6], rep["loudness"])
    assert any(i["kind"] == "clipped_word" for i in rep.get("fixed", []))
    assert rep["rounds"] == 1
    assert rep["loudness"]["I"] is not None and abs(rep["loudness"]["I"] + 14) < 2


def test_nle_and_youtube(proj):
    p = project.load(proj)
    for fmt in ("xml", "fcpxml", "edl"):
        path = nle_export.export(p, fmt)
        assert path.exists() and path.stat().st_size > 100
    meta = run_job("yt", lambda j: smart.youtube_meta(project.load(proj), j, use_ai=False))
    print(meta["chapters_text"])


def test_reels(proj):
    p = project.load(proj)
    p["reels"]["settings"].update({"min_seconds": 5, "max_seconds": 15})
    project.save(p)
    res = run_job("reels", lambda j: reels.suggest(project.load(proj), j, 1, use_ai=False))
    assert res["candidates"]
    cid = res["candidates"][0]["id"]
    out = run_job("reel", lambda j: reels.render_reel(project.load(proj), cid, j))
    print("reel", out)
    assert Path(out["path"]).exists()
