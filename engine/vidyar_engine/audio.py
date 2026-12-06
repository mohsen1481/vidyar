"""Audio analysis: loading, envelopes, voice activity detection, quality scoring, enhancement."""
from __future__ import annotations

import logging
import os
import subprocess
from pathlib import Path

import numpy as np
import soundfile as sf

from .config import assets_dir
from .ffmpeg_utils import ffmpeg_path, popen_kwargs, run_ffmpeg

log = logging.getLogger("vidyar.audio")


def load_wav(path: Path | str) -> tuple[np.ndarray, int]:
    x, sr = sf.read(str(path), dtype="float32", always_2d=False)
    if x.ndim > 1:
        x = x.mean(axis=1)
    return x, sr


def rms_db(x: np.ndarray, sr: int, hop: float = 0.01) -> np.ndarray:
    """RMS energy in dBFS per hop (10 ms default)."""
    n = max(1, int(sr * hop))
    frames = len(x) // n
    if frames == 0:
        return np.array([-100.0])
    y = x[: frames * n].reshape(frames, n)
    rms = np.sqrt(np.mean(y.astype(np.float64) ** 2, axis=1) + 1e-12)
    return 20 * np.log10(rms + 1e-9)


# ---------------------------------------------------------------- VAD

class SileroVAD:
    """Silero VAD v5 via onnxruntime (16 kHz, 512-sample windows)."""

    def __init__(self) -> None:
        import onnxruntime as ort

        path = assets_dir() / "models" / "silero_vad.onnx"
        opts = ort.SessionOptions()
        opts.inter_op_num_threads = 1
        opts.intra_op_num_threads = 1
        self.sess = ort.InferenceSession(str(path), sess_options=opts, providers=["CPUExecutionProvider"])
        self.inputs = {i.name for i in self.sess.get_inputs()}

    def probs(self, x: np.ndarray, progress=None) -> np.ndarray:
        win, ctx = 512, 64
        state = np.zeros((2, 1, 128), dtype=np.float32)
        context = np.zeros((1, ctx), dtype=np.float32)
        sr = np.array(16000, dtype=np.int64)
        n = len(x) // win
        out = np.zeros(n, dtype=np.float32)
        for i in range(n):
            chunk = x[i * win:(i + 1) * win][None, :].astype(np.float32)
            inp = np.concatenate([context, chunk], axis=1)
            o, state = self.sess.run(None, {"input": inp, "state": state, "sr": sr})
            out[i] = float(o.reshape(-1)[0])
            context = inp[:, -ctx:]
            if progress is not None and i % 3000 == 0:
                progress.update(i / max(1, n), "تشخیص گفتار")
        return out  # one value per 32 ms


def _regions_from_mask(mask: np.ndarray, step: float, min_speech: float, min_silence: float) -> list[tuple[float, float]]:
    regions: list[list[float]] = []
    start = None
    for i, v in enumerate(mask):
        if v and start is None:
            start = i
        elif not v and start is not None:
            regions.append([start * step, i * step])
            start = None
    if start is not None:
        regions.append([start * step, len(mask) * step])
    merged: list[list[float]] = []
    for r in regions:
        if merged and r[0] - merged[-1][1] < min_silence:
            merged[-1][1] = r[1]
        else:
            merged.append(r)
    return [(a, b) for a, b in merged if b - a >= min_speech]


def speech_regions(x16k: np.ndarray, progress=None, threshold: float = 0.5) -> tuple[list[tuple[float, float]], str]:
    """Return speech regions in seconds and the method used."""
    try:
        vad = SileroVAD()
        p = vad.probs(x16k, progress)
        # hysteresis
        mask = np.zeros_like(p, dtype=bool)
        on = False
        for i, v in enumerate(p):
            if not on and v >= threshold:
                on = True
            elif on and v < threshold - 0.15:
                on = False
            mask[i] = on
        return _regions_from_mask(mask, 512 / 16000, 0.12, 0.10), "silero"
    except Exception as e:  # noqa: BLE001
        log.warning("silero vad unavailable (%s); using energy VAD", e)
        return energy_regions(x16k, 16000), "energy"


def energy_regions(x: np.ndarray, sr: int) -> list[tuple[float, float]]:
    db = rms_db(x, sr, 0.02)
    noise = np.percentile(db, 10)
    speech = np.percentile(db, 90)
    thr = noise + max(6.0, (speech - noise) * 0.35)
    return _regions_from_mask(db > thr, 0.02, 0.12, 0.12)


