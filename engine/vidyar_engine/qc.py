"""Quality check of the final video, then automatic fixes and a second render.

Works without AI (always):
  * loudness / true peak / clipping           -> ebur128 + astats
  * music level under the voice               -> speech vs. pause levels in the final mix
  * clicks at every cut                        -> sample-jump analysis at each join
  * words clipped by a cut                     -> word timings vs. cut edges
  * leftover retakes / missing words           -> re-transcribe the final audio (Whisper) and compare
With an AI that can listen (e.g. Gemini, any OpenAI-compatible audio model), it also listens to a short clip
around every cut and to excerpts of the mix; with a vision model it looks at frames of the final video.
"""
from __future__ import annotations

import io
import json
import logging
import uuid
from difflib import SequenceMatcher
from pathlib import Path

import numpy as np
import soundfile as sf

from . import config, cutter, llm as llm_mod, project, render, transcribe
from .audio import astats, ebur128, load_wav
from .ffmpeg_utils import extract_audio
from .jobs import UserError
from .persian import compare_key

log = logging.getLogger("vidyar.qc")


def _issue(kind: str, t: float, msg: str, severity: str = "warn", fix: dict | None = None, source: str = "check") -> dict:
    return {"id": uuid.uuid4().hex[:8], "kind": kind, "t": round(float(t), 2), "msg": msg, "severity": severity,
            "fix": fix, "source": source}


def _joins(keep: list[tuple[float, float]]) -> list[tuple[float, int]]:
    out, acc = [], 0.0
    for i, (a, b) in enumerate(keep[:-1]):
        acc += b - a
        out.append((acc, i))
    return out


def _clip_bytes(x: np.ndarray, sr: int, a: float, b: float) -> bytes:
    seg = x[max(0, int(a * sr)): int(b * sr)]
    buf = io.BytesIO()
    sf.write(buf, seg, sr, format="WAV", subtype="PCM_16")
    return buf.getvalue()


