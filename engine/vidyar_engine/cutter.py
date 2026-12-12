"""Automatic cut planning: silences, fillers, stutters, retakes, dead air — word precise.

All times are in master-source seconds. Output is a list of *removal* ranges, each with a reason and
an `enabled` flag the user can toggle. Keep ranges are derived from enabled removals.
"""
from __future__ import annotations

import logging
import re
import uuid
from difflib import SequenceMatcher

import numpy as np

from .persian import compare_key, is_filler

log = logging.getLogger("vidyar.cutter")

AGGR = {
    "gentle": {"silence_min": 0.9, "keep_pause": 0.35, "retake_sim": 0.82},
    "normal": {"silence_min": 0.55, "keep_pause": 0.22, "retake_sim": 0.74},
    "tight": {"silence_min": 0.35, "keep_pause": 0.14, "retake_sim": 0.68},
}


def _rid() -> str:
    return uuid.uuid4().hex[:8]


STOP = {"و", "که", "از", "به", "با", "در", "را", "رو", "این", "اون", "آن", "یه", "یک", "من", "تو", "ما", "هم", "می", "یا", "تا",
        "برای", "اگه", "اگر", "the", "a", "an", "to", "of", "and", "in", "is", "it", "we", "i", "you", "so", "this", "that"}
EMPHASIS = {"خیلی", "کلی", "نه", "آره", "بله", "واقعا", "واقعاً", "حتما", "حتماً", "دقیقا", "دقیقاً", "very", "really", "no", "yes"}
STANDALONE = {"سلام", "خب", "خوب", "بله", "آره", "نه", "مرسی", "ممنون", "باشه", "اوکی", "ok", "okay", "خداحافظ", "خدانگهدار",
              "hello", "hi", "yes", "no", "so", "well", "now", "next", "دوستان", "عزیزان"}


def _k(w: dict) -> str:
    return compare_key(w["w"])


def _same(a: str, b: str) -> bool:
    if not a or not b:
        return False
    if a == b:
        return True
    if len(a) >= 3 and len(b) >= 3 and (a.startswith(b) or b.startswith(a)):
        return True
    return len(a) >= 3 and SequenceMatcher(None, a, b).ratio() >= 0.75


def pause_between(env: np.ndarray, hop: float, t0: float, t1: float) -> float:
    """Longest low-energy run (seconds) between two times, from the audio itself (Whisper gaps are unreliable)."""
    if env is None or not len(env) or t1 <= t0:
        return max(0.0, t1 - t0)
    a, b = max(0, int(t0 / hop)), min(len(env), int(t1 / hop) + 1)
    if b - a < 2:
        return 0.0
    floor = _floor(env)
    seg = env[a:b] < floor
    best = cur = 0
    for v in seg:
        cur = cur + 1 if v else 0
        best = max(best, cur)
    return best * hop


_FLOOR_CACHE: dict = {}


def _floor(env: np.ndarray) -> float:
    key = (id(env), len(env))
    if key not in _FLOOR_CACHE:
        lo, hi = float(np.percentile(env, 10)), float(np.percentile(env, 80))
        _FLOOR_CACHE.clear()
        _FLOOR_CACHE[key] = lo + max(6.0, (hi - lo) * 0.25)
    return _FLOOR_CACHE[key]


def _pause_before(words, i, env, hop) -> float:
    if i == 0:
        return 9.0
    prev = words[i - 1]
    return max(pause_between(env, hop, (prev["s"] + prev["e"]) / 2, (words[i]["s"] + words[i]["e"]) / 2), words[i]["s"] - prev["e"] if env is None else 0.0)


