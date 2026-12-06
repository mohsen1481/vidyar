"""Speech-to-text with word timestamps: local faster-whisper or cloud APIs."""
from __future__ import annotations

import logging
import math
import os
import time
from pathlib import Path

import requests

from . import catalog, config, deps, hardware
from .ffmpeg_utils import run_ffmpeg
from .jobs import UserError
from .persian import normalize
from .secrets_store import get_secret

log = logging.getLogger("vidyar.stt")

# word: {"w": text, "s": start, "e": end, "p": probability}


def _finish(words: list[dict], language: str, engine: str) -> dict:
    words = [w for w in words if w.get("w", "").strip()]
    words.sort(key=lambda w: w["s"])
    for w in words:
        w["w"] = w["w"].strip()
        w["s"] = round(float(w["s"]), 3)
        w["e"] = round(max(float(w["e"]), w["s"] + 0.02), 3)
        w.setdefault("p", 1.0)
    return {"language": language, "engine": engine, "words": words, "created": time.time()}


# ---------------------------------------------------------------- local

_model_cache: dict = {}


def _local_model(model_id: str, device: str):
    key = (model_id, device)
    if key in _model_cache:
        return _model_cache[key]
    deps.setup_cuda_paths()
    from faster_whisper import WhisperModel  # heavy import

    path = deps.whisper_model_dir(model_id)
    if not deps.whisper_installed(model_id):
        raise UserError(f"مدل {model_id} دانلود نشده است. از بخش «مدل‌ها» آن را دانلود کنید.")
    hw = hardware.detect()
    if device == "auto":
        device = "cuda" if hw.get("cuda") and deps.cuda_libs_installed() or (hw.get("cuda") and not config.IS_WIN) else "cpu"
    compute = "float16" if device == "cuda" else "int8"
    try:
        m = WhisperModel(str(path), device=device, compute_type=compute,
                         cpu_threads=max(1, (hw.get("threads") or 4) - 1))
    except Exception as e:  # noqa: BLE001
        if device == "cuda":
            log.warning("CUDA load failed (%s), falling back to CPU", e)
            m = WhisperModel(str(path), device="cpu", compute_type="int8", cpu_threads=max(1, (hw.get("threads") or 4) - 1))
            device = "cpu"
        else:
            raise
    _model_cache.clear()
    _model_cache[key] = (m, device)
    return m, device


def default_model() -> str:
    from . import hardware
    return config.get("transcription.local_model") or catalog.recommended_whisper(hardware.detect())


def transcribe_local(wav16k: Path, duration: float, progress=None, language: str = "fa", model_id: str = "",
                     vocabulary: str = "", device: str = "auto") -> dict:
    model_id = model_id or catalog.recommended_whisper(hardware.detect())
    if progress:
        progress.update(0.01, "بارگذاری مدل تبدیل گفتار به متن")
    model, used = _local_model(model_id, device)
    lang = None if language in ("auto", "") else language
    vocab = None
    if vocabulary.strip():
        vocab = "، ".join(t.strip() for t in vocabulary.replace("،", ",").split(",") if t.strip())
    # A verbatim-style prompt makes Whisper keep hesitations and restarts ("اِ…", repeated words) instead of
    # silently cleaning them up - those are exactly what we must cut.
    verbatim = {"fa": "خب، اِ… اوم… یعنی، اِم… من، من می‌خوام… می‌خوام بگم که…",
                "en": "Um, so, uh… I, I mean… the, the thing is…"}.get(language or "", "")
    prompt = " ".join(x for x in (verbatim, vocab) if x) or None
    import numpy as np
    import soundfile as sf
    from .audio import speech_regions
    x, sr = sf.read(str(wav16k), dtype="float32")
    if x.ndim > 1:
        x = x.mean(axis=1)
    # Long-form decoding can silently drop a whole 30 s window. Transcribe speech in independent chunks
    # (cut at pauses, <= 24 s) and re-transcribe any stretch of speech that still produced no words.
    regs, _ = speech_regions(x)
    chunks = _chunks(regs, len(x) / sr)
    kw = dict(language=lang, word_timestamps=True, vad_filter=False, initial_prompt=prompt, condition_on_previous_text=False,
              beam_size=5, hotwords=vocab)
    words: list[dict] = []
    det_lang = None
    for k, (a, b) in enumerate(chunks):
        seg = x[int(a * sr): int(b * sr)]
        segments, info = model.transcribe(seg, **kw)
        det_lang = det_lang or info.language
        for sg in segments:
            for w in sg.words or []:
                if w.end - w.start > 0 and w.start < (b - a) + 0.05:
                    words.append({"w": w.word, "s": a + w.start, "e": a + w.end, "p": round(w.probability, 3)})
        if progress:
            progress.update(min(0.95, b / max(1.0, duration)), f"متن‌نویسی ({used.upper()}) {int(b // 60)}:{int(b % 60):02d}")
    # recovery: speech with no words (dropped by the decoder)
    words.sort(key=lambda w: w["s"])
    for a, b in regs:
        if b - a < 0.6 or any(w["e"] > a + 0.05 and w["s"] < b - 0.05 for w in words):
            continue
        pa, pb = max(0.0, a - 0.3), min(len(x) / sr, b + 0.3)
        segments, _ = model.transcribe(x[int(pa * sr): int(pb * sr)], **kw)
        for sg in segments:
            for w in sg.words or []:
                words.append({"w": w.word, "s": pa + w.start, "e": pa + w.end, "p": round(w.probability, 3), "recovered": True})
    words.sort(key=lambda w: w["s"])
    info_lang = det_lang or language
    return _finish(words, info_lang, f"local:{model_id}:{used}")


