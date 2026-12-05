"""Director + recipe + motion graphics end-to-end (rules mode and a simulated AI)."""
import os
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
MEDIA = Path(os.environ.get("VIDYAR_TEST_MEDIA", ROOT.parents[1] / "testmedia"))
os.environ.setdefault("VIDYAR_DATA_DIR", str(ROOT.parents[1] / ".vidyar_test_data"))

from vidyar_engine import config, deps, director, llm as llm_mod, pipeline, project, qc, recipe  # noqa: E402
from vidyar_engine.jobs import MANAGER  # noqa: E402


def run_job(fn):
    j = MANAGER.submit("t", "t", fn)
    while j.status in ("queued", "running"):
        time.sleep(0.3)
    assert j.status == "done", j.error
    return j.result


@pytest.fixture(scope="module")
def pid():
    config.save_settings({"transcription": {"engine": "local", "local_model": "whisper-tiny", "language": "en"},
                          "export": {"output_dir": str(MEDIA / "out")}, "brand": {"outro_seconds": 5}})
    if not deps.whisper_installed("whisper-tiny"):
        run_job(lambda j: deps.install("whisper-tiny", j))
    p = pipeline.create_project("director", [{"path": str(MEDIA / "screen.mkv"), "role": "screen"},
                                             {"path": str(MEDIA / "face.mp4"), "role": "face"}], [],
                                notes="از جمله «first open the application and choose your files» تا آخرش موشن گرافیک تمام‌صفحه بساز")
    assert p["recipe"] == "mohtips" and p["screen"]["style"] == "window" and p["audio_pref"] == "screen"
    run_job(lambda j: pipeline.auto_edit(project.load(p["id"]), j, {"director": False}))
    return p["id"]


def test_recipe_builtin():
    r = recipe.get("mohtips")
    assert "Screen Recording" in r["text"] and r["params"]["sfx"] == "pop"


def test_rules_director(pid):
    p = project.load(pid)
    assert p["audio_source"] == p["master"]          # screen-recording audio only
    d = run_job(lambda j: director.direct(project.load(pid), j, use_ai=False))
    p = project.load(pid)
    print("rules director", {k: d[k] for k in ("engine", "motion", "zooms", "keywords", "anchors")})
    assert d["engine"] == "rules"
    assert d["anchors"], "the quoted sentence in the notes must be found"
    assert p["motion"], "notes asked for motion graphics"
    assert p["motion"][0]["scenes"]


class FakeLLM:
    small = False
    caps = {"text": True, "vision": False, "audio": False}
    meta = {"online": True, "name": "fake"}
    usage = {"in": 0, "out": 0}

    def __init__(self, *a, **k):
        pass

    def cost(self):
        return 0.0

    def chat_json(self, system, user, images=None, max_tokens=0, retries=1, audios=None):
        if "\"intro_end\"" in user:
            return {"intro_end": 1, "outro_start": 4, "sections": [{"start": 0, "title": "شروع"}, {"start": 2, "title": "آموزش"}],
                    "motion_ranges": [{"start": 2, "end": 2, "why": "notes"}],
                    "examples": [{"start": 3, "end": 3, "label": "دکمه بزرگ"}], "intro_style": "teaser"}
        if "Design full-screen motion graphics" in user:
            return {"scenes": [{"type": "title", "start": 0, "end": 1.5, "data": {"title": "باز کردن برنامه", "icon": "computer"}},
                               {"type": "bullets", "start": 1.5, "end": 9, "data": {"items": [{"text": "برنامه را باز کنید", "icon": "touch_app"},
                                                                                              {"text": "فایل‌ها را انتخاب کنید", "icon": "folder"}]}},
                               {"type": "nonsense", "start": 2, "end": 3}]}
        if "Pick at most" in user:
            return {"zooms": [{"sentence": 3, "target": "big button"}], "keywords": [{"sentence": 3, "text": "Big Button", "icon": "touch_app"}]}
        return {}


def test_ai_director_and_render(pid, monkeypatch):
    monkeypatch.setattr(llm_mod, "configured", lambda: {"ok": True, "provider": "fake", "model": "fake", "online": True,
                                                         "caps": FakeLLM.caps})
    monkeypatch.setattr(llm_mod, "LLM", FakeLLM)
    d = run_job(lambda j: director.direct(project.load(pid), j))
    p = project.load(pid)
    print("ai director", {k: d[k] for k in ("engine", "motion", "zooms", "keywords", "clips", "report")})
    assert d["engine"].startswith("ai:")
    assert p["motion"] and [s["type"] for s in p["motion"][0]["scenes"]] == ["title", "bullets"]
    assert any(o["type"] == "keyword" for o in p["overlays"])
    assert any(o["type"] == "clip" for o in p["overlays"]), "teaser clip in the intro"
    out = run_job(lambda j: qc.finalize(project.load(pid), j, use_ai=False))
    rep = project.load(pid)["qc"]
    print("final", out["render"]["path"], out["render"]["duration"], out["qc"])
    print("checklist", [(c["n"], c["status"]) for c in rep["checklist"]])
    assert Path(out["render"]["path"]).exists()
    assert len(rep["checklist"]) == 13
    assert not [i for i in rep["issues"] if i["kind"] == "black"]
