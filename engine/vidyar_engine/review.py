"""Review loop: render a light preview, check every cut / zoom / the lip sync, correct, render again (up to 3
rounds), then render the final video and measure it. This is what a careful human editor does by hand.

Checks per round
  * edges:   no cut may split a word (deterministic, from refined word boundaries)
  * whisper: the preview's voice is re-transcribed; words that should be heard but are not (clipped) and
             leftovers of removed takes / repeated phrases are located and fixed
  * AI ears: an audio-capable model listens to every join (word cut off, click, unnatural jump, repeat, leftover)
             and says which side is wrong
  * AI eyes: a vision model looks at each zoom target drawn on the source frame (ok / move / remove)
Once per video
  * lip sync: mouth movement vs. voice (avsync), corrected when off
"""
from __future__ import annotations

import io
import logging
import uuid
from difflib import SequenceMatcher
from pathlib import Path

import numpy as np
import soundfile as sf

from . import avsync, config, cutter, graphics, llm as llm_mod, project, qc, render, transcribe
from .audio import load_wav, rms_db
from .ffmpeg_utils import extract_audio
from .jobs import UserError
from .persian import compare_key

log = logging.getLogger("vidyar.review")


def _uid() -> str:
    return uuid.uuid4().hex[:8]


def master_env(p: dict) -> tuple[np.ndarray, float]:
    from .pipeline import wav16, wav_to_master_fn
    s = project.source(p, p["audio_source"]) or project.master(p)
    x, sr = load_wav(wav16(p, s))
    hop = 0.01
    env = rms_db(x, sr, hop)
    shift = int(round(wav_to_master_fn(p, s["id"])(0.0) / hop))
    if shift > 0:
        env = np.concatenate([np.full(shift, -100.0), env])
    elif shift < 0:
        env = env[-shift:]
    return env, hop


# ------------------------------------------------------------------ deterministic edge sanitation

def sanitize_edges(p: dict) -> int:
    """A cut edge may never fall inside a word: words mostly inside a removal are removed completely,
    words mostly outside are kept completely."""
    words = (p.get("transcript") or {}).get("words", [])
    if not words:
        return 0
    n = 0
    starts = [w["s"] for w in words]
    import bisect
    for r in p["cuts"]["removals"]:
        if not r.get("enabled", True):
            continue
        for edge in ("s", "e"):
            t = r[edge]
            i = bisect.bisect_right(starts, t) - 1
            if i < 0 or i >= len(words):
                continue
            w = words[i]
            if not (w["s"] + 0.01 < t < w["e"] - 0.01):
                continue
            mid = (w["s"] + w["e"]) / 2
            inside = r["s"] <= mid <= r["e"]
            if edge == "s":
                r["s"] = round(max(words[i - 1]["e"] + 0.02 if i else 0.0, w["s"] - 0.04) if inside else w["e"] + 0.04, 3)
            else:
                r["e"] = round(min(words[i + 1]["s"] - 0.02 if i + 1 < len(words) else w["e"] + 0.2, w["e"] + 0.04) if inside else w["s"] - 0.04, 3)
            n += 1
    p["cuts"]["removals"] = [r for r in p["cuts"]["removals"] if r["e"] - r["s"] > 0.03]
    return n


def _removal_at(p: dict, mt: float, side: str) -> dict | None:
    """The removal that starts (side='s') or ends (side='e') nearest to master time mt."""
    best, d = None, 0.6
    for r in p["cuts"]["removals"]:
        if not r.get("enabled", True):
            continue
        dd = abs(r[side] - mt)
        if dd < d:
            best, d = r, dd
    return best


def _quiet(env: np.ndarray, hop: float, t: float, lo: float, hi: float) -> float:
    a, b = int(max(0, lo) / hop), int(max(0, hi) / hop)
    if b - a < 3 or b > len(env):
        return t
    return (a + int(np.argmin(env[a:b]))) * hop


# ------------------------------------------------------------------ whisper check

