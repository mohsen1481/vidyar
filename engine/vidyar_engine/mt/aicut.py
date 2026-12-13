"""Step 3 - professional cuts with an AI that listens (the skill's audio_analyze passes, win.py and join_check.py).

1. verbatim map: the AI hears ~280 s at a time together with the recogniser's indexed words and the current cut
   list, and returns what must go (false starts, repeated/abandoned sentences, self-corrections, stray syllables,
   coughs, fillers, asides) quoting the exact words, plus which current cuts/suggestions are wrong or right
2. every new cut is re-timed with beam-5 recognition of that stretch (win.py) and its edges are put into energy
   troughs between words (gaps.py)
3. join check: every cut join (3.5 s before / 3 s after in the edited voice) is listened to and judged strictly:
   clipped word? leftover repeat? unnatural? Fixes are applied and the fixed joins are checked again, up to 3
   rounds, until all are OK.
Without an AI that can hear, the same join rules are checked locally (edges inside words, a repeated word or
phrase across the join).
"""
from __future__ import annotations

import io
import logging
import subprocess
import tempfile
import wave
from difflib import SequenceMatcher
from pathlib import Path

import numpy as np

from .. import llm as llm_mod
from ..audio import rms_db
from ..ffmpeg_utils import ffmpeg_path, popen_kwargs
from ..jobs import UserError
from ..persian import compare_key
from . import cut as C
from . import plan as P
from . import work

log = logging.getLogger("vidyar.mt.aicut")

SYS = """You are the dialogue editor of a Persian tutorial YouTube channel. The presenter records in one
take while recording his screen and repeats a sentence when he makes a mistake. Decide - by LISTENING - what must be
removed so the final video sounds like one clean, natural delivery:
false starts, repeated or abandoned sentences (keep only the LAST complete version), self-corrections (the wrong word
and the correction phrase like «نه ببخشید»), stray syllables, coughs, hesitations (اِ، اوم، امم), talking to himself,
long waiting/typing without speech. NEVER remove content that is said only once; never clip a correct word; if
unsure, keep. The recogniser's Persian text is rough (misspelled) but its timestamps are good: judge by the audio.
Answer ONLY with JSON."""


# ------------------------------------------------------------------ audio helpers

def _mp3(x: np.ndarray, sr: int, kbps: int = 48) -> bytes:
    with tempfile.TemporaryDirectory() as td:
        w = Path(td) / "a.wav"
        o = Path(td) / "a.mp3"
        f = wave.open(str(w), "wb")
        f.setnchannels(1)
        f.setsampwidth(2)
        f.setframerate(sr)
        f.writeframes(np.clip(x, -32768, 32767).astype(np.int16).tobytes())
        f.close()
        subprocess.run([ffmpeg_path(), "-v", "error", "-y", "-i", str(w), "-ac", "1", "-b:a", f"{kbps}k", str(o)], check=True,
                       **popen_kwargs())
        return o.read_bytes()


def edited_voice(x: np.ndarray, sr: int, tl: P.TL) -> np.ndarray:
    """The cut voice (build_voice.py: 10 ms fades, silence where MG inserts play) at the analysis rate."""
    fade = int(0.010 * sr)
    ramp = np.linspace(0, 1, fade, dtype=np.float32)
    parts = []
    for k in tl.segs:
        n = int(round(k["duration"] * sr))
        if k["kind"] == "mg":
            parts.append(np.zeros(n, np.float32))
            continue
        s = int(round(k["source_from"] * sr))
        y = x[s:s + n].astype(np.float32)
        if len(y) < n:
            y = np.pad(y, (0, n - len(y)))
        y[:fade] *= ramp
        y[-fade:] *= ramp[::-1]
        parts.append(y)
    return np.concatenate(parts) if parts else np.zeros(1, np.float32)


# ------------------------------------------------------------------ text alignment