def check(p: dict, rr: dict, job, use_ai: bool = True, retranscribe: bool = True) -> dict:
    info = project.master(p)["probe"]
    fps = render.target_fps(info, p.get("export", {}).get("fps", 0))
    keep = render.project_keep(p, info, fps)
    tm = cutter.TimeMap(keep)
    target = float(p.get("audio", {}).get("target_lufs", config.get("audio.target_lufs", -14)))
    issues: list[dict] = []
    work = project.cache_dir(p["id"]) / "qc"
    work.mkdir(parents=True, exist_ok=True)

    # 1) loudness & peaks of the final file
    job.update(0.02, "اندازه‌گیری بلندی صدا (ebur128)")
    lo = ebur128(rr["path"])
    st = astats(rr["path"])
    if lo.get("I") is not None and abs(lo["I"] - target) > 1.5:
        issues.append(_issue("loudness", 0, f"بلندی کل {lo['I']} LUFS است (هدف {target}).", "warn"))
    if lo.get("TP") is not None and lo["TP"] > -0.5:
        issues.append(_issue("peak", 0, f"پیک صدا {lo['TP']} dBFS است؛ احتمال دیستورشن.", "error"))

    # 2) final voice+music track in output time (without intro)
    vf = Path(rr.get("voice") or "")
    if not vf.exists():
        vf = extract_audio(rr["path"], work / "final48.wav", 48000, 1)
    w16 = work / "final16.wav"
    w16.unlink(missing_ok=True)
    extract_audio(str(vf), w16, 16000, 1)
    x, sr = load_wav(w16)
    words = (p.get("transcript") or {}).get("words", [])
    kept = []
    for w in words:
        o = tm.to_out((w["s"] + w["e"]) / 2)
        if o is not None:
            kept.append(dict(w, os=tm.to_out_clamped(w["s"]), oe=tm.to_out_clamped(w["e"])))

    # music level: pauses vs speech
    if render.music_path(p) and kept:
        hop = int(sr * 0.05)
        frames = len(x) // hop
        rms = 20 * np.log10(np.sqrt(np.mean(x[: frames * hop].reshape(frames, hop) ** 2, axis=1)) + 1e-9)
        speech = np.zeros(frames, bool)
        for w in kept:
            speech[int(w["os"] / 0.05): int(w["oe"] / 0.05) + 1] = True
        gaps = rms[~speech]
        if speech.any() and len(gaps) > 20:
            diff = float(np.median(rms[speech]) - np.median(gaps))
            if diff < 14:
                issues.append(_issue("music_loud", 0, f"موسیقی فقط {diff:.0f} دسی‌بل از صدا آرام‌تر است؛ باید خیلی آرام‌تر باشد.", "warn",
                                     {"type": "music_gap", "value": float(p.get('audio', {}).get('music_gap_lu', 24)) + 4}))

    # 3) clicks at every join
    job.update(0.1, "بررسی محل کات‌ها")
    joins = _joins(keep)
    for jt, _ in joins:
        i = int(jt * sr)
        if i < 800 or i > len(x) - 800:
            continue
        d = np.abs(np.diff(x[i - 80:i + 80]))
        ref = np.median(np.abs(np.diff(x[i - 800:i + 800]))) + 1e-5
        if d.max() > 0.08 and d.max() / ref > 12:
            issues.append(_issue("click", jt, "صدای تیک در محل کات.", "warn"))

    # 4) words clipped by a cut edge (timeline check)
    removals = [r for r in p["cuts"]["removals"] if r.get("enabled", True)]
    for r in removals:
        for w in words:
            mid = (w["s"] + w["e"]) / 2
            inside = r["s"] <= mid <= r["e"]
            if not inside and w["s"] + 0.03 < r["s"] < w["e"] - 0.03:
                issues.append(_issue("clipped_word", tm.to_out_clamped(r["s"]), f"آخر کلمه «{w['w']}» بریده می‌شود.", "error",
                                     {"type": "edge", "rid": r["id"], "side": "s", "value": round(w["e"] + 0.04, 3)}))
            if not inside and w["s"] + 0.03 < r["e"] < w["e"] - 0.03:
                issues.append(_issue("clipped_word", tm.to_out_clamped(r["e"]), f"اول کلمه «{w['w']}» بریده می‌شود.", "error",
                                     {"type": "edge", "rid": r["id"], "side": "e", "value": round(w["s"] - 0.04, 3)}))

    # 5) re-transcribe the final audio and compare with the expected text
    if retranscribe and kept:
        job.update(0.15, "گوش دادن دوباره به خروجی (Whisper)")
        try:
            tr = transcribe.transcribe(w16, len(x) / sr, work, job.sub(0.15, 0.7),
                                       {"vocabulary": config.get("transcription.vocabulary", "")})
            heard = tr["words"]
            exp_k = [compare_key(w["w"]) for w in kept]
            got_k = [compare_key(w["w"]) for w in heard]
            sm = SequenceMatcher(None, exp_k, got_k, autojunk=False)
            for op, i1, i2, j1, j2 in sm.get_opcodes():
                if op == "insert" and j2 - j1 >= 3:
                    seg = got_k[j1:j2]
                    before = got_k[max(0, j1 - (j2 - j1) - 2):j1]
                    if SequenceMatcher(None, " ".join(seg), " ".join(before)).ratio() > 0.75:
                        t0 = heard[j1]["s"]
                        issues.append(_issue("repeat", t0, "جمله تکراری باقی مانده: «" + " ".join(w["w"] for w in heard[j1:j2]) + "»",
                                             "error", {"type": "remove", "s": round(heard[j1]["s"] - 0.05, 3), "e": round(heard[j2 - 1]["e"] + 0.05, 3)}))
                if op == "delete" and i2 - i1 >= 1:
                    t0 = kept[i1]["os"]
                    near = min((abs(jt - t0) for jt, _ in joins), default=99)
                    if near < 0.6:
                        issues.append(_issue("missing_words", t0, "این کلمه‌ها در خروجی شنیده نمی‌شوند (احتمالاً بریده شده‌اند): «" +
                                             " ".join(w["w"] for w in kept[i1:i2]) + "»", "warn", {"type": "widen", "t": round(t0, 3)}))
        except UserError as e:
            log.info("re-transcription skipped: %s", e)

    # 6) AI: listen to every cut and to the mix; look at frames
    ai_used: list[str] = []
    if use_ai:
        conf = llm_mod.configured()
        if conf.get("ok"):
            caps = conf["caps"]
            try:
                client = llm_mod.LLM()
                if caps.get("audio") and joins:
                    ai_used.append("audio")
                    issues += _ai_listen(client, x, sr, joins, job.sub(0.7, 0.88))
                    issues += _ai_mix(client, x, sr, job)
                if caps.get("vision"):
                    ai_used.append("vision")
                    issues += _ai_look(client, rr, job.sub(0.88, 0.98))
            except UserError as e:
                issues.append(_issue("ai", 0, f"بررسی با هوش مصنوعی انجام نشد: {e}", "info", source="ai"))

    # 7) black frames
    job.update(0.98, "بررسی فریم سیاه")
    for t0, t1 in black_frames(rr["path"]):
        issues.append(_issue("black", t0, f"فریم سیاه ناخواسته ({t1 - t0:.1f} ثانیه)", "error"))

    # de-duplicate (same kind within 0.3 s)
    uniq: list[dict] = []
    for it in sorted(issues, key=lambda i: (i["t"], i["kind"])):
        if any(u["kind"] == it["kind"] and abs(u["t"] - it["t"]) < 0.3 for u in uniq):
            continue
        uniq.append(it)
    penalty = sum({"error": 8, "warn": 3, "info": 0}.get(i["severity"], 2) for i in uniq)
    report = {"score": max(0, 100 - penalty), "issues": uniq, "loudness": lo, "astats": st, "joins": len(joins),
              "ai": ai_used, "file": rr["path"]}
    report["checklist"] = checklist(p, rr, uniq)
    job.update(1.0, "بررسی کیفیت تمام شد")
    return report