def whisper_check(p: dict, voice16: Path, tm: cutter.TimeMap, joins: list[float], work: Path, job) -> list[dict]:
    words = (p.get("transcript") or {}).get("words", [])
    kept = []
    for w in words:
        o = tm.to_out((w["s"] + w["e"]) / 2)
        if o is not None:
            kept.append(dict(w, os=tm.to_out_clamped(w["s"])))
    x, sr = load_wav(voice16)
    tr = transcribe.transcribe(voice16, len(x) / sr, work, job, {"vocabulary": config.get("transcription.vocabulary", "")})
    heard = tr["words"]
    exp_k = [compare_key(w["w"]) for w in kept]
    got_k = [compare_key(w["w"]) for w in heard]
    fixes = []
    sm = SequenceMatcher(None, exp_k, got_k, autojunk=False)
    for op, i1, i2, j1, j2 in sm.get_opcodes():
        if op == "delete" and i2 - i1 <= 3:
            t0 = kept[i1]["os"]
            near = min((abs(jt - t0) for jt in joins), default=99)
            if near < 0.7:
                for w in kept[i1:i2]:
                    fixes.append({"kind": "include_word", "t": t0, "word": w, "src": "whisper",
                                  "msg": f"کلمه «{w['w']}» در خروجی شنیده نمی‌شود"})
        if op == "insert" and j2 - j1 >= 2:
            seg = " ".join(got_k[j1:j2])
            before = " ".join(got_k[max(0, j1 - (j2 - j1) - 3):j1])
            if SequenceMatcher(None, seg, before).ratio() > 0.72:
                fixes.append({"kind": "remove_out", "t": heard[j1]["s"], "s": heard[j1]["s"] - 0.05, "e": heard[j2 - 1]["e"] + 0.05,
                              "src": "whisper", "msg": "جمله تکراری: «" + " ".join(w["w"] for w in heard[j1:j2]) + "»"})
    return fixes


# ------------------------------------------------------------------ AI ears

def _clip(x: np.ndarray, sr: int, a: float, b: float) -> bytes:
    buf = io.BytesIO()
    sf.write(buf, x[max(0, int(a * sr)):int(b * sr)], sr, format="WAV", subtype="PCM_16")
    return buf.getvalue()


def ai_listen(client, voice16: Path, joins: list[float], job, only: set[int] | None = None) -> list[dict]:
    x, sr = load_wav(voice16)
    idx = [k for k in range(len(joins)) if only is None or k in only]
    fixes = []
    B = 10
    for bi in range(0, len(idx), B):
        batch = idx[bi:bi + B]
        job.update(bi / max(1, len(idx)), f"هوش مصنوعی به کات‌ها گوش می‌دهد ({bi}/{len(idx)})")
        audios = [(_clip(x, sr, joins[k] - 1.4, joins[k] + 1.4), "wav") for k in batch]
        try:
            res = client.chat_json(
                "You are a meticulous dialogue editor checking edit points in a Persian tutorial.",
                f"{len(batch)} clips in order (0..{len(batch) - 1}); each is 2.8 s with ONE edit point exactly in the middle "
                "(1.4 s). For each judge only that edit. problem: none | cut_word (a word is truncated) | leftover (a fragment "
                "of a removed/failed take or a stray syllable is still audible) | repeat (the same words are heard twice) | "
                "click | unnatural (jump in breath/room tone/intonation). side: before (the part before the edit is wrong) | "
                "after | both. JSON: {\"clips\":[{\"i\":0,\"problem\":\"none\",\"side\":\"before\",\"note\":\"\"}]}",
                audios=audios, max_tokens=1500)
        except UserError as e:
            log.warning("AI listen batch failed: %s", e)
            continue
        for c in (res.get("clips") or []) if isinstance(res, dict) else []:
            try:
                i = int(c.get("i", -1))
            except Exception:
                continue
            prob = str(c.get("problem", "none"))
            if 0 <= i < len(batch) and prob not in ("none", "", "ok"):
                k = batch[i]
                fixes.append({"kind": "ai_" + prob, "t": joins[k], "join": k, "side": str(c.get("side", "both")),
                              "src": "ai", "msg": str(c.get("note", ""))[:120]})
    return fixes


