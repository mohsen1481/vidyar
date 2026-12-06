"""Automatic cut planning: silences, fillers, stutters, retakes, dead air — word precise.

All times are in master-source seconds. Output is a list of *removal* ranges, each with a reason and
an `enabled` flag the user can toggle. Keep ranges are derived from enabled removals.
"""
from __future__ import annotations

import uuid
from difflib import SequenceMatcher

import numpy as np

from .persian import compare_key, is_filler

AGGR = {
    "gentle": {"silence_min": 0.9, "keep_pause": 0.35, "retake_sim": 0.82},
    "normal": {"silence_min": 0.55, "keep_pause": 0.22, "retake_sim": 0.74},
    "tight": {"silence_min": 0.35, "keep_pause": 0.14, "retake_sim": 0.68},
}


def _rid() -> str:
    return uuid.uuid4().hex[:8]


def _phrases(words: list[dict], gap: float = 0.45) -> list[list[int]]:
    """Split word indices into phrases at pauses or sentence punctuation."""
    out: list[list[int]] = []
    cur: list[int] = []
    for i, w in enumerate(words):
        if cur and (w["s"] - words[cur[-1]]["e"] > gap):
            out.append(cur)
            cur = []
        cur.append(i)
        if w["w"].endswith((".", "؟", "?", "!")):
            out.append(cur)
            cur = []
    if cur:
        out.append(cur)
    return out


def _text(words: list[dict], idx: list[int]) -> str:
    return " ".join(compare_key(words[i]["w"]) for i in idx).strip()


def detect_retakes(words: list[dict], sim_thr: float = 0.74, lookahead_s: float = 30.0) -> list[dict]:
    """A phrase that is (mostly) repeated by one of the next phrases is a failed take."""
    phrases = _phrases(words)
    removals = []
    for pi, ph in enumerate(phrases):
        a = _text(words, ph)
        if len(a.split()) < 2:
            continue
        t_end = words[ph[-1]]["e"]
        for qj in range(pi + 1, min(len(phrases), pi + 5)):
            q = phrases[qj]
            if words[q[0]]["s"] - t_end > lookahead_s:
                break
            b_full = _text(words, q)
            # compare with the beginning of the later phrase (restarts begin the same way)
            b = " ".join(b_full.split()[: max(len(a.split()) + 2, 3)])
            sim = SequenceMatcher(None, a, b).ratio()
            prefix = b_full.startswith(a) and len(a) >= 6
            if sim >= sim_thr or prefix:
                # remove this phrase and anything between it and the repeat
                s = words[ph[0]]["s"]
                e = words[q[0]]["s"]
                removals.append({"s": s, "e": e, "reason": "retake",
                                 "text": " ".join(words[i]["w"] for i in ph)})
                break
    return removals


def detect_stutters(words: list[dict]) -> list[dict]:
    out = []
    for i in range(len(words) - 1):
        a, b = compare_key(words[i]["w"]), compare_key(words[i + 1]["w"])
        if a and a == b and len(a) >= 2 and words[i + 1]["s"] - words[i]["e"] < 0.6:
            out.append({"s": words[i]["s"], "e": words[i + 1]["s"], "reason": "stutter", "text": words[i]["w"]})
        elif a and len(a) >= 2 and b.startswith(a) and len(b) > len(a) + 1 and words[i]["e"] - words[i]["s"] < 0.35 \
                and words[i + 1]["s"] - words[i]["e"] < 0.4:
            out.append({"s": words[i]["s"], "e": words[i + 1]["s"], "reason": "stutter", "text": words[i]["w"]})
    return out


def detect_fillers(words: list[dict], lang: str) -> list[dict]:
    out = []
    for i, w in enumerate(words):
        if is_filler(w["w"], lang):
            prev_e = words[i - 1]["e"] if i else w["s"] - 0.2
            nxt_s = words[i + 1]["s"] if i + 1 < len(words) else w["e"] + 0.2
            s = max(prev_e, w["s"] - 0.04)
            e = min(nxt_s, w["e"] + 0.04)
            out.append({"s": s, "e": e, "reason": "filler", "text": w["w"]})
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
        # offset: walk right while energy stays above threshold
        b_ = int(e / hop)
        hi = min(int(min(next_s, e + search) / hop), n - 1)
        k = min(max(b_, 0), n - 1)
        while k < hi and env_db[k] > thr:
            k += 1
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
        removals += detect_fillers(words, lang)
    if cfg.get("remove_stutters", True):
        removals += detect_stutters(words)
    if cfg.get("remove_retakes", True):
        removals += detect_retakes(words, cfg.get("retake_sim", 0.74))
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
