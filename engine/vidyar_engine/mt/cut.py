"""Step 2 - cuts (transcribe.py, words.py, gaps.py, build_cut.py of the skill).

* faster-whisper with word timestamps on ~180 s chunks split at quiet points (resumable); speech that still got
  no words is transcribed again on its own (long-form decoding can drop a window)
* silencedetect noise=-38dB:d=0.25 -> every pause is trimmed to 0.32 s (not inside PROTECT)
* rule CUTS: abandoned/repeated sentences, stutters, isolated hesitations, waiting/typing stretches without words
* every cut edge is moved into an energy trough between words (gaps.py: -45 dB), never into a word
"""
from __future__ import annotations

import json
import logging
import re

import numpy as np

from .. import config, cutter, project
from ..audio import rms_db, speech_regions
from ..persian import normalize
from . import plan as P
from . import work

log = logging.getLogger("vidyar.mt.cut")
HOP = 0.01


def asr_prompt(p: dict) -> str:
    pl = P.ensure(p)["plan"]
    if pl.get("asr_prompt"):
        return pl["asr_prompt"]
    voc = config.get("transcription.vocabulary") or ""
    names = [t for t in re.findall(r"[A-Za-z][A-Za-z0-9.\-+]{2,}", p.get("notes") or "")]
    parts = ["آموزش هوش مصنوعی"] + [v.strip() for v in re.split(r"[,،]", voc) if v.strip()] + names
    return "، ".join(dict.fromkeys(parts))