# ------------------------------------------------------------------ AI eyes (zooms)

def ai_zoom_check(client, p: dict, tm: cutter.TimeMap, job) -> list[dict]:
    import cv2
    m = project.master(p)
    sents_words = (p.get("transcript") or {}).get("words", [])
    zs = [z for z in p.get("zooms", []) if z.get("enabled", True)]
    out = []
    for k in range(0, len(zs), 5):
        batch = zs[k:k + 5]
        imgs, texts, used = [], [], []
        for z in batch:
            t = (z["s"] + z["e"]) / 2
            fr = graphics.sample_frames(m["path"], [t], 960)[0]
            if fr is None:
                continue
            h, w = fr.shape[:2]
            zw, zh = w / z["z"], h / z["z"]
            x0 = int(min(max(0, z["x"] * w - zw / 2), w - zw))
            y0 = int(min(max(0, z["y"] * h - zh / 2), h - zh))
            cv2.rectangle(fr, (x0, y0), (int(x0 + zw), int(y0 + zh)), (0, 220, 255), 3)
            imgs.append(cv2.imencode(".jpg", fr, [cv2.IMWRITE_JPEG_QUALITY, 72])[1].tobytes())
            said = " ".join(w["w"] for w in sents_words if z["s"] - 1 <= w["s"] <= z["e"])
            texts.append(said[:200])
            used.append(z)
        if not imgs:
            continue
        job.update(k / max(1, len(zs)), "هوش مصنوعی زوم‌ها را بررسی می‌کند")
        desc = "\n".join(f"{n}: speaker says: {t}" for n, t in enumerate(texts))
        try:
            res = client.chat_json(
                "You review zoom-ins of a screen-recording tutorial.",
                "Each screenshot has a yellow rectangle = the area the video will zoom into while the speaker says the text. "
                "Decide: ok (it frames exactly what is being discussed and text is readable), move (give the better box "
                "normalised [x0,y0,x1,y1] on the screenshot), or remove (zoom not useful).\n" + desc +
                "\nJSON: {\"zooms\":[{\"i\":0,\"verdict\":\"ok|move|remove\",\"box\":[x0,y0,x1,y1]}]}", images=imgs, max_tokens=800)
        except UserError:
            continue
        for c in (res.get("zooms") or []) if isinstance(res, dict) else []:
            try:
                i = int(c.get("i", -1))
            except Exception:
                continue
            if not 0 <= i < len(used):
                continue
            v = c.get("verdict", "ok")
            if v == "remove":
                out.append({"kind": "zoom_remove", "zid": used[i]["id"], "src": "ai", "t": tm.to_out_clamped(used[i]["s"]),
                            "msg": "زوم بی‌فایده حذف شد"})
            elif v == "move":
                try:
                    x0, y0, x1, y1 = [float(q) for q in c.get("box")]
                    if 0 <= x0 < x1 <= 1 and 0 <= y0 < y1 <= 1:
                        out.append({"kind": "zoom_move", "zid": used[i]["id"], "src": "ai", "t": tm.to_out_clamped(used[i]["s"]),
                                    "box": (x0, y0, x1, y1), "msg": "جای زوم اصلاح شد"})
                except Exception:
                    pass
    return out


# ------------------------------------------------------------------ apply