def _chunks(regs: list[tuple[float, float]], total: float, max_len: float = 24.0) -> list[tuple[float, float]]:
    """Group speech regions into chunks <= max_len seconds, cut in the middle of pauses."""
    if not regs:
        return [(0.0, total)] if total > 0 else []
    out, a, last = [], max(0.0, regs[0][0] - 0.3), regs[0][1]
    for s, e in regs[1:]:
        if e - a > max_len:
            mid = (last + s) / 2
            out.append((a, mid))
            a = mid
        last = e
    out.append((a, min(total, last + 0.4)))
    fixed = []
    for s, e in out:  # a single region longer than max_len: split evenly
        n = int((e - s) // 29) + 1
        step = (e - s) / n
        fixed += [(s + k * step, s + (k + 1) * step) for k in range(n)]
    return fixed



# ---------------------------------------------------------------- API

def _compressed(wav: Path, out_dir: Path, chunk_s: float, duration: float) -> list[tuple[Path, float]]:
    """Encode to small mono mp3 chunks (APIs have ~25 MB limits)."""
    out_dir.mkdir(parents=True, exist_ok=True)
    chunks = []
    n = max(1, math.ceil(duration / chunk_s))
    for i in range(n):
        start = i * chunk_s
        p = out_dir / f"chunk_{i:03d}.mp3"
        if not p.exists():
            run_ffmpeg(["-ss", f"{start:.3f}", "-t", f"{chunk_s + 1:.3f}", "-i", str(wav), "-ac", "1", "-ar", "16000",
                        "-c:a", "libmp3lame", "-b:a", "48k", str(p)])
        chunks.append((p, start))
    return chunks


def _require_key(name: str) -> str:
    if config.get("local_only"):
        raise UserError("حالت «فقط لوکال» فعال است؛ استفاده از API غیرفعال است.")
    k = get_secret(name)
    if not k:
        raise UserError(f"کلید API برای {name} وارد نشده است. از «تنظیمات › کلیدهای API» وارد کنید.")
    return k


def _openai_like(chunk: Path, base: str, key: str, model: str, language: str, prompt: str) -> list[dict]:
    data = [("model", model), ("response_format", "verbose_json"), ("timestamp_granularities[]", "word"),
            ("timestamp_granularities[]", "segment")]
    if language not in ("auto", ""):
        data.append(("language", language))
    if prompt:
        data.append(("prompt", prompt))
    with open(chunk, "rb") as f:
        r = requests.post(f"{base}/audio/transcriptions", headers={"Authorization": f"Bearer {key}"},
                          files={"file": (chunk.name, f, "audio/mpeg")}, data=data, timeout=600)
    if not r.ok:
        raise UserError(f"خطای سرویس تبدیل گفتار: {r.status_code} {r.text[:300]}")
    j = r.json()
    words = [{"w": w["word"], "s": w["start"], "e": w["end"]} for w in j.get("words", [])]
    if not words:  # some models only return segments
        for s in j.get("segments", []):
            toks = s["text"].split()
            if not toks:
                continue
            step = (s["end"] - s["start"]) / len(toks)
            words += [{"w": t, "s": s["start"] + i * step, "e": s["start"] + (i + 1) * step, "p": 0.5} for i, t in enumerate(toks)]
    return words


def _elevenlabs(chunk: Path, key: str, model: str, language: str) -> list[dict]:
    data = {"model_id": model or "scribe_v1", "timestamps_granularity": "word", "tag_audio_events": "false"}
    if language not in ("auto", ""):
        data["language_code"] = language
    with open(chunk, "rb") as f:
        r = requests.post("https://api.elevenlabs.io/v1/speech-to-text", headers={"xi-api-key": key},
                          files={"file": (chunk.name, f, "audio/mpeg")}, data=data, timeout=900)
    if not r.ok:
        raise UserError(f"خطای ElevenLabs: {r.status_code} {r.text[:300]}")
    return [{"w": w["text"], "s": w["start"], "e": w["end"]} for w in r.json().get("words", []) if w.get("type", "word") == "word"]


def _deepgram(chunk: Path, key: str, model: str, language: str) -> list[dict]:
    params = {"model": model or "nova-3", "smart_format": "true", "punctuate": "true"}
    if language in ("auto", ""):
        params["detect_language"] = "true"
    else:
        params["language"] = language
    with open(chunk, "rb") as f:
        r = requests.post("https://api.deepgram.com/v1/listen", params=params,
                          headers={"Authorization": f"Token {key}", "Content-Type": "audio/mpeg"}, data=f, timeout=900)
    if not r.ok:
        raise UserError(f"خطای Deepgram: {r.status_code} {r.text[:300]}")
    alt = r.json()["results"]["channels"][0]["alternatives"][0]
    return [{"w": w.get("punctuated_word") or w["word"], "s": w["start"], "e": w["end"], "p": w.get("confidence", 1)} for w in alt.get("words", [])]


def _assemblyai(chunk: Path, key: str, model: str, language: str, progress=None) -> list[dict]:
    h = {"authorization": key}
    with open(chunk, "rb") as f:
        up = requests.post("https://api.assemblyai.com/v2/upload", headers=h, data=f, timeout=900)
    if not up.ok:
        raise UserError(f"خطای AssemblyAI: {up.status_code}")
    body = {"audio_url": up.json()["upload_url"], "speech_model": model or "universal"}
    if language in ("auto", ""):
        body["language_detection"] = True
    else:
        body["language_code"] = language
    tr = requests.post("https://api.assemblyai.com/v2/transcript", headers=h, json=body, timeout=60).json()
    tid = tr["id"]
    while True:
        time.sleep(3)
        if progress:
            progress.check()
        j = requests.get(f"https://api.assemblyai.com/v2/transcript/{tid}", headers=h, timeout=60).json()
        if j["status"] == "completed":
            return [{"w": w["text"], "s": w["start"] / 1000, "e": w["end"] / 1000, "p": w.get("confidence", 1)} for w in j.get("words", [])]
        if j["status"] == "error":
            raise UserError(f"خطای AssemblyAI: {j.get('error')}")


def transcribe_api(wav16k: Path, duration: float, work_dir: Path, progress=None, provider: str = "openai",
                   model: str = "", language: str = "fa", vocabulary: str = "") -> dict:
    prov = catalog.STT_PROVIDERS.get(provider)
    if not prov:
        raise UserError("سرویس ناشناخته")
    key = _require_key(prov["key"])
    model = model or prov["models"][0]
    chunk_s = 1200.0 if provider in ("openai", "groq") else 3600.0
    if progress:
        progress.update(0.02, "آماده‌سازی فایل صوتی برای ارسال")
    chunks = _compressed(wav16k, work_dir / f"api_{provider}", chunk_s, duration)
    words: list[dict] = []
    prompt = vocabulary.strip()
    for i, (chunk, start) in enumerate(chunks):
        if progress:
            progress.update(0.05 + 0.9 * i / len(chunks), f"ارسال به {prov['name']} ({i + 1}/{len(chunks)})")
        if provider == "openai":
            ws = _openai_like(chunk, "https://api.openai.com/v1", key, model, language, prompt)
        elif provider == "groq":
            ws = _openai_like(chunk, "https://api.groq.com/openai/v1", key, model, language, prompt)
        elif provider == "elevenlabs":
            ws = _elevenlabs(chunk, key, model, language)
        elif provider == "deepgram":
            ws = _deepgram(chunk, key, model, language)
        else:
            ws = _assemblyai(chunk, key, model, language, progress)
        end_limit = start + chunk_s
        for w in ws:
            w["s"] += start
            w["e"] += start
            if w["s"] < end_limit or i == len(chunks) - 1:
                words.append(w)
    return _finish(words, language, f"api:{provider}:{model}")


def transcribe(wav16k: Path, duration: float, work_dir: Path, progress=None, opts: dict | None = None) -> dict:
    s = config.load_settings()["transcription"]
    s.update(opts or {})
    if s.get("engine") == "api":
        res = transcribe_api(wav16k, duration, work_dir, progress, s.get("api_provider", "openai"), s.get("api_model", ""),
                             s.get("language", "fa"), s.get("vocabulary", ""))
    else:
        res = transcribe_local(wav16k, duration, progress, s.get("language", "fa"), s.get("local_model", ""),
                               s.get("vocabulary", ""), s.get("device", "auto"))
    for w in res["words"]:
        w["w"] = normalize(w["w"], fix_zwnj=False)
    return res


def estimate_cost(duration_s: float, provider: str) -> float:
    prices = config.get("pricing.transcription_per_min", {}) or {}
    return round(duration_s / 60 * float(prices.get(provider, 0.006)), 4)


def remove_env_noise() -> None:
    os.environ.setdefault("KMP_DUPLICATE_LIB_OK", "TRUE")