def find_quote(words: list[dict], quote: str, near: float, span: float = 25.0) -> tuple[int, int] | None:
    q = [compare_key(t) for t in (quote or "").split() if compare_key(t)]
    if not q:
        return None
    keys = [compare_key(w["w"]) for w in words]
    target = " ".join(q)
    best, bi = 0.0, -1
    n = len(q)
    for i, w in enumerate(words):
        if abs(w["s"] - near) > span or i + n > len(words):
            continue
        sc = SequenceMatcher(None, " ".join(keys[i:i + n]), target).ratio() - abs(w["s"] - near) * 0.002
        if sc > best:
            best, bi = sc, i
    return (bi, bi + n - 1) if best >= 0.55 else None


def retime(p: dict, a: float, b: float) -> list[dict]:
    """win.py: precise re-timing of a short range with beam 5."""
    from .. import config
    from .. import transcribe as T
    try:
        m, _ = T._local_model(T.default_model(), config.get("transcription.device", "auto"))
    except Exception:  # noqa: BLE001
        return []
    x, sr = work.read_wav(work.a16(p))
    seg = x[int(max(0, a) * sr):int(b * sr)].astype(np.float32) / 32768.0
    lang = P.ensure(p).get("lang") or "fa"
    segs, _ = m.transcribe(seg, language=lang if lang not in ("", "auto") else None, word_timestamps=True, beam_size=5,
                           vad_filter=False, condition_on_previous_text=False)
    return [{"s": round(w.start + a, 3), "e": round(w.end + a, 3), "w": w.word.strip()} for s in segs for w in (s.words or [])
            if w.word.strip()]


# ------------------------------------------------------------------ 1) verbatim map

def _chunks(words: list[dict], start: float, end: float, size: float = 280.0) -> list[tuple[float, float]]:
    out, t = [], start
    while t < end - 1:
        b = min(end, t + size)
        if b < end:  # end the chunk in the longest pause near the boundary
            gaps = [(words[i + 1]["s"] - words[i]["e"], (words[i]["e"] + words[i + 1]["s"]) / 2) for i in range(len(words) - 1)
                    if b - 25 < words[i]["e"] < b]
            if gaps:
                b = max(gaps)[1]
        out.append((t, b))
        t = b
    return out


