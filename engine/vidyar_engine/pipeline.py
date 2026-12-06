"""High level project operations, each resumable through cached intermediate results."""
from __future__ import annotations

import json
import logging
import uuid
from pathlib import Path

from . import config, cutter, project, render, subtitles, sync as syncmod, transcribe
from .audio import load_wav, quality, rms_db, speech_regions
from .ffmpeg_utils import extract_audio, needs_proxy, probe, thumbnail
from .jobs import UserError

log = logging.getLogger("vidyar.pipeline")

VIDEO_EXT = {".mp4", ".mov", ".mkv", ".webm", ".avi", ".m4v", ".flv", ".ts", ".mts", ".m2ts", ".wmv", ".3gp", ".mpg", ".mpeg"}
AUDIO_EXT = {".mp3", ".wav", ".m4a", ".aac", ".flac", ".ogg", ".opus", ".wma"}
IMAGE_EXT = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp"}


def kind_of(path: str) -> str:
    e = Path(path).suffix.lower()
    return "video" if e in VIDEO_EXT else "audio" if e in AUDIO_EXT else "image" if e in IMAGE_EXT else "other"


def _av_offset(path: str) -> float:
    """audio start - video start (seconds) inside one file."""
    import subprocess

    from .ffmpeg_utils import ffprobe_path, popen_kwargs
    try:
        r = subprocess.run([ffprobe_path(), "-v", "error", "-show_entries", "stream=codec_type,start_time", "-of", "json", path],
                           capture_output=True, text=True, timeout=60, **popen_kwargs())
        st = json.loads(r.stdout).get("streams", [])
        v = next((float(s["start_time"]) for s in st if s.get("codec_type") == "video" and s.get("start_time") not in (None, "N/A")), 0.0)
        a = next((float(s["start_time"]) for s in st if s.get("codec_type") == "audio" and s.get("start_time") not in (None, "N/A")), 0.0)
        return round(a - v, 4)
    except Exception:
        return 0.0


def create_project(name: str, files: list[dict], assets: list[str], notes: str = "", recipe_id: str | None = None) -> dict:
    """files: [{path, role?}] — roles: screen | face | main (auto-guessed when missing)."""
    sources = []
    assets = list(assets or [])
    has_video_file = any(kind_of(f["path"]) == "video" for f in files)
    for f in files:
        path = f["path"]
        if kind_of(path) in ("audio", "image") and not f.get("role") and (has_video_file or kind_of(path) == "image"):
            # music / sounds / images dropped together with the videos are project files, not camera sources
            if path not in assets:
                assets.append(path)
            continue
        info = probe(path)
        if not info.get("has_video") and not info.get("has_audio"):
            raise UserError(f"این فایل ویدیو یا صدا ندارد: {Path(path).name}")
        info["av_offset"] = _av_offset(path)
        sources.append({"id": uuid.uuid4().hex[:8], "path": path, "name": Path(path).name, "role": f.get("role") or "",
                        "probe": info, "proxy": None})
    if not sources:
        raise UserError("هیچ ویدیویی انتخاب نشده است")
    if len(sources) == 1:
        sources[0]["role"] = sources[0]["role"] or "main"
    else:
        guess_roles(sources)
    master = next((s for s in sources if s["role"] == "screen"), None) or next((s for s in sources if s["role"] == "main"), sources[0])
    asset_list = [{"id": uuid.uuid4().hex[:8], "path": a, "name": Path(a).name, "kind": kind_of(a)} for a in assets]
    p = project.new_project(name or Path(master["path"]).stem, sources, asset_list)
    p["master"] = master["id"]
    p["audio_source"] = master["id"] if master["probe"].get("has_audio") else next(
        (s["id"] for s in sources if s["probe"].get("has_audio")), master["id"])
    from . import recipe as recipe_mod
    recipe_mod.apply_to_project(p, recipe_mod.get(recipe_id))
    p["notes"] = notes or ""
    from .render import BELL_NAME
    mus = next((a for a in asset_list if a["kind"] == "audio" and not any(k in a["name"].lower() for k in BELL_NAME)), None)
    if mus:  # a music file given with the project is the background music
        p["music"] = {"enabled": True, "asset": mus["id"]}
    project.save(p)
    try:
        thumbnail(master["path"], min(5.0, master["probe"]["duration"] / 3), project.cache_dir(p["id"]) / "thumb.jpg")
    except Exception:
        pass
    return p