def detect_retakes(words: list[dict], env: np.ndarray | None = None, hop: float = 0.01, max_span: int = 30,
                   max_seconds: float = 25.0) -> list[dict]:
    """Restart detection, independent of punctuation and phrase segmentation.

    A retake is: at word i the speaker starts something, stops, then at word j (> i) starts again with the same
    words. We look for j where words[j:j+k] repeats words[i:i+k] (k >= 2, fuzzy per word) and require:
      * the earlier attempt is short relative to the repeat (span j-i <= k + 6): an abandoned or redone take,
        not two different sentences that share a few words;
      * the restart at j comes after an audible pause (>= 0.2 s) or the attempt is a complete repeat;
      * the attempt starts at a clause start (pause before i or after punctuation) or right after the previous kept word;
      * a stop-word-only match needs k >= 3.
    The earlier attempt [i, j) is removed; the last take is always kept.
    """
    keys = [_k(w) for w in words]
    n = len(words)
    out = []
    i = 0
    while i < n - 2:
        found = None
        for j in range(i + 1, min(n, i + max_span + 1)):
            if words[j]["s"] - words[i]["s"] > max_seconds:
                break
            if not _same(keys[i], keys[j]):
                continue
            k = 0
            while j + k < n and i + k < j and _same(keys[i + k], keys[j + k]):
                k += 1
            if k < 2:
                continue
            content = [keys[i + q] for q in range(k) if keys[i + q] not in STOP]
            if not content and k < 3:
                continue
            if all(kk in EMPHASIS for kk in keys[i:j]):
                continue
            span = j - i
            if span > k + 6:
                continue
            gap = _pause_before(words, j, env, hop)
            clause = i == 0 or words[i - 1]["w"].rstrip().endswith((".", "،", ",", "؟", "?", "!", "…")) or _pause_before(words, i, env, hop) >= 0.2
            full_repeat = span == k and k >= 3
            if (gap >= 0.2 or full_repeat) and (clause or span <= 3):
                found = (j, k)
                break
        if found:
            j, k = found
            out.append({"s": words[i]["s"], "e": words[j]["s"], "reason": "retake", "wi": i, "wj": j,
                        "text": " ".join(w["w"] for w in words[i:j])})
            i = j
        else:
            i += 1
    return out


def detect_stutters(words: list[dict], env: np.ndarray | None = None, hop: float = 0.01) -> list[dict]:
    """Repeated single words that are an audible restart ("من، من فکر می‌کنم"), never emphasis ("خیلی خیلی")."""
    out = []
    for i in range(len(words) - 1):
        a, b = _k(words[i]), _k(words[i + 1])
        if not a or a in EMPHASIS:
            continue
        gap = _pause_before(words, i + 1, env, hop)
        if a == b and gap >= 0.15:
            out.append({"s": words[i]["s"], "e": words[i + 1]["s"], "reason": "stutter", "text": words[i]["w"]})
        elif len(a) >= 2 and len(b) > len(a) + 1 and b.startswith(a) and words[i]["e"] - words[i]["s"] < 0.35 and gap >= 0.12:
            out.append({"s": words[i]["s"], "e": words[i + 1]["s"], "reason": "stutter", "text": words[i]["w"]})
    return out


def detect_fillers(words: list[dict], lang: str, env: np.ndarray | None = None, hop: float = 0.01,
                   speech: list[tuple[float, float]] | None = None) -> list[dict]:
    """Fillers are isolated short sounds: a token from the filler list, or a short speech island with at most one
    transcribed token that is not a meaningful standalone word. A filler-looking token glued to its neighbours
    (e.g. Whisper writing «امروز» as «ام روز») is never removed."""
    out = []
    for i, w in enumerate(words):
        if not is_filler(w["w"], lang):
            continue
        before = _pause_before(words, i, env, hop)
        after = _pause_before(words, i + 1, env, hop) if i + 1 < len(words) else 9.0
        if before < 0.15 or after < 0.15:
            continue
        prev_e = words[i - 1]["e"] if i else w["s"] - 0.2
        nxt_s = words[i + 1]["s"] if i + 1 < len(words) else w["e"] + 0.2
        out.append({"s": max(prev_e, w["s"] - 0.04), "e": min(nxt_s, w["e"] + 0.04), "reason": "filler", "text": w["w"]})
    # speech islands that the transcript (almost) ignores: "اممم", "من،", breaths with voice
    for a, b in speech or []:
        if b - a > 0.75 or b - a < 0.08:
            continue
        inside = [w for w in words if (w["s"] + w["e"]) / 2 >= a - 0.05 and (w["s"] + w["e"]) / 2 <= b + 0.05]
        if len(inside) > 1:
            continue
        if inside and (compare_key(inside[0]["w"]) in STANDALONE or re.search(r"[A-Za-z0-9۰-۹]", inside[0]["w"])):
            continue
        if inside and len(compare_key(inside[0]["w"])) > 6:
            continue
        lpause = pause_between(env, hop, a - 0.6, a + 0.02) if env is not None else 1.0
        rpause = pause_between(env, hop, b - 0.02, b + 0.6) if env is not None else 1.0
        if lpause >= 0.2 and rpause >= 0.2:
            out.append({"s": a - 0.03, "e": b + 0.03, "reason": "filler", "text": inside[0]["w"] if inside else "…", "island": True})
    return out