def verbatim_pass(p: dict, client, job, decide: bool = False) -> dict:
    """decide=True (cut step): the AI map is the decision; rule cuts it does not confirm become suggestions."""
    mt = P.ensure(p)
    pl, words = mt["plan"], mt.get("words") or []
    x, sr = work.read_wav(work.a16(p))
    added, rejected, applied = 0, 0, 0
    chunks = _chunks(words, pl["start"], pl["end"])
    for ci, (a, b) in enumerate(chunks):
        job.update(ci / max(1, len(chunks)), f"هوش مصنوعی به صدا گوش می‌دهد ({ci + 1}/{len(chunks)})")
        ws = [(i, w) for i, w in enumerate(words) if a <= w["s"] < b]
        if not ws:
            continue
        cuts = [c for c in pl["cuts"] if a <= c["s"] < b]
        lines = " ".join(f"{i}:{w['w']}" for i, w in ws)
        cl = "\n".join(f"- id={c['id']} {c['s'] - a:.2f}-{c['e'] - a:.2f}s ({c['reason']}, {'ON' if c.get('enabled', True) else 'suggestion'}) "
                       f"{c.get('text', '')[:60]}" for c in cuts) or "none"
        user = (f"The attached audio is {b - a:.1f} s of the screen recording (times below are relative to its start).\n"
                f"Recogniser words (index:word, in order):\n{lines}\n\nCurrent automatic cuts in this part:\n{cl}\n\n"
                "1) Listen to the whole part. 2) List EVERY stretch that must be removed, as word index ranges with the exact "
                "words quoted; a sound with no recognised word (hesitation, cough) is given with seconds instead. 3) Say which "
                "current cuts are wrong (they remove needed speech) and which suggestions should be applied.\n"
                "JSON: {\"verbatim\":\"the transcript with {RETAKE}…{/RETAKE} and {FILLER} marks\",\"remove\":[{\"from\":index,"
                "\"to\":index,\"text\":\"quoted words\",\"reason\":\"retake|false_start|correction|stutter|filler|cough|aside\"} or "
                "{\"start\":sec,\"end\":sec,\"reason\":\"filler|cough|noise\"}],\"wrong_cuts\":[id],\"apply\":[id]}")
        audio = _mp3(x[int(a * sr):int(b * sr)], sr)
        try:
            res = client.chat_json(SYS, user, audios=[(audio, "mp3")], max_tokens=6000)
        except UserError as e:
            log.warning("verbatim pass failed: %s", e)
            continue
        if not isinstance(res, dict):
            continue
        mt.setdefault("verbatim", {})[f"{a:.1f}"] = str(res.get("verbatim", ""))[:20000]
        ids = {c["id"]: c for c in cuts}
        for cid in res.get("wrong_cuts") or []:
            c = ids.get(str(cid))
            if c and not c.get("toggled") and c.get("by") != "user":
                c["enabled"], c["by"], c["why"] = False, "ai", "هوش مصنوعی: این قسمت لازم است"
                rejected += 1
        for cid in res.get("apply") or []:
            c = ids.get(str(cid))
            if c and not c.get("toggled"):
                c["enabled"], c["by"], c["why"] = True, "ai", "هوش مصنوعی تأیید کرد"
                applied += 1
        confirmed: set[str] = set()
        budget = 0.4 * (b - a)
        for r in res.get("remove") or []:
            if not isinstance(r, dict):
                continue
            reason = str(r.get("reason", "retake"))[:16]
            if "from" in r and "to" in r:
                try:
                    i, j = sorted((int(r["from"]), int(r["to"])))
                except Exception:
                    continue
                q = find_quote(words, str(r.get("text", "")), words[i]["s"] if 0 <= i < len(words) else a) if r.get("text") else None
                if q:
                    i, j = q
                if not (0 <= i <= j < len(words)) or not (a - 1 <= words[i]["s"] <= b + 1):
                    continue
                s, e = words[i]["s"], words[j]["e"]
                text = " ".join(w["w"] for w in words[i:j + 1])
            else:
                try:
                    s, e = a + float(r["start"]), a + float(r["end"])
                except Exception:
                    continue
                text = ""
                if any(w["s"] + 0.05 < e and w["e"] - 0.05 > s and len(compare_key(w["w"])) > 3 for w in words):
                    continue   # a seconds-only removal may not swallow a recognised word
            if e - s <= 0.05 or e - s > budget:
                continue
            same = [c for c in cuts if c["s"] - 0.25 <= s and e <= c["e"] + 0.25]
            if same:   # an automatic cut already covers it: the AI confirms it
                for c in same:
                    confirmed.add(c["id"])
                    if not c.get("toggled"):
                        c["enabled"], c["by"], c["why"] = True, "ai", "هوش مصنوعی تأیید کرد"
                continue
            pl["cuts"].append({"id": P.uid(), "s": round(s - 0.03, 3), "e": round(e + 0.03, 3), "reason": reason, "text": text,
                               "enabled": True, "by": "ai", "why": "هوش مصنوعی شنید", "retime": True})
            budget -= e - s
            added += 1
        if decide:   # rule cuts the AI did not confirm stay only as suggestions (one click to apply)
            ok_ids = confirmed | {str(x) for x in (res.get("apply") or [])}
            for c in cuts:
                if c["id"] not in ok_ids and c.get("by") == "rule" and not c.get("toggled") and c.get("enabled", True):
                    c["enabled"], c["suggest"], c["why"] = False, True, "هوش مصنوعی این را لازم ندانست (پیشنهاد)"
                    rejected += 1
    return {"added": added, "rejected": rejected, "applied": applied, "chunks": len(chunks)}


# ------------------------------------------------------------------ 1b) ambiguous spots: short excerpts, every word