def guess_roles(sources: list[dict]) -> None:
    """Guess which file is the screen recording and which is the camera (face detection)."""
    from . import graphics
    if all(s["role"] for s in sources):
        return
    scores = []
    for s in sources:
        if not s["probe"].get("has_video"):
            scores.append(-1)
            continue
        fc = graphics.face_center(s["path"], s["probe"]["duration"], samples=6)
        scores.append((fc.get("count", 0) if fc.get("found") else 0) + (fc.get("size", 0) * 10 if fc.get("found") else 0))
        s["face"] = fc
    order = sorted(range(len(sources)), key=lambda i: scores[i], reverse=True)
    for rank, i in enumerate(order):
        if not sources[i]["role"]:
            sources[i]["role"] = "face" if rank == 0 and scores[i] > 2 else "screen"
    if not any(s["role"] == "screen" for s in sources):
        sources[order[-1]]["role"] = "screen"
    roles = [s["role"] for s in sources]
    if roles.count("face") > 1:
        for s in sources[1:]:
            if s["role"] == "face":
                s["role"] = "extra"


def wav16(p: dict, s: dict, job=None) -> Path:
    return extract_audio(s["path"], project.cache_dir(p["id"]) / f"a16_{s['id']}.wav", 16000, 1,
                         progress=job, duration=s["probe"]["duration"])


def ensure_proxies(p: dict, job) -> dict:
    changed = False
    vids = [s for s in p["sources"] if s["probe"].get("has_video")]
    for i, s in enumerate(vids):
        if s.get("proxy") and Path(s["proxy"]).exists():
            continue
        if needs_proxy(s["probe"], s["path"]):
            dst = project.cache_dir(p["id"]) / f"proxy_{s['id']}.mp4"
            render.proxy(s["path"], dst, s["probe"], job.sub(i / len(vids), (i + 1) / len(vids)))
            s["proxy"] = str(dst)
            changed = True
    if changed:
        project.save(p)
    return p


def wav_to_master_fn(p: dict, sid: str):
    s = project.source(p, sid)
    a_off = float(s["probe"].get("av_offset", 0))
    if sid == p["master"]:
        return lambda w: w + a_off
    sy = p.get("sync") or {}
    off, d = float(sy.get("offset") or 0), float(sy.get("drift") or 0)
    return lambda w: ((w + a_off) - off) / (1 + d)


def do_sync(p: dict, job) -> dict:
    m = project.master(p)
    face = project.role_source(p, "face") or next((s for s in p["sources"] if s["id"] != m["id"]), None)
    if not face:
        return p
    if not (m["probe"].get("has_audio") and face["probe"].get("has_audio")):
        raise UserError("برای هماهنگ‌سازی، هر دو ویدیو باید صدا داشته باشند.")
    a = wav16(p, m, job.sub(0, 0.25))
    b = wav16(p, face, job.sub(0.25, 0.5))
    xa, sr = load_wav(a)
    xb, _ = load_wav(b)
    res = syncmod.synchronize(xa, xb, sr, job.sub(0.5, 1.0))
    am = float(m["probe"].get("av_offset", 0))
    af = float(face["probe"].get("av_offset", 0))
    d = res["drift"]
    res["wav_offset"] = res["offset"]
    res["offset"] = round(af + res["offset"] - am * (1 + d), 4)
    # piecewise map in VIDEO time: face_video(tv) = tv + o(tv); wav map point (w, L) -> (w + am, L + af - am)
    res["vmap"] = [[round(w + am, 3), round(L + af - am, 4)] for w, L in res.pop("map", [])]
    res["av_fix"] = float((p.get("sync") or {}).get("av_fix", 0.0)) if (p.get("sync") or {}).get("locked") else 0.0
    p["sync"] = res
    # audio quality of both, recommend the better one
    for s, x in ((m, xa), (face, xb)):
        regs, _ = speech_regions(x[: sr * 600]) if len(x) > sr * 5 else ([], "")
        p["audio_quality"][s["id"]] = quality(x[: sr * 600], sr, regs)
    if not p.get("audio_locked"):
        pref = p.get("audio_pref") or config.get("audio.source", "auto")
        if pref == "screen":
            p["audio_source"] = m["id"]
        elif pref == "face":
            p["audio_source"] = face["id"]
        else:
            p["audio_source"] = max(p["audio_quality"].items(), key=lambda kv: kv[1].get("score", 0))[0]
    p["steps"]["sync"] = True
    project.save(p)
    return p