def chunk_bounds(audio: np.ndarray, sr: int, size: float = 180.0) -> list[float]:
    dur = len(audio) / sr
    hop = 160
    env = np.abs(audio[:len(audio) // hop * hop].astype(np.float32)).reshape(-1, hop).mean(1)
    bounds, t = [0.0], size
    while t < dur - 30:
        lo, hi = int((t - 15) * 100), int((t + 15) * 100)
        b = (lo + int(np.argmin(np.convolve(env[lo:hi], np.ones(30) / 30, "same")))) / 100.0
        bounds.append(b)
        t = b + size
    bounds.append(dur)
    return bounds


def transcribe(p: dict, job) -> dict:
    """Words in screen-source seconds: [{w, s, e, p}]."""
    from .. import transcribe as T
    tset = config.load_settings()["transcription"]
    wav = work.a16(p, job)
    lang = tset.get("language", "fa")
    if tset.get("engine") == "api":
        cache = work.wd(p) / f"tr_api_{tset.get('api_provider')}.json"
        if cache.exists():
            return json.loads(cache.read_text("utf-8"))
        dur = work.screen_src(p)["probe"]["duration"]
        res = T.transcribe(wav, dur, work.wd(p), job, None)
        cache.write_text(json.dumps(res, ensure_ascii=False), "utf-8")
        return res
    model_id = T.default_model()
    cache = work.wd(p) / f"tr_local_{model_id}.json"
    if cache.exists():
        return json.loads(cache.read_text("utf-8"))
    dur = work.screen_src(p)["probe"]["duration"]
    # independent chunks cut at pauses (no window can be dropped), verbatim prompt + the video's names,
    # speech that got no words is transcribed again on its own
    voc = ", ".join(x for x in (tset.get("vocabulary", ""), asr_prompt(p)) if x)
    res = T.transcribe_local(wav, dur, job, lang, model_id, voc, tset.get("device", "auto"))
    words = [dict(w, w=normalize(w["w"], fix_zwnj=False)) for w in res["words"]]
    regs = None
    words.sort(key=lambda w: w["s"])
    out = {"words": words, "language": lang, "engine": f"local:{model_id}"}
    cache.write_text(json.dumps(out, ensure_ascii=False), "utf-8")
    return out


def silences(p: dict, job=None) -> list[list[float]]:
    from ..ffmpeg_utils import ffmpeg_path
    r = work.run([ffmpeg_path(), "-hide_banner", "-i", str(work.a16(p)), "-af", "silencedetect=noise=-38dB:d=0.25", "-f", "null", "-"], job)
    txt = r.stderr.decode(errors="replace")
    sil, cur = [], None
    for k, v in re.findall(r"silence_(start|end): (-?[\d.]+)", txt):
        if k == "start":
            cur = max(0.0, float(v))
        elif cur is not None:
            sil.append([round(cur, 3), round(float(v), 3)])
            cur = None
    if cur is not None:
        sil.append([round(cur, 3), round(work.screen_src(p)["probe"]["duration"], 3)])
    return sil


def snap(t: float, env: np.ndarray, words: list[dict], side: str, thr: float = -45.0, reach: float = 0.12) -> float:
    """Move a cut edge into the deepest energy trough near t that is not inside a kept word (gaps.py)."""
    i0, i1 = max(0, int((t - reach) / HOP)), min(len(env) - 1, int((t + reach) / HOP))
    if i1 <= i0:
        return t
    seg = env[i0:i1 + 1]
    order = np.argsort(seg)
    for k in order[:12]:
        x = (i0 + int(k)) * HOP + HOP / 2
        if any(w["s"] + 0.02 < x < w["e"] - 0.02 for w in words):
            continue
        if seg[k] <= thr or seg[k] <= np.min(seg) + 3:
            return round(x, 3)
    return t


def snap_cuts(cuts: list[dict], env: np.ndarray, words: list[dict]) -> None:
    for c in cuts:
        if c.get("by") == "user" or c.get("locked"):
            continue
        inner = [w for w in words if c["s"] - 0.02 <= (w["s"] + w["e"]) / 2 <= c["e"] + 0.02]
        outer = [w for w in words if w not in inner]
        c["s"] = snap(c["s"], env, outer, "start")
        c["e"] = snap(c["e"], env, outer, "end")


def waiting(words: list[dict], sil: list, env: np.ndarray, protect: list, min_len: float = 3.0) -> list[dict]:
    """Stretches without any word that are not silent (typing, clicking, mumbling, loading noise)."""
    out = []
    ws = [(w["s"], w["e"]) for w in words]
    for k in range(len(ws) - 1):
        a, b = ws[k][1] + 0.25, ws[k + 1][0] - 0.25
        if b - a < min_len or P.inside((a + b) / 2, protect):
            continue
        silent = sum(max(0.0, min(b, y) - max(a, x)) for x, y in sil)
        if silent / (b - a) > 0.7:     # mostly silence: the pause trimming already takes it out
            continue
        out.append({"s": round(a, 3), "e": round(b, 3), "reason": "wait", "text": ""})
    return out


def playback_protect(p: dict, words: list[dict], env: np.ndarray, job=None) -> list[dict]:
    """Demo playback with its own audio (screen keeps changing, sound but no speech): no trimming, music muted."""
    try:
        from .. import activity, pipeline, screen
        m = work.screen_src(p)
        pipeline.ensure_taskbar(p)
        tb = screen.taskbar_px(p, m["probe"].get("height", 1080))
        act = activity.analyze(m["path"], m["probe"]["duration"], m["probe"].get("width", 1920), m["probe"].get("height", 1080), tb,
                               project.cache_dir(p["id"]) / f"activity_{m['id']}.json", job)
    except Exception as e:  # noqa: BLE001
        log.info("activity analysis skipped: %s", e)
        return []
    out = []
    for pb in act.get("playback", []):
        a, b = pb["t0"], pb["t1"]
        if b - a < 2.0:
            continue
        talk = sum(max(0.0, min(b, w["e"]) - max(a, w["s"])) for w in words)
        loud = env[int(a / HOP):int(b / HOP)]
        if len(loud) and talk / (b - a) < 0.35 and float(np.median(loud)) > -45:
            out.append({"id": P.uid(), "s": round(a, 2), "e": round(b, 2)})
    return out


def run_step(p: dict, job, opts: dict | None = None) -> dict:
    mt = P.ensure(p)
    pl = mt["plan"]
    tr = transcribe(p, job.sub(0, 0.75))
    x, sr = work.read_wav(work.a16(p))
    env = rms_db(x.astype(np.float32) / 32768.0, sr, HOP)
    regs = tr.get("regions") or speech_regions(x.astype(np.float32) / 32768.0)[0]
    del x
    words = cutter.refine_words(tr["words"], env, HOP) if tr["words"] else []
    lang = tr.get("language", "fa")
    mt["words"], mt["lang"], mt["asr"] = words, lang, tr.get("engine")
    job.update(0.78, "پیدا کردن سکوت‌ها")
    mt["sil"] = silences(p, job)
    dur = work.screen_src(p)["probe"]["duration"]
    if words:
        pl["start"] = round(max(0.0, words[0]["s"] - 0.25), 3)
        pl["end"] = round(min(dur, words[-1]["e"] + 0.4), 3)
    else:
        pl["start"], pl["end"] = 0.0, round(dur, 3)
    try:   # rows of the screen that are shown: the taskbar is cropped (skill: 0..1032 for a 48 px taskbar)
        from .. import pipeline, screen
        pipeline.ensure_taskbar(p)
        m = work.screen_src(p)
        h = m["probe"].get("height", 1080) or 1080
        tb = screen.taskbar_px(p, h) * 1080 / h
        pl["screen_rows"] = int(min(1032, 1080 - tb)) if tb > 8 else 1032
    except Exception:  # noqa: BLE001
        pl["screen_rows"] = 1032
    job.update(0.8, "تحلیل صفحه (پخش نمونه‌ها)")
    if not [x for x in pl.get("protect", []) if x.get("by") == "user"]:
        pl["protect"] = playback_protect(p, words, env, job.sub(0.8, 0.93))
    prot = [(x["s"], x["e"]) for x in pl["protect"]]
    job.update(0.94, "پیدا کردن تکرارها و تپق‌ها")
    rules = cutter.detect_retakes(words, env, HOP) + cutter.detect_stutters(words, env, HOP)
    fill = cutter.detect_fillers(words, lang, env, HOP, regs)
    if any(r.get("island") for r in fill):
        cutter.verify_islands(fill, words, str(work.a16(p)), lang)
    rules += fill + waiting(words, mt["sil"], env, prot)
    # keep what the user switched on/off himself (toggled), recompute everything else
    old = {(round(c["s"], 1), c.get("reason")): c.get("enabled", True) for c in pl.get("cuts", [])
           if c.get("by") in ("rule", "ai") and c.get("toggled")}
    user = [c for c in pl.get("cuts", []) if c.get("by") == "user"]
    new = []
    for r in cutter.merge_ranges(rules):
        c = {"id": P.uid(), "s": round(r["s"], 3), "e": round(r["e"], 3), "reason": r.get("reason", "retake"),
             "text": r.get("text", ""), "enabled": r.get("enabled", True), "by": "rule"}
        if r.get("suggest"):
            c["suggest"] = True
        k = (round(c["s"], 1), c["reason"])
        if k in old:
            c["enabled"], c["toggled"] = old[k], True
        new.append(c)
    snap_cuts(new, env, words)
    pl["cuts"] = sorted(new + user, key=lambda c: c["s"])
    # like the manual edit: an AI that listens decides what goes (the rules above are only its hints)
    mt["ai_map"] = False
    ai = None
    from .. import llm as llm_mod
    conf = llm_mod.configured()
    if conf.get("ok") and conf.get("caps", {}).get("audio") and (opts or {}).get("use_ai", True):
        from . import aicut
        try:
            client = llm_mod.LLM()
            ai = aicut.verbatim_pass(p, client, job.sub(0.95, 0.99), decide=True)
            aicut.refine_new(p, env, job.sub(0.99, 1.0))
            mt["ai_map"] = True
            ai["engine"] = f"{conf['provider']}:{conf['model']}"
        except Exception as e:  # noqa: BLE001
            log.warning("AI cut map failed, rule cuts kept: %s", e)
            ai = {"error": str(e)[:200]}
    pl["cuts"].sort(key=lambda c: c["s"])
    segs = P.build_segments(pl, mt["sil"])
    tl = P.TL(segs)
    rep = {"words": len(words), "asr": tr.get("engine"), "original": round(dur, 1), "final": round(tl.total, 1),
           "pauses_trimmed": sum(1 for a, b in mt["sil"] if b - a > pl["silence_keep"] + 0.12),
           "cuts": {k: sum(1 for c in pl["cuts"] if c["reason"] == k and c.get("enabled", True)) for k in
                    ("retake", "stutter", "filler", "wait")},
           "suggestions": sum(1 for c in pl["cuts"] if not c.get("enabled", True)), "protect": len(pl["protect"]),
           "decided_by": (ai or {}).get("engine") or "rules", "ai": ai}
    mt["steps"]["cut"] = {"report": rep}
    return rep