def detect_silences(speech: list[tuple[float, float]], words: list[dict], duration: float, cfg: dict) -> list[dict]:
    """Shorten long pauses between speech, keeping a natural breath."""
    # speech timeline: union of VAD regions and word spans (VAD can miss soft words)
    spans = [(a, b) for a, b in speech] + [(w["s"], w["e"]) for w in words]
    spans.sort()
    merged: list[list[float]] = []
    for a, b in spans:
        if merged and a <= merged[-1][1] + 0.05:
            merged[-1][1] = max(merged[-1][1], b)
        else:
            merged.append([a, b])
    out = []
    pb, pa, keep = cfg["pad_before"], cfg["pad_after"], cfg["keep_pause"]
    for i in range(len(merged) - 1):
        gap_s, gap_e = merged[i][1], merged[i + 1][0]
        if gap_e - gap_s >= cfg["silence_min"]:
            s = gap_s + max(pa, keep / 2)
            e = gap_e - max(pb, keep / 2)
            if e - s > 0.08:
                out.append({"s": s, "e": e, "reason": "silence"})
    if cfg.get("trim_dead_air", True) and merged:
        if merged[0][0] > 0.4:
            out.append({"s": 0.0, "e": max(0.0, merged[0][0] - 0.25), "reason": "deadair"})
        if duration - merged[-1][1] > 0.6:
            out.append({"s": merged[-1][1] + 0.35, "e": duration, "reason": "deadair"})
    return out


def refine_words(words: list[dict], env_db: np.ndarray, hop: float, search: float = 0.25) -> list[dict]:
    """Correct Whisper's word boundaries from the audio itself.

    Whisper timestamps are often 100-300 ms off for Persian. A word's true onset is where the energy rises
    above the local noise floor; its true end is where the energy decays back (including breathy tails).
    Boundaries never cross into neighbouring words. Returns new word dicts (original kept in ws/we).
    """
    if not len(words) or len(env_db) < 10 or "ws" in words[0]:
        return words
    n = len(env_db)
    floor = float(np.percentile(env_db, 12))
    speech = float(np.percentile(env_db, 85))
    thr = floor + max(6.0, (speech - floor) * 0.22)
    out = []
    for i, w in enumerate(words):
        prev_e = words[i - 1]["e"] if i else 0.0
        next_s = words[i + 1]["s"] if i + 1 < len(words) else w["e"] + search * 2
        s, e = float(w["s"]), float(w["e"])
        # onset: walk left while energy stays above threshold
        a = int(s / hop)
        lo = max(int(max(prev_e, s - search) / hop), 0)
        k = min(max(a, 0), n - 1)
        while k > lo and env_db[k - 1] > thr:
            k -= 1
        if env_db[min(max(a, 0), n - 1)] <= thr:  # timestamp lies in silence: move right to the real onset
            hi = min(int(min(e, s + search) / hop), n - 1)
            j = min(max(a, 0), n - 1)
            while j < hi and env_db[j] <= thr:
                j += 1
            k = j if j < hi else a
        s2 = k * hop
        # offset: walk right while energy stays above threshold; if Whisper's end lies in silence, walk back
        b_ = min(max(int(e / hop), 0), n - 1)
        hi = min(int(min(next_s, e + search) / hop), n - 1)
        k = b_
        if env_db[k] > thr:
            while k < hi and env_db[k] > thr:
                k += 1
        else:
            lo2 = max(int(max(s2, e - 0.8) / hop), 0)
            while k > lo2 and env_db[k - 1] <= thr:
                k -= 1
            k = min(b_, k + int(0.06 / hop))  # keep a short natural decay
        e2 = k * hop
        if e2 - s2 < 0.05:
            s2, e2 = s, e
        out.append(dict(w, s=round(max(prev_e, s2), 3), e=round(max(s2 + 0.05, min(next_s, e2)), 3), ws=w["s"], we=w["e"]))
    return out