def do_transcribe(p: dict, job, opts: dict | None = None, force: bool = False) -> dict:
    s = project.source(p, p["audio_source"]) or project.master(p)
    tset = config.load_settings()["transcription"]
    tset.update(opts or {})
    key = f"{project.file_key(s['path'])}_{tset.get('engine')}_{tset.get('local_model') if tset.get('engine') == 'local' else tset.get('api_provider')}_{tset.get('language')}"
    cache = project.cache_dir(p["id"]) / f"transcript_{key}.json"
    if cache.exists() and not force:
        tr = json.loads(cache.read_text("utf-8"))
    else:
        wav = wav16(p, s, job.sub(0, 0.08))
        tr = transcribe.transcribe(wav, s["probe"]["duration"], project.cache_dir(p["id"]), job.sub(0.08, 1.0), opts)
        cache.write_text(json.dumps(tr, ensure_ascii=False), "utf-8")
    to_m = wav_to_master_fn(p, s["id"])
    tr = dict(tr)
    tr["words"] = [dict(w, s=round(to_m(w["s"]), 3), e=round(to_m(w["e"]), 3)) for w in tr["words"]]
    tr["source"] = s["id"]
    p["transcript"] = tr
    p["steps"]["transcribe"] = True
    project.save(p)
    return p


def do_vad(p: dict, job) -> tuple[list, object, float]:
    s = project.source(p, p["audio_source"]) or project.master(p)
    wav = wav16(p, s, job.sub(0, 0.2))
    x, sr = load_wav(wav)
    regs, method = speech_regions(x, job.sub(0.2, 1.0))
    to_m = wav_to_master_fn(p, s["id"])
    regs = [(round(to_m(a), 3), round(to_m(b), 3)) for a, b in regs]
    hop = 0.01
    env = rms_db(x, sr, hop)
    # shift envelope to master time (only an offset matters at 10 ms resolution)
    shift = to_m(0.0)
    p["speech"] = regs
    p["steps"]["vad"] = method
    return regs, (env, shift), hop


def do_cuts(p: dict, job, settings: dict | None = None, use_ai: bool = True) -> dict:
    if settings:
        p["cuts"]["settings"].update(settings)
    regs, (env, shift), hop = do_vad(p, job.sub(0, 0.6))
    import numpy as np
    n_shift = int(round(shift / hop))
    if n_shift > 0:
        env = np.concatenate([np.full(n_shift, -100.0), env])
    elif n_shift < 0:
        env = env[-n_shift:]
    words = (p.get("transcript") or {}).get("words", [])
    lang = (p.get("transcript") or {}).get("language", "fa")
    dur = project.master(p)["probe"]["duration"]
    manual = [r for r in p["cuts"].get("removals", []) if r.get("reason") in ("manual", "script")]
    if words and "ws" not in words[0]:  # correct Whisper word boundaries from the audio once, keep them
        words = cutter.refine_words(words, env, hop)
        p["transcript"]["words"] = words
        p["transcript"]["refined"] = True
    rem = cutter.plan_cuts(words, regs, dur, env, hop, p["cuts"]["settings"], lang)
    if any(r.get("island") for r in rem):
        src = project.source(p, p["audio_source"]) or project.master(p)
        to_m = wav_to_master_fn(p, src["id"])
        shift = to_m(0.0)
        isl = [dict(r, s=r["s"] - shift, e=r["e"] - shift) for r in rem if r.get("island")]
        cutter.verify_islands(isl, [dict(w, s=w["s"] - shift, e=w["e"] - shift) for w in words], str(wav16(p, src)), lang)
        ver = {r["id"]: r for r in isl}
        for r in rem:
            if r["id"] in ver:
                r["enabled"] = ver[r["id"]].get("enabled", True)
                r["verify"] = ver[r["id"]].get("verify")
    # carry over manual removals and user toggles of overlapping auto cuts
    old = {(round(r["s"], 1), r["reason"]): r.get("enabled", True) for r in p["cuts"].get("removals", [])}
    for r in rem:
        k = (round(r["s"], 1), r["reason"])
        if k in old:
            r["enabled"] = old[k]
    p["cuts"]["removals"] = sorted(rem + manual, key=lambda r: r["s"])
    p["cuts"]["done"] = True
    p["cuts"].pop("ai_review", None)
    if use_ai:
        from . import llm as llm_mod
        if llm_mod.configured().get("ok"):
            from . import cutreview
            try:
                cutreview.review(p, job.sub(0.6, 1.0))
            except Exception as e:  # noqa: BLE001
                log.warning("AI cut review failed: %s", e)
                p["cuts"]["ai_review"] = {"error": str(e)}
    info = project.master(p)["probe"]
    keep = cutter.keep_ranges(p["cuts"]["removals"], dur, render.target_fps(info))
    tm = cutter.TimeMap(keep)
    p["cuts"]["stats"] = {"original": round(dur, 2), "final": round(tm.duration, 2), "count": len(p["cuts"]["removals"]),
                          "by_reason": {k: sum(1 for r in p["cuts"]["removals"] if r["reason"] == k) for k in ("silence", "filler", "retake", "stutter", "deadair")}}
    p["steps"]["cuts"] = True
    project.save(p, snapshot=True)
    return p