def black_frames(path: str) -> list[tuple[float, float]]:
    import re
    import subprocess

    from .ffmpeg_utils import ffmpeg_path, popen_kwargs
    r = subprocess.run([ffmpeg_path(), "-hide_banner", "-nostdin", "-i", path, "-vf", "blackdetect=d=0.25:pix_th=0.06",
                        "-an", "-f", "null", "-"], capture_output=True, text=True, encoding="utf-8", errors="replace", **popen_kwargs())
    out = []
    for m in re.finditer(r"black_start:([\d.]+) black_end:([\d.]+)", r.stderr):
        out.append((float(m.group(1)), float(m.group(2))))
    return out


def checklist(p: dict, rr: dict, issues: list[dict]) -> list[dict]:
    """The user's 13-point final review, answered from measurements."""
    kinds = {i["kind"] for i in issues}
    face = project.role_source(p, "face")
    m = project.master(p)
    d = p.get("director") or {}
    sync = p.get("sync") or {}

    def item(n, label, ok, note=""):
        return {"n": n, "label": label, "status": "na" if ok is None else ("ok" if ok else "warn"), "note": note}

    cover = None
    if face:
        f = project.cache_dir(p["id"]) / f"facetrack_{face['id']}.json"
        try:
            tr = json.loads(f.read_text("utf-8"))
            cover = len(tr) / max(1.0, face["probe"]["duration"] * 2.0)
        except Exception:
            cover = 0.0
    intro_ok = None
    if d:
        intro_ok = bool(d.get("clips") or d.get("intro_style") in ("face", "motion") or any(
            x.get("s", 1e9) <= (d.get("intro_end_s") or 0) for x in p.get("motion", [])))
    dyn = len([z for z in p.get("zooms", []) if z.get("enabled", True)]) + len(p.get("motion", [])) + \
        len([o for o in p.get("overlays", []) if o.get("enabled", True)])
    return [
        item(1, "دو فایل درست سینک شده‌اند", (bool(sync.get("reliable")) if face else None),
             f"اختلاف {sync.get('offset', 0):.3f}s، اطمینان {sync.get('confidence', 0)}" if face else "یک فایل"),
        item(2, "فقط صدای ضبط صفحه استفاده شده", p.get("audio_source") == m["id"] if face else None),
        item(3, "صدای دوربین در خروجی نیست", (p.get("audio_source") != face["id"]) if face else None),
        item(4, "تپق‌ها و تکرارها حذف شده‌اند", not ({"repeat", "ai_repeat"} & kinds)),
        item(5, "هیچ کلمه‌ای ناقص کات نشده", not ({"clipped_word", "missing_words", "ai_cut_word"} & kinds)),
        item(6, "گوینده در مرکز قاب خودش است", (cover is not None and cover > 0.5) if face else None,
             f"صورت در {int((cover or 0) * 100)}٪ فریم‌ها پیدا شد" if face else ""),
        item(7, "اینترو المان بصری دارد", intro_ok),
        item(8, "بخش اصلی پویاست (زوم، نکته، گرافیک)", dyn > 0, f"{dyn} المان"),
        item(9, "اوترو با تصویر تمام‌صفحه گوینده", bool(rr.get("outro")) and bool(face) if face else bool(rr.get("outro"))),
        item(10, "لایک، سابسکرایب و زنگوله نمایش داده می‌شوند", bool(rr.get("outro"))),
        item(11, "بدون فریم سیاه یا ایراد صوتی", not ({"black", "click", "peak", "ai_click", "ai_distortion"} & kinds)),
        item(12, "صدا و حرکت لب هماهنگ است", _lip_ok(sync) if face else None, _lip_note(sync) if face else ""),
        item(13, "محتوا کامل و قابل فهم است", "missing_words" not in kinds),
    ]