def refine_edges(removals: list[dict], env_db: np.ndarray, hop: float, words: list[dict]) -> None:
    """Snap cut edges to the quietest nearby point without entering a word."""
    starts = np.array([w["s"] for w in words]) if words else np.array([])
    ends = np.array([w["e"] for w in words]) if words else np.array([])

    def quiet(t: float, lo: float, hi: float) -> float:
        a, b = int(max(0, lo) / hop), int(max(0, hi) / hop)
        if b - a < 2 or b > len(env_db):
            return t
        i = int(np.argmin(env_db[a:b]))
        return (a + i) * hop

    for r in removals:
        if r["reason"] in ("retake", "deadair", "manual", "script"):
            continue
        s, e = r["s"], r["e"]
        # cut start: after the previous word ends
        prev_end = ends[ends <= s + 0.02].max() if len(ends) and (ends <= s + 0.02).any() else s - 0.25
        s2 = quiet(s, max(prev_end + 0.04, s - 0.25), s + 0.12)
        next_start = starts[starts >= e - 0.02].min() if len(starts) and (starts >= e - 0.02).any() else e + 0.25
        e2 = quiet(e, e - 0.12, min(next_start - 0.04, e + 0.25))
        if e2 - s2 > 0.05:
            r["s"], r["e"] = s2, e2


def merge_ranges(ranges: list[dict]) -> list[dict]:
    ranges = sorted(ranges, key=lambda r: r["s"])
    out: list[dict] = []
    prio = {"retake": 5, "script": 5, "manual": 6, "deadair": 4, "stutter": 3, "filler": 2, "silence": 1}
    islands = [dict(r) for r in ranges if r.get("island")]
    ranges = [r for r in ranges if not r.get("island")]
    for r in ranges:
        if out and r["s"] <= out[-1]["e"] + 0.02:
            last = out[-1]
            last["e"] = max(last["e"], r["e"])
            if prio.get(r["reason"], 0) > prio.get(last["reason"], 0):
                last["reason"] = r["reason"]
                if r.get("text"):
                    last["text"] = r["text"]
        else:
            out.append(dict(r))
    out = sorted(out + islands, key=lambda r: r["s"])
    return out


def plan_cuts(words: list[dict], speech: list[tuple[float, float]], duration: float, env_db: np.ndarray, hop: float,
              settings: dict, lang: str = "fa") -> list[dict]:
    cfg = dict(settings)
    level = settings.get("aggressiveness", "normal")
    if level in AGGR:  # presets win; "custom" keeps the explicit numbers
        cfg.update(AGGR[level])
    cfg.setdefault("silence_min", 0.55)
    cfg.setdefault("keep_pause", 0.22)
    cfg.setdefault("retake_sim", 0.74)
    cfg.setdefault("pad_before", 0.10)
    cfg.setdefault("pad_after", 0.14)
    words = refine_words(words, env_db, hop)
    removals: list[dict] = []
    removals += detect_silences(speech, words, duration, cfg)
    if cfg.get("remove_fillers", True):
        removals += detect_fillers(words, lang, env_db, hop, speech)
    if cfg.get("remove_stutters", True):
        removals += detect_stutters(words, env_db, hop)
    if cfg.get("remove_retakes", True):
        removals += detect_retakes(words, env_db, hop)
    refine_edges(removals, env_db, hop, words)
    removals = [r for r in removals if r["e"] - r["s"] >= 0.05]
    merged = merge_ranges(removals)
    for r in merged:
        r["id"] = _rid()
        r["enabled"] = True
        r["s"], r["e"] = round(max(0.0, r["s"]), 3), round(min(duration, r["e"]), 3)
    return merged