def ambiguous_pass(p: dict, client, job) -> dict:
    """Suggestions (cuts that are off) and short AI cuts: each heard alone in a short excerpt ("list every word with
    start-end, mark false starts") and decided cut / keep."""
    mt = P.ensure(p)
    pl = mt["plan"]
    items = [c for c in pl["cuts"] if not c.get("toggled") and c.get("by") != "user" and c.get("reason") not in ("insert", "wait")
             and (not c.get("enabled", True) or (c.get("by") == "ai" and c["e"] - c["s"] < 1.2))][:60]
    if not items:
        return {"checked": 0, "changed": 0}
    x, sr = work.read_wav(work.a16(p))
    gap = np.zeros(int(1.0 * sr), np.float32)
    changed = 0
    for k in range(0, len(items), 8):
        job.update(k / len(items), "بررسی جاهای مبهم با گوش دادن")
        batch = items[k:k + 8]
        parts, info = [], []
        t = 0.0
        for c in batch:
            a, b = max(0.0, c["s"] - 2.0), c["e"] + 2.0
            seg = x[int(a * sr):int(b * sr)].astype(np.float32)
            info.append(f"{len(info) + 1}: starts at {t:.1f}s; questioned part {t + c['s'] - a:.2f}-{t + c['e'] - a:.2f}s")
            parts += [seg, gap]
            t += len(seg) / sr + 1.0
        user = ("Excerpts of a Persian tutorial, separated by 1 s of silence:\n" + "\n".join(info) +
                "\nFor each excerpt list every word with start-end, mark false starts, repeats and hesitations, then decide whether "
                "the questioned part must be cut (it is a false start / repeat / filler / noise) or kept (needed speech).\n"
                "JSON: {\"items\":[{\"n\":1,\"words\":\"...\",\"cut\":true,\"why\":\"short\"}]}")
        try:
            res = client.chat_json(SYS, user, audios=[(_mp3(np.concatenate(parts), sr), "mp3")], max_tokens=3000)
        except UserError as e:
            log.warning("ambiguous pass failed: %s", e)
            continue
        for it in (res.get("items") or []) if isinstance(res, dict) else []:
            try:
                n = int(it.get("n", 0)) - 1
            except Exception:
                continue
            if 0 <= n < len(batch) and "cut" in it:
                c = batch[n]
                want = bool(it["cut"])
                if want != c.get("enabled", True):
                    c["enabled"], changed = want, changed + 1
                c["by"], c["why"] = "ai", ("هوش مصنوعی: " + str(it.get("why", ""))[:80]) if it.get("why") else c.get("why", "")
                c.pop("suggest", None) if want else c.update(suggest=True)
    return {"checked": len(items), "changed": changed}


# ------------------------------------------------------------------ 2) re-time + trough snapping

def refine_new(p: dict, env: np.ndarray, job) -> int:
    mt = P.ensure(p)
    pl, words = mt["plan"], mt["words"]
    todo = [c for c in pl["cuts"] if c.pop("retime", False) and c.get("text")]
    for k, c in enumerate(todo):
        job.update(k / max(1, len(todo)), "زمان‌بندی دقیق کات‌های جدید (beam 5)")
        nw = retime(p, c["s"] - 1.5, c["e"] + 1.5)
        q = find_quote(nw, c["text"], c["s"], 3.0) if nw else None
        if q:
            c["s"], c["e"] = round(nw[q[0]]["s"] - 0.03, 3), round(nw[q[1]]["e"] + 0.03, 3)
    C.snap_cuts([c for c in pl["cuts"] if c.get("by") == "ai"], env, words)
    return len(todo)


# ------------------------------------------------------------------ 3) join check

def joins(pl: dict) -> list[dict]:
    return sorted([c for c in pl["cuts"] if c.get("enabled", True)], key=lambda c: c["e"])


def local_join_issues(pl: dict, words: list[dict]) -> list[tuple[dict, str, str]]:
    """Edges inside a word (a clipped word); the same word(s) right before and right after a join."""
    out = []
    cuts = joins(pl)
    for c in cuts:
        hit = False
        for w in words:
            if w["s"] + 0.04 < c["s"] < w["e"] - 0.04:
                out.append((c, "clipped_before", ""))
                hit = True
                break
            if w["s"] + 0.04 < c["e"] < w["e"] - 0.04:
                out.append((c, "clipped_after", ""))
                hit = True
                break
        if hit:
            continue
        keep = [w for w in words if not any(x["s"] <= (w["s"] + w["e"]) / 2 <= x["e"] for x in cuts)]
        before = [w for w in keep if w["e"] <= c["s"] + 0.02][-3:]
        after = [w for w in keep if w["s"] >= c["e"] - 0.02][:3]
        bk = [compare_key(w["w"]) for w in before]
        ak = [compare_key(w["w"]) for w in after]
        for n in (3, 2, 1):
            if len(bk) >= n and len(ak) >= n and bk[-n:] == ak[:n] and all(len(k) > 1 for k in bk[-n:]):
                if n == 1 and bk[-1] in C.cutter.EMPHASIS:
                    continue
                out.append((c, "leftover_repeat", " ".join(w["w"] for w in before[-n:])))
                break
    return out


