"""Review loop end-to-end: AI cut review, opening on the presenter, sabotaged cuts fixed, final render."""
import os
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
MEDIA = Path(os.environ.get("VIDYAR_TEST_MEDIA", ROOT.parents[1] / "testmedia"))
os.environ.setdefault("VIDYAR_DATA_DIR", str(ROOT.parents[1] / ".vidyar_test_data"))

from vidyar_engine import config, cutreview, deps, director, llm as llm_mod, pipeline, project, review  # noqa: E402
from vidyar_engine.jobs import MANAGER  # noqa: E402


def run_job(fn):
    j = MANAGER.submit("t", "t", fn)
    while j.status in ("queued", "running"):
        time.sleep(0.3)
    assert j.status == "done", j.error
    return j.result


class FakeLLM:
    small = False
    caps = {"text": True, "vision": True, "audio": True}
    meta = {"online": True, "name": "fake"}
    usage = {"in": 0, "out": 0}
    calls = {"cut": 0, "listen": 0, "zoom": 0}

    def __init__(self, *a, **k):
        pass

    def cost(self):
        return 0.0

    def chat_json(self, system, user, images=None, max_tokens=0, retries=1, audios=None):
        if "Return the FINAL list of word ranges" in user:
            FakeLLM.calls["cut"] += 1
            # words 6..11 = "today we will learn how to," (failed first take), 21 = "um,"
            return {"remove": [{"from": 6, "to": 11, "reason": "retake"}, {"from": 21, "to": 21, "reason": "filler"},
                               {"from": 0, "to": 5, "reason": "retake"}]}  # last one is invalid (said once) -> ignored
        if audios:
            FakeLLM.calls["listen"] += 1
            return {"clips": [{"i": 0, "problem": "cut_word", "side": "after", "note": "first word clipped"}]}
        if images and "yellow rectangle" in user:
            FakeLLM.calls["zoom"] += 1
            return {"zooms": [{"i": 0, "verdict": "move", "box": [0.1, 0.1, 0.4, 0.3]}]}
        if "\"intro_end\"" in user:
            return {"intro_end": 1, "outro_start": 4, "sections": [{"start": 0, "title": "شروع"}], "motion_ranges": [],
                    "examples": [{"start": 3, "end": 3, "label": "نمونه"}], "intro_style": "teaser"}
        if "Pick at most" in user:
            return {"zooms": [{"sentence": 3, "target": "button"}], "keywords": []}
        return {}


@pytest.fixture()
def fake_ai(monkeypatch):
    monkeypatch.setattr(llm_mod, "configured", lambda: {"ok": True, "provider": "fake", "model": "fake", "online": True,
                                                         "caps": FakeLLM.caps})
    monkeypatch.setattr(llm_mod, "LLM", FakeLLM)


def test_review_loop(fake_ai):
    config.save_settings({"transcription": {"engine": "local", "local_model": "whisper-tiny", "language": "en"},
                          "export": {"output_dir": str(MEDIA / "out")}, "brand": {"outro_seconds": 5}, "qc": {"rounds": 2}})
    if not deps.whisper_installed("whisper-tiny"):
        run_job(lambda j: deps.install("whisper-tiny", j))
    p = pipeline.create_project("review", [{"path": str(MEDIA / "screen.mkv"), "role": "screen"},
                                           {"path": str(MEDIA / "face.mp4"), "role": "face"}], [])
    pid = p["id"]
    run_job(lambda j: pipeline.auto_edit(project.load(pid), j, {"director": True}))
    p = project.load(pid)
    ar = p["cuts"].get("ai_review") or {}
    print("ai cut review", ar, [(r["s"], r["e"], r["reason"], r.get("ai")) for r in p["cuts"]["removals"]])
    assert ar.get("ranges", 0) >= 2, ar
    words = p["transcript"]["words"]
    assert words[0]["w"].lower().startswith("hello") and "ws" in words[0], "refined word boundaries stored"
    assert not any(r["s"] <= (words[2]["s"] + words[2]["e"]) / 2 <= r["e"] for r in p["cuts"]["removals"] if r["enabled"]), \
        "a sentence said once must never be removed"
    opens = [f for f in p["layout"]["face_ranges"] if f.get("open")]
    print("opening face range", opens)
    assert opens and opens[0]["s"] == 0.0 and opens[0]["e"] > words[0]["s"]
    # sabotage: a cut that ends in the middle of "application"
    w = next(w for w in words if w["w"].lower().startswith("application"))
    p["cuts"]["removals"].append({"id": "bad", "s": round(w["s"] - 0.4, 3), "e": round((w["s"] + w["e"]) / 2 - 0.02, 3),
                                  "reason": "manual", "enabled": True})
    p["zooms"].append({"id": "z1", "s": 20.0, "e": 23.0, "x": 0.5, "y": 0.5, "z": 1.8, "enabled": True})
    project.save(p)
    out = run_job(lambda j: review.finalize(project.load(pid), j))
    rep = project.load(pid)["qc"]
    print("final", out["qc"], [(r["round"], r["found"], r["fixed"], r["edges"]) for r in rep["review"]])
    print("items", [(i["kind"], i["src"]) for i in rep["fixed"]][:10])
    assert Path(out["render"]["path"]).exists()
    assert rep["review"][0]["edges"] >= 1, "the mid-word cut must be repaired"
    assert FakeLLM.calls["listen"] >= 1 and FakeLLM.calls["zoom"] >= 1
    assert len(rep["checklist"]) == 13
    q = project.load(pid)
    bad = next((r for r in q["cuts"]["removals"] if r["id"] == "bad"), None)
    assert bad is None or not (w["s"] < bad["e"] < w["e"]), bad
    z = next(z for z in q["zooms"] if z["id"] == "z1")
    assert z.get("checked") and abs(z["x"] - 0.25) < 0.01, z