def keep_ranges(removals: list[dict], duration: float, fps: float | None = None, min_len: float = 0.08) -> list[tuple[float, float]]:
    """Derive keep ranges (snapped to the frame grid when fps is given)."""
    rem = sorted([(r["s"], r["e"]) for r in removals if r.get("enabled", True)])
    keep: list[tuple[float, float]] = []
    cur = 0.0
    for s, e in rem:
        if s > cur:
            keep.append((cur, s))
        cur = max(cur, e)
    if cur < duration:
        keep.append((cur, duration))
    if fps:
        snapped = []
        for a, b in keep:
            a2 = round(a * fps) / fps
            b2 = min(round(b * fps) / fps, int(duration * fps) / fps)
            if b2 - a2 >= max(min_len, 1.0 / fps):
                snapped.append((round(a2, 6), round(b2, 6)))
        keep = snapped
    else:
        keep = [(a, b) for a, b in keep if b - a >= min_len]
    return keep


class TimeMap:
    """Maps master time <-> output time for a list of keep ranges."""

    def __init__(self, keep: list[tuple[float, float]]):
        self.keep = keep
        self.out_starts = []
        acc = 0.0
        for a, b in keep:
            self.out_starts.append(acc)
            acc += b - a
        self.duration = acc

    def to_out(self, t: float) -> float | None:
        for (a, b), o in zip(self.keep, self.out_starts):
            if a <= t <= b:
                return o + (t - a)
        return None

    def to_out_clamped(self, t: float) -> float:
        for (a, b), o in zip(self.keep, self.out_starts):
            if t < a:
                return o
            if t <= b:
                return o + (t - a)
        return self.duration

    def range_to_out(self, s: float, e: float) -> list[tuple[float, float]]:
        """Map a master range to (possibly several) output ranges."""
        out = []
        for (a, b), o in zip(self.keep, self.out_starts):
            lo, hi = max(a, s), min(b, e)
            if hi > lo:
                out.append((o + lo - a, o + hi - a))
        merged: list[tuple[float, float]] = []
        for r in out:
            if merged and abs(r[0] - merged[-1][1]) < 1e-3:
                merged[-1] = (merged[-1][0], r[1])
            else:
                merged.append(r)
        return merged

    def to_master(self, t: float) -> float:
        for (a, b), o in zip(self.keep, self.out_starts):
            if t <= o + (b - a):
                return a + max(0.0, t - o)
        return self.keep[-1][1] if self.keep else 0.0


def spectral_flux(x: np.ndarray, sr: int, a: float, b: float) -> float:
    """Mean change of the (normalised) log spectrum between 10 ms frames over the loud part of [a, b].
    Held hesitations (اِ…، امم…) are nearly constant; real words change quickly."""
    seg = x[int(max(0, a) * sr): int(b * sr)]
    n, hop = int(0.025 * sr), int(0.01 * sr)
    if len(seg) < n + 3 * hop:
        return 99.0
    fr = np.stack([seg[i:i + n] * np.hanning(n) for i in range(0, len(seg) - n, hop)])
    S = np.abs(np.fft.rfft(fr, axis=1)) ** 2
    edges = np.geomspace(3, S.shape[1] - 1, 25).astype(int)
    L = np.log(np.stack([S[:, edges[k]:edges[k + 1] + 1].mean(axis=1) for k in range(24)], axis=1) + 1e-9)
    e = L.mean(axis=1)
    L = L[e > np.percentile(e, 30)]
    if len(L) < 4:
        return 99.0
    L = L - L.mean(axis=1, keepdims=True)
    return float(np.mean(np.linalg.norm(np.diff(L, axis=0), axis=1)))


def _real_word(r: dict, lang: str) -> bool:
    """The recogniser heard a real (non-filler) word in this island: never cut it without an AI that listens."""
    t = (r.get("text") or "").strip(" ،,.…")
    return bool(t) and not is_filler(t, lang)