def ai_join_issues(p: dict, client, cuts: list[dict], tl: P.TL) -> list[tuple[dict, str, str]]:
    x, sr = work.read_wav(work.a16(p))
    v = edited_voice(x, sr, tl)
    del x
    gap = np.zeros(int(1.5 * sr), np.float32)
    out = []
    for k in range(0, len(cuts), 12):
        batch = cuts[k:k + 12]
        parts = []
        for c in batch:
            t = tl.s2t(c["e"] + 0.001)
            seg = v[int(max(0, t - 3.5) * sr):int((t + 3.0) * sr)]
            pad = int(max(0, 3.5 - t) * sr)
            parts += [np.zeros(pad, np.float32), seg, np.zeros(max(0, int(6.5 * sr) - pad - len(seg)), np.float32), gap]
        audio = _mp3(np.concatenate(parts), sr, 64)
        user = (f"{len(batch)} excerpts of the edited voice, excerpt N starts at (N-1)*8 s, the splice is 3.5 s into each "
                "excerpt. For each excerpt transcribe it and judge the splice STRICTLY: is a word clipped before the splice, "
                "is a word clipped after it, is a repeated/abandoned fragment left over (quote it exactly), or does it sound "
                "unnatural? JSON: {\"joins\":[{\"n\":1,\"text\":\"\",\"verdict\":\"ok|clipped_before|clipped_after|"
                "leftover_repeat|unnatural\",\"leftover\":\"quoted words or empty\"}]}")
        try:
            res = client.chat_json(SYS, user, audios=[(audio, "mp3")], max_tokens=3000)
        except UserError as e:
            log.warning("join check failed: %s", e)
            continue
        for j in (res.get("joins") or []) if isinstance(res, dict) else []:
            try:
                n = int(j.get("n", 0)) - 1
            except Exception:
                continue
            verdict = str(j.get("verdict", "ok"))
            if 0 <= n < len(batch) and verdict != "ok":
                out.append((batch[n], verdict, str(j.get("leftover", ""))))
    return out


def fix(pl: dict, words: list[dict], env: np.ndarray, issue: tuple[dict, str, str]) -> bool:
    c, verdict, quote = issue
    if c.get("by") == "user" and c.get("locked"):
        return False
    if verdict == "clipped_before":      # the cut starts inside a word
        w = next((w for w in words if w["s"] - 0.02 < c["s"] < w["e"] + 0.06), None)
        if w and (c["s"] - w["s"]) < (w["e"] - w["s"]) / 2:
            ns = w["s"] - 0.02          # most of the word is inside the cut: remove the whole word
        else:
            ns = (w["e"] + 0.02) if w else c["s"] + 0.08   # keep the word: start after it
        if ns >= c["e"] - 0.05:   # nothing left to remove except part of a word: drop this cut
            c["enabled"], c["why"] = False, "این کات وسط یک کلمه بود و حذف شد"
            c["fixed"] = verdict
            return True
        c["s"] = C.snap(round(ns, 3), env, [], "start", reach=0.06)
    elif verdict == "clipped_after":     # the cut ends inside a word
        w = next((w for w in words if w["s"] - 0.06 < c["e"] < w["e"] + 0.02), None)
        if w and (w["e"] - c["e"]) < (w["e"] - w["s"]) / 2:
            ne = w["e"] + 0.02          # most of the word is inside the cut: remove the whole word
        else:
            ne = (w["s"] - 0.02) if w else c["e"] - 0.08   # keep the word: end before it
        if ne <= c["s"] + 0.05:
            c["enabled"], c["why"] = False, "این کات وسط یک کلمه بود و حذف شد"
            c["fixed"] = verdict
            return True
        c["e"] = C.snap(round(ne, 3), env, [], "end", reach=0.06)
    elif verdict == "leftover_repeat":
        # keep the LAST version: the repeated words right before the join are the abandoned take
        qn = [compare_key(t) for t in (quote or "").split() if compare_key(t)]
        before = [w for w in words if w["e"] <= c["s"] + 0.02 and w["s"] >= c["s"] - 8][-max(1, len(qn)):] if qn else []
        q = None
        if before and SequenceMatcher(None, " ".join(compare_key(w["w"]) for w in before), " ".join(qn)).ratio() >= 0.6:
            s, e = before[0]["s"], before[-1]["e"]
            q = True
        elif quote:
            q = find_quote(words, quote, c["s"], 6.0)
            if q:
                s, e = words[q[0]]["s"], words[q[1]]["e"]
        if q:
            pass
        else:   # the last words before the join are repeated after it: extend the cut backwards over them
            before = [w for w in words if w["e"] <= c["s"] + 0.02][-2:]
            if not before:
                return False
            s, e = before[0]["s"], c["s"]
        if e <= c["s"] + 0.05 and s < c["s"]:
            c["s"] = C.snap(round(s - 0.03, 3), env, [], "start", reach=0.06)
        elif s >= c["e"] - 0.05:
            c["e"] = C.snap(round(e + 0.03, 3), env, [], "end", reach=0.06)
        else:
            return False
    else:
        c["review"] = True   # unnatural: shown to the user
        return False
    c["fixed"] = verdict
    return True