# ---------------------------------------------------------------- quality

def quality(x: np.ndarray, sr: int, regions: list[tuple[float, float]] | None = None) -> dict:
    """Estimate recording quality. Higher score is better (0..100)."""
    if len(x) == 0:
        return {"score": 0}
    db = rms_db(x, sr, 0.02)
    if regions:
        mask = np.zeros(len(db), dtype=bool)
        for a, b in regions:
            mask[int(a / 0.02):int(b / 0.02)] = True
        sp = db[mask] if mask.any() else db
        ns = db[~mask] if (~mask).any() else db
    else:
        sp = db[db > np.percentile(db, 60)]
        ns = db[db < np.percentile(db, 20)]
    speech_level = float(np.median(sp))
    noise_floor = float(np.percentile(ns, 50))
    snr = speech_level - noise_floor
    clip = float(np.mean(np.abs(x) > 0.985))
    # bandwidth: spectral rolloff of loud frames (sampled)
    n = 2048
    idx = np.linspace(0, max(0, len(x) - n - 1), num=min(200, max(1, len(x) // n))).astype(int)
    spec = np.zeros(n // 2 + 1)
    for i in idx:
        seg = x[i:i + n]
        if len(seg) < n or np.sqrt(np.mean(seg ** 2)) < 1e-3:
            continue
        spec += np.abs(np.fft.rfft(seg * np.hanning(n)))
    rolloff = 0.0
    if spec.sum() > 0:
        c = np.cumsum(spec) / spec.sum()
        rolloff = float(np.searchsorted(c, 0.95) * sr / n)
    score = 0.0
    score += np.clip((snr - 10) / 35, 0, 1) * 55
    score += np.clip((rolloff - 3000) / 9000, 0, 1) * 25
    score += np.clip(1 - clip * 200, 0, 1) * 10
    score += np.clip((speech_level + 45) / 25, 0, 1) * 10
    return {"score": round(float(score), 1), "snr_db": round(snr, 1), "speech_db": round(speech_level, 1),
            "noise_db": round(noise_floor, 1), "clipping": round(clip * 100, 3), "bandwidth_hz": round(rolloff)}


# ---------------------------------------------------------------- measurement (ebur128 / astats)

def ebur128(path: Path | str, start: float = 0.0, duration: float = 0.0) -> dict:
    """Integrated loudness (LUFS), loudness range and true peak via FFmpeg's ebur128 filter."""
    import re
    cmd = [ffmpeg_path(), "-hide_banner", "-nostdin"]
    if start:
        cmd += ["-ss", f"{start:.3f}"]
    if duration:
        cmd += ["-t", f"{duration:.3f}"]
    cmd += ["-i", str(path), "-vn", "-af", "ebur128=peak=true", "-f", "null", "-"]
    r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", **popen_kwargs())
    txt = r.stderr[r.stderr.rfind("Summary:"):] if "Summary:" in r.stderr else r.stderr
    def grab(rx):
        m = re.search(rx, txt)
        if not m or "inf" in m.group(1):
            return None
        return float(m.group(1))
    return {"I": grab(r"I:\s+(-?[\d.]+|-inf) LUFS"), "LRA": grab(r"LRA:\s+(-?[\d.]+) LU"), "TP": grab(r"Peak:\s+(-?[\d.]+) dBFS")}


def astats(path: Path | str) -> dict:
    """Peak / RMS levels and clipping indicators via FFmpeg's astats filter."""
    import re
    r = subprocess.run([ffmpeg_path(), "-hide_banner", "-nostdin", "-i", str(path), "-vn", "-af",
                        "astats=measure_perchannel=none", "-f", "null", "-"],
                       capture_output=True, text=True, encoding="utf-8", errors="replace", **popen_kwargs())
    txt = r.stderr[r.stderr.rfind("Overall"):] if "Overall" in r.stderr else r.stderr
    out = {}
    for key, name in (("Peak level dB", "peak_db"), ("RMS level dB", "rms_db"), ("Noise floor dB", "noise_db"),
                      ("Flat factor", "flat_factor"), ("Peak count", "peak_count")):
        m = re.search(re.escape(key) + r":\s+(-?[\d.]+|-inf)", txt)
        if m:
            v = m.group(1)
            out[name] = -120.0 if v == "-inf" else float(v)
    return out


def measure_loudness(path: Path) -> dict:
    r = subprocess.run([ffmpeg_path(), "-hide_banner", "-nostdin", "-i", str(path), "-af",
                        "loudnorm=I=-14:TP=-1.5:LRA=11:print_format=json", "-f", "null", "-"],
                       capture_output=True, text=True, encoding="utf-8", errors="replace", **popen_kwargs())
    txt = r.stderr
    import json
    s = txt.rfind("{")
    e = txt.rfind("}")
    try:
        return json.loads(txt[s:e + 1])
    except Exception:
        return {}


# ---------------------------------------------------------------- voice chain
# highpass -> afftdn -> acompressor -> loudnorm (2-pass) -> alimiter

DENOISE = {"off": None, "light": -20, "normal": -25, "strong": -32}


def voice_filters(settings: dict) -> list[str]:
    f = [f"highpass=f={int(settings.get('highpass_hz', 80))}"]
    nf = DENOISE.get(str(settings.get("denoise", "normal")), -25)
    if nf is not None:
        f.append(f"afftdn=nf={nf}:tn=1")
    f.append("acompressor=threshold=-20dB:ratio=3:attack=10:release=150:makeup=2")
    return f


def enhance_voice(src: Path, dst: Path, settings: dict, progress=None, duration: float = 0.0) -> Path:
    """Clean a voice track and normalise it to the target loudness (wav in, 48 kHz wav out)."""
    target = float(settings.get("target_lufs", -14))
    tmp = dst.parent / "pre_loud.wav"
    run_ffmpeg(["-i", str(src), "-af", ",".join(voice_filters(settings)), "-ar", "48000", "-c:a", "pcm_s16le", str(tmp)],
               progress.sub(0.0, 0.5) if progress else None, duration, "بهبود صدا")
    chain = []
    if settings.get("loudnorm", True):
        m = measure_loudness(tmp)
        if m.get("input_i") and m["input_i"] not in ("-inf", "inf"):
            chain.append(f"loudnorm=I={target}:TP=-1.5:LRA=11:measured_I={m['input_i']}:measured_TP={m['input_tp']}:"
                         f"measured_LRA={m['input_lra']}:measured_thresh={m['input_thresh']}:offset={m.get('target_offset', 0)}:linear=true")
        else:
            chain.append(f"loudnorm=I={target}:TP=-1.5:LRA=11")
    chain.append("alimiter=limit=0.89:level=disabled")
    run_ffmpeg(["-i", str(tmp), "-af", ",".join(chain), "-ar", "48000", "-c:a", "pcm_s16le", str(dst)],
               progress.sub(0.5, 1.0) if progress else None, duration, "یکسان‌سازی بلندی صدا")
    tmp.unlink(missing_ok=True)
    return dst


def final_mix(voice: Path, dst: Path, duration: float, music: str | None = None, music_gap_lu: float = 24.0,
              voice_lufs: float = -14.0, sfx: list[tuple[str, float, float]] | None = None, progress=None) -> Path:
    """Voice + very low looped music (gap_lu below voice) + positioned SFX (adelay) -> amix -> alimiter."""
    inputs = ["-i", str(voice)]
    chains, labels = [], ["[0:a]"]
    n = 1
    if music and Path(music).exists():
        mi = ebur128(music, 0, 120).get("I")
        gain = (voice_lufs - music_gap_lu) - (mi if mi is not None else -16.0)
        fade_out = max(0.0, duration - 3)
        inputs += ["-stream_loop", "-1", "-i", str(music)]
        chains.append(f"[{n}:a]aresample=48000,atrim=0:{duration:.3f},volume={gain:.2f}dB,afade=t=in:d=1.5,"
                      f"afade=t=out:st={fade_out:.3f}:d=3[m{n}]")
        labels.append(f"[m{n}]")
        n += 1
    for path, at, vol_db in sfx or []:
        if not Path(path).exists():
            continue
        inputs += ["-i", str(path)]
        ms = int(max(0, at) * 1000)
        chains.append(f"[{n}:a]aresample=48000,volume={vol_db:.1f}dB,adelay={ms}|{ms},apad[s{n}]")
        labels.append(f"[s{n}]")
        n += 1
    if len(labels) == 1:
        run_ffmpeg(["-i", str(voice), "-af", "alimiter=limit=0.89:level=disabled", "-c:a", "pcm_s16le", str(dst)])
        return dst
    graph = ";".join(chains + ["".join(labels) + f"amix=inputs={len(labels)}:duration=first:normalize=0,"
                                                  f"alimiter=limit=0.89:level=disabled[out]"])
    run_ffmpeg(inputs + ["-filter_complex", graph, "-map", "[out]", "-ar", "48000", "-c:a", "pcm_s16le",
                         "-t", f"{duration:.3f}", str(dst)], progress, duration, "میکس صدا و موسیقی")
    return dst


def synth_pop(path: Path, sr: int = 48000) -> Path:
    """A very short, soft 'pop' for highlights appearing (deliberately not a whoosh)."""
    if path.exists():
        return path
    t = np.arange(int(sr * 0.12)) / sr
    f = 900 * np.exp(-t * 30) + 380
    x = np.sin(2 * np.pi * np.cumsum(f) / sr) * np.exp(-t * 45) * np.minimum(1, t / 0.002)
    sf.write(str(path), (x * 0.45).astype(np.float32), sr)
    return path


def synth_bell(path: Path, sr: int = 48000) -> Path:
    """A soft notification 'ding' used when the user has not provided a bell sound."""
    t = np.arange(int(sr * 1.6)) / sr
    env = np.exp(-t * 3.2) * np.minimum(1, t / 0.004)
    x = sum(a * np.sin(2 * np.pi * f * t) for f, a in ((1318.5, 0.6), (2637, 0.25), (3951, 0.12), (1760, 0.18)))
    sf.write(str(path), (x * env * 0.5).astype(np.float32), sr)
    return path


def assemble(src_wav: Path, ranges: list[tuple[float, float]], dst: Path, time_map=None, fade_ms: float = 6.0,
             progress=None, xfade_ms: float = 25.0) -> Path:
    """Concatenate ranges (master seconds) of a wav into dst, sample-accurate.

    Joins use a short equal-power crossfade: the tail of each kept piece (audio just after its end) fades out
    while the next piece fades in, over the first xfade_ms of the next piece. The output length is exactly the
    sum of the ranges, so picture and sound stay in sync; there is no dip to silence and no click.
    time_map: optional callable master_t -> source_t (sync offset/drift for the face-cam audio).
    """
    info = sf.info(str(src_wav))
    sr, ch = info.samplerate, info.channels
    xf = max(1, int(sr * xfade_ms / 1000))
    th = np.linspace(0, np.pi / 2, xf)
    fin_r, fout_r = np.sin(th) ** 2, np.cos(th) ** 2
    edge = max(1, int(sr * fade_ms / 1000))
    total = len(ranges)

    def read(fin, start: int, n: int) -> np.ndarray:
        buf = np.zeros((n, ch), dtype=np.float32)
        if n <= 0 or start >= info.frames:
            return buf
        s0 = max(0, start)
        fin.seek(s0)
        data = fin.read(n - (s0 - start), dtype="float32", always_2d=True)
        buf[s0 - start:s0 - start + len(data)] = data
        return buf

    with sf.SoundFile(str(src_wav)) as fin, sf.SoundFile(str(dst), "w", samplerate=sr, channels=ch, subtype="PCM_16") as fout:
        tail = None
        for i, (a, b) in enumerate(ranges):
            n_out = int(round(b * sr)) - int(round(a * sr))
            start = int(round((time_map(a) if time_map else a) * sr))
            buf = read(fin, start, n_out)
            if i == 0 and n_out > edge:
                buf[:edge] *= np.linspace(0, 1, edge)[:, None]
            if tail is not None and n_out > xf:
                buf[:xf] = buf[:xf] * fin_r[:, None] + tail * fout_r[:, None]
            # tail = audio that follows this piece in the source, used to crossfade into the next piece
            tail = read(fin, start + n_out, xf)
            if i == total - 1 and n_out > edge:
                buf[-edge:] *= np.linspace(1, 0, edge)[:, None]
            fout.write(buf)
            if progress is not None and i % 20 == 0:
                progress.update(i / max(1, total), "چیدن صدا")
    return dst


def wav_duration(path: Path) -> float:
    try:
        i = sf.info(str(path))
        return i.frames / i.samplerate
    except Exception:
        return 0.0


def safe_unlink(*paths: Path) -> None:
    for p in paths:
        try:
            os.unlink(p)
        except OSError:
            pass