def _lip_ok(sync: dict):
    ls = sync.get("lipsync") or {}
    last = ls.get("after") or ls.get("before") or {}
    if last.get("ok"):
        return abs(last.get("lag", 0)) < 0.06
    return bool(sync.get("reliable"))


def _lip_note(sync: dict) -> str:
    ls = sync.get("lipsync") or {}
    last = ls.get("after") or ls.get("before") or {}
    if last.get("ok"):
        return f"اختلاف لب و صدا {int(abs(last['lag']) * 1000)} میلی‌ثانیه" + (f"، اصلاح شد {int(abs(ls.get('fixed', 0)) * 1000)}ms" if ls.get("fixed") else "")
    return "بررسی از روی تصویر ممکن نبود؛ سینک صوتی معتبر است" if sync.get("reliable") else ""


def _ai_listen(client, x: np.ndarray, sr: int, joins: list[tuple[float, int]], job, max_joins: int = 80) -> list[dict]:
    issues = []
    sel = joins if len(joins) <= max_joins else [joins[int(i * len(joins) / max_joins)] for i in range(max_joins)]
    B = 12
    for bi in range(0, len(sel), B):
        batch = sel[bi:bi + B]
        job.update(bi / len(sel), f"هوش مصنوعی به کات‌ها گوش می‌دهد ({bi}/{len(sel)})")
        audios = [(_clip_bytes(x, sr, jt - 1.2, jt + 1.2), "wav") for jt, _ in batch]
        res = client.chat_json(
            "You are a meticulous dialogue editor checking edit points in a spoken tutorial (often Persian).",
            f"You get {len(batch)} audio clips, in order, numbered 0..{len(batch) - 1}. Each clip is 2.4 s long and has "
            "exactly one edit point in the middle (at 1.2 s). For each clip judge ONLY that edit: is a word cut off or "
            "truncated, is there a click/pop, an unnatural jump in breath/room tone, a repeated word/phrase, or is it clean? "
            "JSON: {\"clips\":[{\"i\":0,\"ok\":true,\"problem\":\"none|cut_word|click|unnatural|repeat\",\"note\":\"short\"}]}",
            audios=audios, max_tokens=1500)
        for c in (res.get("clips", []) if isinstance(res, dict) else []):
            try:
                i = int(c.get("i", -1))
            except Exception:
                continue
            if 0 <= i < len(batch) and not c.get("ok", True) and c.get("problem") not in (None, "none"):
                jt = batch[i][0]
                prob = c.get("problem")
                fix = {"type": "widen", "t": round(jt, 3)} if prob in ("cut_word", "unnatural", "click") else None
                label = {"cut_word": "کلمه بریده شده", "click": "صدای تیک", "unnatural": "کات غیرطبیعی", "repeat": "تکرار"}.get(prob, prob)
                issues.append(_issue("ai_" + str(prob), jt, f"{label}: {c.get('note', '')}", "warn", fix, "ai"))
    return issues


def _ai_mix(client, x: np.ndarray, sr: int, job) -> list[dict]:
    dur = len(x) / sr
    spots = [dur * 0.2, dur * 0.55, dur * 0.85] if dur > 60 else [dur / 2]
    audios = [(_clip_bytes(x, sr, max(0, t - 7), t + 7), "wav") for t in spots]
    res = client.chat_json(
        "You are an audio engineer for YouTube tutorials.",
        "Listen to these excerpts of the final mix. Check: is the voice clear and consistent, is background music (if any) "
        "very quiet under the voice and never distracting, any distortion, noise, pumping or volume jumps? "
        "JSON: {\"ok\":true,\"problems\":[{\"excerpt\":0,\"kind\":\"music_loud|noise|distortion|level_jump|other\",\"note\":\"\"}]}",
        audios=audios, max_tokens=800)
    out = []
    for pr in (res.get("problems", []) if isinstance(res, dict) else []):
        k = pr.get("kind", "other")
        try:
            t = spots[int(pr.get("excerpt", 0))]
        except Exception:
            t = 0
        fix = {"type": "music_gap", "value": float(config.get("audio.music_gap_lu", 24)) + 4} if k == "music_loud" else None
        out.append(_issue("ai_" + k, t, f"{pr.get('note', k)}", "warn", fix, "ai"))
    return out