def do_subtitles(p: dict, job, style: dict | None = None) -> dict:
    if not p.get("transcript"):
        p = do_transcribe(p, job.sub(0, 0.9))
    st = p["subtitles"].get("style") or config.load_settings()["subtitle_style"]
    if style:
        st.update(style)
    cues = subtitles.build_cues(p["transcript"]["words"], int(st.get("max_chars", 42)), int(st.get("max_lines", 2)))
    p["subtitles"].update({"enabled": True, "cues": cues, "style": st, "language": p["transcript"].get("language", "fa")})
    project.save(p, snapshot=True)
    return p


def ensure_taskbar(p: dict) -> dict:
    """Detect the Windows taskbar of the screen recording once (used for the clean crop)."""
    from . import screen
    sc = p.setdefault("screen", {})
    m = project.master(p)
    if sc.get("taskbar_auto") is None and m["probe"].get("has_video") and m.get("role") != "face":
        try:
            sc["taskbar_auto"] = screen.detect_taskbar(m["path"], m["probe"]["duration"], m["probe"].get("width", 0),
                                                       m["probe"].get("height", 0))
        except Exception as e:  # noqa: BLE001
            log.warning("taskbar detection failed: %s", e)
            sc["taskbar_auto"] = {"px": 0, "confidence": 0}
        project.save(p)
    return p


def do_track(p: dict, job) -> dict:
    """Pre-compute face tracking for the camera source (used for crops that keep the head inside the frame)."""
    from . import graphics
    face = project.role_source(p, "face") or (project.master(p) if project.master(p).get("role") in ("main", "face") else None)
    if face and face["probe"].get("has_video"):
        try:
            graphics.track_source(face["path"], face["probe"]["duration"],
                                  project.cache_dir(p["id"]) / f"facetrack_{face['id']}.json", job)
            p["steps"]["track"] = True
            project.save(p)
        except Exception as e:  # noqa: BLE001
            log.warning("face tracking failed: %s", e)
    return p


def auto_edit(p: dict, job, opts: dict) -> dict:
    """One click: proxies -> sync -> transcribe -> cuts -> (script detection) -> (subtitles) -> (auto zoom) ->
    face tracking -> (render + quality check + auto fix)."""
    finalize = bool(opts.get("render"))
    w = {"proxy": 0.05, "sync": 0.07, "transcribe": 0.3, "cuts": 0.1, "script": 0.05, "subtitles": 0.02,
         "zoom": 0.04, "track": 0.08, "director": 0.15}
    if opts.get("notes") is not None:
        p["notes"] = opts["notes"]
        project.save(p)
    p = ensure_taskbar(p)
    scale_ = 0.6 if finalize else 1.0 / sum(w.values())
    pos = 0.0

    def span(k):
        nonlocal pos
        width = w[k] * scale_
        sp = job.sub(pos, pos + width)
        pos += width
        return sp

    ensure_proxies(p, span("proxy"))
    if len([s for s in p["sources"] if s["probe"].get("has_audio")]) > 1:
        p = do_sync(p, span("sync"))
    else:
        span("sync")
    p = do_transcribe(p, span("transcribe"))
    p = do_cuts(p, span("cuts"), use_ai=opts.get("use_ai", True))
    sp = span("script")
    if opts.get("script_detect") and project.role_source(p, "face"):
        from . import smart
        try:
            p = smart.detect_script_reading(p, sp, use_ai=True)
        except UserError as e:
            log.info("script detection skipped: %s", e)
    sp = span("subtitles")
    if opts.get("subtitles"):
        p = do_subtitles(p, sp)
    sp = span("zoom")
    use_director = opts.get("director", True)
    if opts.get("auto_zoom") and not use_director:
        from . import smart
        p = smart.auto_zoom(p, sp)
    p = do_track(project.load(p["id"]), span("track"))
    if project.role_source(p, "face"):
        from . import avsync
        try:
            p = project.load(p["id"])
            avsync.verify_and_fix(p)
            project.save(p)
        except Exception as e:  # noqa: BLE001
            log.warning("lip sync check failed: %s", e)
    sp = span("director")
    if use_director:
        from . import director
        director.direct(project.load(p["id"]), sp, use_ai=opts.get("use_ai", True))
    result: dict = {"project": p["id"], "stats": project.load(p["id"])["cuts"].get("stats")}
    if finalize:
        from . import review
        result["final"] = review.finalize(project.load(p["id"]), job.sub(pos, 1.0), opts.get("use_ai"))
    return result