def apply(p: dict, fixes: list[dict], tm: cutter.TimeMap, env: np.ndarray, hop: float) -> list[dict]:
    words = (p.get("transcript") or {}).get("words", [])
    done = []
    for f in fixes:
        k = f["kind"]
        if k == "include_word":
            w = f["word"]
            changed = False
            for r in p["cuts"]["removals"]:
                if not r.get("enabled", True):
                    continue
                if r["s"] < w["e"] and r["e"] > w["s"]:  # overlaps the word that must be heard
                    if r["s"] >= w["s"] - 0.02:
                        r["s"] = round(w["e"] + 0.05, 3)
                    elif r["e"] <= w["e"] + 0.02:
                        r["e"] = round(w["s"] - 0.05, 3)
                    else:
                        continue
                    changed = True
            if changed:
                done.append(f)
        elif k == "remove_out":
            s, e = tm.to_master(float(f["s"])), tm.to_master(float(f["e"]))
            if e > s:
                p["cuts"]["removals"].append({"id": _uid(), "s": round(s, 3), "e": round(e, 3), "reason": "retake", "enabled": True,
                                              "text": "review"})
                done.append(f)
        elif k.startswith("ai_"):
            mt_end = tm.to_master(max(0.0, f["t"] - 0.001))   # end of the piece before the join
            mt_start = tm.to_master(f["t"] + 0.001)           # start of the piece after the join
            r_before = _removal_at(p, mt_end, "s")
            r_after = _removal_at(p, mt_start, "e")
            r = r_before or r_after
            if not r:
                continue
            side = f.get("side", "both")
            prob = k[3:]
            if prob == "cut_word":
                if side in ("before", "both") and r_before:
                    nxt = [w for w in words if w["s"] < r_before["s"] + 0.35 and w["e"] > r_before["s"] - 0.05]
                    r_before["s"] = round(max(w["e"] for w in nxt) + 0.05 if nxt else r_before["s"] + 0.12, 3)
                if side in ("after", "both") and r_after:
                    prv = [w for w in words if w["e"] > r_after["e"] - 0.35 and w["s"] < r_after["e"] + 0.05]
                    r_after["e"] = round(min(w["s"] for w in prv) - 0.05 if prv else r_after["e"] - 0.12, 3)
            elif prob in ("leftover", "repeat"):
                if side in ("before", "both") and r_before:
                    prv = [w for w in words if r_before["s"] - 0.8 < w["s"] < r_before["s"]]
                    if prv:
                        r_before["s"] = round(prv[-1]["s"] - 0.03, 3)
                if side in ("after", "both") and r_after:
                    nxt = [w for w in words if r_after["e"] < w["e"] < r_after["e"] + 0.8]
                    if nxt:
                        r_after["e"] = round(nxt[0]["e"] + 0.03, 3)
            elif prob in ("click", "unnatural"):
                for rr, edge in ((r_before, "s"), (r_after, "e")):
                    if rr:
                        rr[edge] = round(_quiet(env, hop, rr[edge], rr[edge] - 0.1, rr[edge] + 0.1), 3)
            if r_before and r_before["e"] - r_before["s"] < 0.05:
                r_before["enabled"] = False
            if r_after and r_after["e"] - r_after["s"] < 0.05:
                r_after["enabled"] = False
            done.append(f)
        elif k == "zoom_remove":
            for z in p["zooms"]:
                if z["id"] == f["zid"]:
                    z["enabled"] = False
                    done.append(f)
        elif k == "zoom_move":
            x0, y0, x1, y1 = f["box"]
            for z in p["zooms"]:
                if z["id"] == f["zid"]:
                    z["x"], z["y"] = round((x0 + x1) / 2, 3), round((y0 + y1) / 2, 3)
                    z["z"] = round(float(np.clip(0.8 / max(0.1, max(x1 - x0, y1 - y0)), 1.25, 2.4)), 2)
                    z["checked"] = True
                    done.append(f)
    p["cuts"]["removals"].sort(key=lambda r: r["s"])
    return done


# ------------------------------------------------------------------ loop

