"""Run the real pipeline on the realistic recording and score it against the ground truth.

usage: python evaluate.py <media dir> <stage>   stages: setup | edit | review | render | score
Uses VIDYAR_DATA_DIR. Each stage is resumable (project on disk), so long runs survive restarts.
"""
import json
import os
import sys
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from vidyar_engine import config, cutter, project, render  # noqa: E402
from vidyar_engine.jobs import MANAGER  # noqa: E402

MEDIA = Path(sys.argv[1]).resolve()
STAGE = sys.argv[2] if len(sys.argv) > 2 else "score"
TRUTH = json.load(open(MEDIA / "truth.json"))
PIDF = MEDIA / "pid.txt"


def run(fn):
    j = MANAGER.submit("t", "t", fn)
    last = ""
    while j.status in ("queued", "running"):
        time.sleep(1)
        if j.message != last:
            last = j.message
    if j.status != "done":
        raise SystemExit(f"FAILED: {j.error}")
    return j.result


def pid():
    return PIDF.read_text().strip()


def cut_score(p):
    """Per ground-truth segment: share of its duration removed. keep -> should be ~0, cut -> ~1."""
    rem = [r for r in p["cuts"]["removals"] if r.get("enabled", True)]
    rows, bad = [], 0
    for s in TRUTH["segments"]:
        a, b = s["s"], s["e"]
        cov = sum(max(0, min(b, r["e"]) - max(a, r["s"])) for r in rem) / max(1e-3, b - a)
        ok = cov < 0.08 if s["label"] == "keep" else cov > 0.8
        bad += not ok
        rows.append(("OK " if ok else "XX ") + f"{s['label']:4s} {cov:5.0%}  {s['s']:6.2f}-{s['e']:6.2f}  {s['text'][:60]}")
    # pauses: every gap > 0.9 s in truth must be shortened
    long_gaps = 0
    segs = TRUTH["segments"]
    for x, y in zip(segs, segs[1:]):
        if y["s"] - x["e"] > 0.9:
            cov = sum(max(0, min(y["s"], r["e"]) - max(x["e"], r["s"])) for r in rem)
            long_gaps += (y["s"] - x["e"] - cov) > 0.9
    return bad, long_gaps, rows


def main():
    if STAGE == "setup":
        config.save_settings({"transcription": {"engine": "local", "local_model": "whisper-small", "language": "fa"},
                              "export": {"output_dir": str(MEDIA / "out"), "resolution": int(os.environ.get("RES", "720"))},
                              "brand": {"bell_sound": str(MEDIA / "bell.wav"), "like_icon": str(MEDIA / "like.png"),
                                        "bell_icon": str(MEDIA / "bell.png"), "outro_seconds": 6},
                              "qc": {"rounds": 1}, "first_run_done": True})
        from vidyar_engine import pipeline
        p = pipeline.create_project("realtest", [{"path": str(MEDIA / "screen.mp4"), "role": "screen"},
                                                 {"path": str(MEDIA / "face.mp4"), "role": "face"}],
                                    [str(MEDIA / "music.mp3")],
                                    notes="از جمله «از نظر فنی، یکی از مهم‌ترین تغییرات کوئن چهار» تا آخر جمله بعدی موشن گرافیک تمام‌صفحه بساز. "
                                          "در اینترو مثال‌های ساخت بازی و سیاه‌چاله را نشان بده.")
        PIDF.write_text(p["id"])
        print("project", p["id"])
    elif STAGE == "edit":
        from vidyar_engine import pipeline
        run(lambda j: pipeline.auto_edit(project.load(pid()), j, {"director": True, "use_ai": os.environ.get("AI") == "1"}))
        print("edit done")
    elif STAGE == "review":
        from vidyar_engine import review
        out = run(lambda j: review.finalize(project.load(pid()), j))
        print("review", out["qc"], out["render"]["path"])
    elif STAGE == "render":
        out = run(lambda j: render.render(project.load(pid()), j))
        print("render", out["path"], out["duration"])
    if STAGE in ("edit", "review", "render", "score"):
        score(project.load(pid()))


def score(p):
    words = p["transcript"]["words"]
    print("\n== transcript (whisper):", " ".join(w["w"] for w in words))
    bad, gaps, rows = cut_score(p)
    print("\n== cuts vs truth")
    print("\n".join(rows))
    print(f"wrong segments: {bad} / {len(TRUTH['segments'])}   long pauses left: {gaps}")
    print("removals:", [(r["s"], r["e"], r["reason"], r.get("text", "")[:25]) for r in p["cuts"]["removals"] if r.get("enabled", True)])
    sy = p.get("sync") or {}
    print("\n== sync: offset", sy.get("offset"), "drift", sy.get("drift"), "linear", sy.get("linear"), "vmap", sy.get("vmap"),
          "truth: offset", TRUTH["face_lead"], "then", TRUTH["face_lead"] - TRUTH["pause_len"], "after master", round(TRUTH["pause_at_master"], 2))
    ff = project.face_time_fn(p)
    errs = []
    for t in np.arange(2, TRUTH["duration"] - 2, 1.0):
        true = t + TRUTH["face_lead"] - (TRUTH["pause_len"] if t + TRUTH["face_lead"] >= TRUTH["pause_at_master"] + TRUTH["face_lead"] + TRUTH["pause_len"] else 0)
        if abs(t - TRUTH["pause_at_master"]) < 1.5:
            continue
        errs.append(abs(ff(t) - true))
    print("   face-time error: median %.3f s, max %.3f s" % (np.median(errs), np.max(errs)), "lipsync:", (sy.get("lipsync") or {}).get("before"))
    print("== audio source is screen:", p["audio_source"] == p["master"])
    print("== taskbar:", (p.get("screen") or {}).get("taskbar_auto"), "truth", TRUTH["taskbar"])
    print("== music:", render.music_path(p))
    print("== zooms:", [(z["s"], z["e"], z["x"], z["y"], z["z"]) for z in p.get("zooms", []) if z.get("enabled", True)])
    for zt in TRUTH["zoom_targets"]:
        hit = [z for z in p.get("zooms", []) if z.get("enabled", True) and z["s"] < zt["t1"] + 1 and z["e"] > zt["t0"] - 1]
        x0, y0, x1, y1 = zt["box"]
        good = [z for z in hit if x0 <= z["x"] <= x1 and y0 - 0.03 <= z["y"] <= y1 + 0.03]
        print(f"   target {zt['name']}: zooms near={len(hit)} on target={len(good)}")
    print("== face ranges:", p["layout"].get("face_ranges"))
    print("== motion:", [(m["s"], m["e"], [s["type"] for s in m["scenes"]]) for m in p.get("motion", [])])
    print("== overlays:", [(o["type"], o["s"], o.get("text") or o.get("label")) for o in p.get("overlays", [])])
    print("== director:", {k: v for k, v in (p.get("director") or {}).items() if k not in ("anchors", "sections")})
    if p.get("qc"):
        q = p["qc"]
        print("== qc:", q["score"], q.get("loudness"), [(c["n"], c["status"]) for c in q.get("checklist", [])])
        print("   issues:", [(i["kind"], i["t"], i["msg"][:50]) for i in q["issues"]][:12])


if __name__ == "__main__":
    main()