def _ai_look(client, rr: dict, job) -> list[dict]:
    from . import graphics
    import cv2
    dur = float(rr.get("duration") or 0)
    times = [dur * (i + 0.5) / 6 for i in range(6)]
    frames = graphics.sample_frames(rr["path"], times, 640)
    imgs = [cv2.imencode(".jpg", f, [cv2.IMWRITE_JPEG_QUALITY, 70])[1].tobytes() for f in frames if f is not None]
    if not imgs:
        return []
    res = client.chat_json(
        "You review frames of an edited YouTube tutorial for visual mistakes.",
        f"{len(imgs)} frames in time order (0..{len(imgs) - 1}). Report only real problems: text or subtitles overlapping "
        "each other or important content, text cut off at the edges, the presenter's head cut off by the frame, black or "
        "empty frames, broken Persian text. JSON: {\"problems\":[{\"frame\":0,\"note\":\"\"}]}", images=imgs, max_tokens=800)
    out = []
    for pr in (res.get("problems", []) if isinstance(res, dict) else []):
        try:
            t = times[int(pr.get("frame", 0))]
        except Exception:
            t = 0
        out.append(_issue("ai_visual", t, str(pr.get("note", "")), "info", None, "ai"))
    return out


def apply_fixes(p: dict, report: dict) -> int:
    """Apply the automatic fixes from a report. Returns how many changes were made."""
    info = project.master(p)["probe"]
    fps = render.target_fps(info, p.get("export", {}).get("fps", 0))
    tm = cutter.TimeMap(render.project_keep(p, info, fps))
    rem = {r["id"]: r for r in p["cuts"]["removals"]}
    n = 0
    for it in report.get("issues", []):
        fx = it.get("fix") or {}
        typ = fx.get("type")
        if typ == "edge" and fx.get("rid") in rem:
            r = rem[fx["rid"]]
            if fx["side"] == "s" and fx["value"] < r["e"] - 0.05:
                r["s"] = fx["value"]
                n += 1
            elif fx["side"] == "e" and fx["value"] > r["s"] + 0.05:
                r["e"] = fx["value"]
                n += 1
        elif typ == "widen":
            mt = tm.to_master(float(fx["t"]))
            near = [r for r in p["cuts"]["removals"] if r.get("enabled", True) and (abs(r["s"] - mt) < 0.3 or abs(r["e"] - mt) < 0.3)]
            for r in near:
                if r["e"] - r["s"] > 0.35:
                    r["s"] += 0.08
                    r["e"] -= 0.08
                    n += 1
        elif typ == "remove":
            s, e = tm.to_master(float(fx["s"])), tm.to_master(float(fx["e"]))
            if e > s:
                p["cuts"]["removals"].append({"id": uuid.uuid4().hex[:8], "s": round(s, 3), "e": round(e, 3), "reason": "retake",
                                              "enabled": True, "text": "QC"})
                n += 1
        elif typ == "music_gap":
            p.setdefault("audio", {})["music_gap_lu"] = min(34.0, float(fx["value"]))
            n += 1
    p["cuts"]["removals"].sort(key=lambda r: r["s"])
    return n


def finalize(p: dict, job, use_ai: bool | None = None, auto_fix: bool | None = None) -> dict:
    """Render -> quality check -> (auto fix -> render again -> check again)."""
    qs = config.load_settings()["qc"]
    use_ai = qs.get("use_ai", True) if use_ai is None else use_ai
    auto_fix = qs.get("auto_fix", True) if auto_fix is None else auto_fix
    pid = p["id"]
    rr = render.render(p, job.sub(0.0, 0.4))
    report = check(project.load(pid), rr, job.sub(0.4, 0.62), use_ai)
    rounds = 0
    if auto_fix and any(i.get("fix") for i in report["issues"]):
        p = project.load(pid)
        old_path = Path(rr["path"])
        n = apply_fixes(p, report)
        if n:
            project.save(p, snapshot=True)
            job.update(0.62, f"اصلاح خودکار {n} مورد و رندر دوباره")
            rr = render.render(project.load(pid), job.sub(0.62, 0.9), out_path=old_path)
            fixed = report
            report = check(project.load(pid), rr, job.sub(0.9, 1.0), use_ai=False, retranscribe=False)
            report["fixed"] = [i for i in fixed["issues"] if i.get("fix")]
            report["first_score"] = fixed["score"]
            rounds = 1
    report["rounds"] = rounds

    def save(q):
        q["qc"] = report
        q.setdefault("renders", []).append(rr)
    project.update(pid, save)
    return {"render": rr, "qc": {k: report[k] for k in ("score", "rounds") if k in report} | {"issues": len(report["issues"])}}


def to_json(report: dict) -> str:
    return json.dumps(report, ensure_ascii=False)