def verify_islands(removals: list[dict], words: list[dict], wav16: str, lang: str, model_id: str = "") -> int:
    """Decide suspected filler islands. With an AI that can listen (e.g. Gemini) each short sound is judged in its
    context. Without one, nothing doubtful is cut automatically: the island stays as a disabled *suggestion*
    (one click to apply), so a real word is never removed. Returns how many islands are cut."""
    import io

    import numpy as np
    import soundfile as sf

    from . import llm as llm_mod
    isl = [r for r in removals if r.get("island")]
    if not isl:
        return 0
    x, sr = sf.read(wav16, dtype="float32")
    if x.ndim > 1:
        x = x.mean(axis=1)
    # 0) acoustics: a held, unchanging voiced sound is a hesitation (relative to this speaker's normal speech)
    try:
        ref = [spectral_flux(x, sr, w["s"], w["e"]) for w in words if w["e"] - w["s"] > 0.3][:400]
        ref = [v for v in ref if v < 90]
        med = float(np.median(ref)) if len(ref) >= 8 else 0.0
        for r in isl:
            if _real_word(r, lang):
                continue
            fl = spectral_flux(x, sr, r["s"] + 0.03, r["e"] - 0.03)
            r["flux"] = round(fl / med, 2) if med else None
            if med and r["e"] - r["s"] >= 0.28 and fl < 0.55 * med:
                r["enabled"], r["decided"] = True, "held"
    except Exception as e:  # noqa: BLE001
        log.info("island acoustics skipped: %s", e)
    # 1) local re-listen: the island alone, without the sentence around it, no prompt. A hesitation comes back as
    #    a filler token ("اه", "ام"); a real word comes back as that word -> keep it.
    try:
        from . import transcribe
        model, _ = transcribe._local_model(model_id or transcribe.default_model(), "auto")
        for r in isl:
            if r.get("decided") or _real_word(r, lang):
                continue
            clip = x[int(max(0, r["s"] - 0.05) * sr): int((r["e"] + 0.05) * sr)]
            clip = np.concatenate([np.zeros(int(0.3 * sr), np.float32), clip, np.zeros(int(0.3 * sr), np.float32)])
            segs, _ = model.transcribe(clip, language=None if lang in ("", "auto") else lang, beam_size=5, vad_filter=False,
                                       condition_on_previous_text=False, without_timestamps=True)
            txt = " ".join(s_.text for s_ in segs).strip()
            r["verify"] = txt
            toks = [t for t in re.split(r"[\s،,.…]+", txt) if t]
            if toks and is_filler(toks[0], lang):
                r["enabled"], r["decided"] = True, "filler"
    except Exception as e:  # noqa: BLE001
        log.info("island re-listen skipped: %s", e)
    undecided = [r for r in isl if not r.get("decided")]
    for r in undecided:
        r["enabled"] = False
        r["suggest"] = True
    conf = llm_mod.configured()
    if not undecided or not (conf.get("ok") and conf.get("caps", {}).get("audio")):
        return sum(1 for r in isl if r.get("enabled"))
    isl = undecided
    client = llm_mod.LLM()
    audios, ctx = [], []
    for r in isl:
        a, b = max(0.0, r["s"] - 1.5), r["e"] + 1.5
        buf = io.BytesIO()
        sf.write(buf, x[int(a * sr): int(b * sr)], sr, format="WAV", subtype="PCM_16")
        audios.append((buf.getvalue(), "wav"))
        ctx.append(round(r["s"] - a, 2))
    cut = 0
    for k in range(0, len(isl), 10):
        part = isl[k:k + 10]
        try:
            res = client.chat_json(
                "You are a dialogue editor for Persian tutorials.",
                f"{len(part)} clips in order. In each clip a short sound starts at the given second: "
                f"{', '.join(f'{i}: {ctx[k + i]}s' for i in range(len(part)))}. Is that short sound a hesitation/filler "
                "(اِ، اوم، امم), a false start or stuttered word that is repeated right after, or breath noise (=> cut) - "
                "or a real word that belongs to the sentence (=> keep)? JSON: {\"clips\":[{\"i\":0,\"cut\":true}]}",
                audios=audios[k:k + 10], max_tokens=600)
        except Exception:
            res = {}
        dec = {int(c_["i"]): bool(c_.get("cut")) for c_ in (res.get("clips") or []) if isinstance(c_, dict) and "i" in c_} if isinstance(res, dict) else {}
        for i, r in enumerate(part):
            r["enabled"] = dec.get(i, False)
            r["suggest"] = not r["enabled"]
            r["decided"] = "ai"
    return sum(1 for r in removals if r.get("island") and r.get("enabled"))