def finalize(p: dict, job, use_ai: bool | None = None, max_rounds: int | None = None) -> dict:
    qs = config.load_settings()["qc"]
    use_ai = qs.get("use_ai", True) if use_ai is None else use_ai
    max_rounds = int(qs.get("rounds", 3) if max_rounds is None else max_rounds)
    pid = p["id"]
    conf = llm_mod.configured() if use_ai else {"ok": False}
    client = llm_mod.LLM() if conf.get("ok") else None
    caps = conf.get("caps", {}) if conf.get("ok") else {}
    rounds: list[dict] = []
    work = project.cache_dir(pid) / "review"
    work.mkdir(parents=True, exist_ok=True)

    # once: lip sync
    p = project.load(pid)
    if project.role_source(p, "face") and not (p.get("sync") or {}).get("lipsync"):
        try:
            avsync.verify_and_fix(p, job.sub(0, 0.05))
            project.save(p)
        except Exception as e:  # noqa: BLE001
            log.warning("lip sync check failed: %s", e)
    env, hop = master_env(p)
    checked_joins: set[float] = set()
    span = 0.75 / max(1, max_rounds)
    for rn in range(max_rounds):
        base = 0.05 + rn * span
        p = project.load(pid)
        n_edges = sanitize_edges(p)
        project.save(p)
        job.update(base, f"دور {rn + 1} بازبینی: ساخت پیش‌نمایش")
        rr = render.render(p, job.sub(base, base + span * 0.45), preview=True)
        info = project.master(p)["probe"]
        fps = render.target_fps(info, p.get("export", {}).get("fps", 0))
        tm = cutter.TimeMap(render.project_keep(p, info, fps))
        joins = [t for t, _ in qc._joins(tm.keep)]
        v16 = work / f"voice16_{rn}.wav"
        v16.unlink(missing_ok=True)
        extract_audio(rr.get("voice_clean") or rr["voice"], v16, 16000, 1)
        fixes: list[dict] = []
        try:
            fixes += whisper_check(p, v16, tm, joins, work, job.sub(base + span * 0.45, base + span * 0.7))
        except UserError as e:
            log.info("whisper check skipped: %s", e)
        if client and caps.get("audio"):
            # first round: every join; later rounds: only joins that changed
            only = None if rn == 0 else {k for k, jt in enumerate(joins) if round(jt, 2) not in checked_joins}
            fixes += ai_listen(client, v16, joins, job.sub(base + span * 0.7, base + span * 0.9), only)
            checked_joins |= {round(jt, 2) for jt in joins}
        if client and caps.get("vision") and rn == 0 and p.get("zooms"):
            fixes += ai_zoom_check(client, p, tm, job.sub(base + span * 0.9, base + span))
        p = project.load(pid)
        done = apply(p, fixes, tm, env, hop)
        n_edges += sanitize_edges(p)
        project.save(p, snapshot=True)
        rounds.append({"round": rn + 1, "found": len(fixes), "fixed": len(done), "edges": n_edges,
                       "items": [{k: v for k, v in f.items() if k in ("kind", "t", "msg", "src", "side")} for f in fixes][:80]})
        if not done and not n_edges:
            break
    # final render + measurements
    p = project.load(pid)
    job.update(0.82, "ساخت خروجی نهایی")
    rr = render.render(p, job.sub(0.82, 0.96))
    report = qc.check(project.load(pid), rr, job.sub(0.96, 1.0), use_ai=False, retranscribe=False)
    report["rounds"] = len(rounds)
    report["review"] = rounds
    report["fixed"] = [it for r in rounds for it in r["items"]]
    report["ai"] = [x for x, ok in (("audio", bool(client and caps.get("audio"))), ("vision", bool(client and caps.get("vision")))) if ok]
    report["lipsync"] = (project.load(pid).get("sync") or {}).get("lipsync")

    def save(q):
        q["qc"] = report
        q.setdefault("renders", []).append(rr)
    project.update(pid, save)
    return {"render": rr, "qc": {"score": report["score"], "rounds": len(rounds), "issues": len(report["issues"]),
                                 "fixed": sum(r["fixed"] for r in rounds)}}