def run_step(p: dict, job, opts: dict | None = None) -> dict:
    mt = P.ensure(p)
    pl = mt["plan"]
    if not mt.get("words"):
        raise UserError("اول مرحله‌ی کات را اجرا کنید.")
    conf = llm_mod.configured()
    hears = conf.get("ok") and conf.get("caps", {}).get("audio")
    client = llm_mod.LLM() if hears else None
    x, sr = work.read_wav(work.a16(p))
    env = rms_db(x.astype(np.float32) / 32768.0, sr, C.HOP)
    del x
    rep: dict = {"engine": f"{conf.get('provider')}:{conf.get('model')}" if hears else "local"}
    if hears:
        if not mt.get("ai_map"):   # the cut step did not listen yet (no AI then): build the map now
            rep["map"] = verbatim_pass(p, client, job.sub(0, 0.4), decide=True)
            mt["ai_map"] = True
        rep["ambiguous"] = ambiguous_pass(p, client, job.sub(0.4, 0.5))
        rep["retimed"] = refine_new(p, env, job.sub(0.5, 0.6))
    words = mt["words"]
    rounds, fixed, checked, flagged = 0, 0, 0, 0
    todo = joins(pl)
    for rnd in range(3):
        if not todo:
            break
        rounds += 1
        job.update(0.6 + 0.13 * rnd, f"گوش دادن به محل اتصال کات‌ها (دور {rnd + 1})")
        tl = P.TL(P.build_segments(pl, mt["sil"]))
        issues = local_join_issues(pl, words)
        ids = {c["id"] for c in todo}
        issues = [i for i in issues if i[0]["id"] in ids]
        if hears:
            got = {i[0]["id"] for i in issues}
            issues += [i for i in ai_join_issues(p, client, todo, tl) if i[0]["id"] not in got]
        checked += len(todo)
        nxt = []
        for iss in issues:
            if fix(pl, words, env, iss):
                fixed += 1
                nxt.append(iss[0])
            elif iss[1] == "unnatural":
                flagged += 1
        todo = nxt   # re-check only the joins that were changed
    pl["cuts"].sort(key=lambda c: c["s"])
    tl = P.TL(P.build_segments(pl, mt["sil"]))
    rep.update({"join_rounds": rounds, "joins_checked": checked, "joins_fixed": fixed, "joins_flagged": flagged,
                "final": round(tl.total, 1), "cuts": sum(1 for c in pl["cuts"] if c.get("enabled", True))})
    if client is not None:
        rep["cost"] = client.cost()
    if not hears:
        rep["note"] = "هوش مصنوعیِ شنوا (مثل Gemini) تنظیم نشده؛ فقط بررسی‌های خودکار محلی انجام شد."
    mt["steps"]["aicut"] = {"report": rep}
    return rep
