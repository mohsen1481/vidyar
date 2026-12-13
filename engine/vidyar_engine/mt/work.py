"""Files of one project for the mohtips method: sources, work dir and the extracted audio (paths.py)."""
from __future__ import annotations

import subprocess
from pathlib import Path

from .. import project
from ..ffmpeg_utils import ffmpeg_path, popen_kwargs
from ..jobs import UserError

FACE_VF = "scale=1920:1080:force_original_aspect_ratio=increase,crop=1920:1080"


def wd(p: dict) -> Path:
    d = project.cache_dir(p["id"]) / "mt"
    d.mkdir(parents=True, exist_ok=True)
    return d


def screen_src(p: dict) -> dict:
    return project.master(p)


def face_src(p: dict) -> dict | None:
    m = project.master(p)
    return project.role_source(p, "face") or next((s for s in p["sources"] if s["id"] != m["id"]), None)


def need_face(p: dict) -> dict:
    f = face_src(p)
    if not f:
        raise UserError("برای این روش ادیت دو فایل لازم است: اسکرین‌رکورد و فایل دوربین (صورت).")
    return f


def run(cmd: list[str], job=None) -> subprocess.CompletedProcess:
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, **popen_kwargs())
    if job is not None and hasattr(job, "register_proc"):
        job.register_proc(proc)
    out, err = proc.communicate()
    return subprocess.CompletedProcess(cmd, proc.returncode, out, err)


def wav(src: str, out: Path, sr: int, job=None) -> Path:
    """Mono wav of a source (16 kHz for analysis, 48 kHz for the voice track)."""
    if out.exists() and out.stat().st_size > 1000:
        return out
    tmp = out.with_suffix(".part.wav")
    r = run([ffmpeg_path(), "-v", "error", "-y", "-i", src, "-vn", "-ac", "1", "-ar", str(sr), "-c:a", "pcm_s16le", str(tmp)], job)
    if r.returncode != 0 or not tmp.exists():
        raise UserError("استخراج صدا ممکن نشد: " + r.stderr.decode(errors="replace")[-300:])
    tmp.replace(out)
    return out


def a16(p: dict, job=None) -> Path:
    return wav(screen_src(p)["path"], wd(p) / "A16k.wav", 16000, job)


def a48(p: dict, job=None) -> Path:
    return wav(screen_src(p)["path"], wd(p) / "A48k.wav", 48000, job)


def b16(p: dict, job=None) -> Path | None:
    f = face_src(p)
    if not f or not f["probe"].get("has_audio"):
        return None
    return wav(f["path"], wd(p) / "B16k.wav", 16000, job)


def read_wav(path: Path):
    import wave

    import numpy as np
    w = wave.open(str(path))
    a = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16)
    return a, w.getframerate()


# ------------------------------------------------------------------ audio / video start offsets

def aoff(src: dict) -> float:
    """audio start - video start inside the file (s). Small values are noise."""
    v = float((src.get("probe") or {}).get("av_offset") or 0.0)
    return v if abs(v) >= 0.015 else 0.0


def vpos(audio_t: float, off: float) -> float:
    """Decoder position (-ss) of the video frame shown at audio time audio_t (wav sample 0 = audio start)."""
    return audio_t + max(0.0, off)


# ------------------------------------------------------------------ preview proxies (light H.264, time = audio time)

def proxy_path(p: dict, which: str) -> Path:
    return wd(p) / f"proxy_{which}.mp4"


def proxies_ready(p: dict) -> dict:
    out = {}
    for which in ("screen", "face"):
        f = proxy_path(p, which)
        out[which] = str(f) if f.exists() and f.stat().st_size > 1000 else None
    return out


def make_proxy(p: dict, which: str, job=None) -> Path | None:
    from ..ffmpeg_utils import working_encoder
    src = screen_src(p) if which == "screen" else face_src(p)
    if not src or not (src.get("probe") or {}).get("has_video"):
        return None
    out = proxy_path(p, which)
    if out.exists() and out.stat().st_size > 1000:
        return out
    off = aoff(src)
    vf = "setpts=PTS-STARTPTS"
    if off < 0:     # audio starts first: hold the first frame so proxy time == audio time
        vf += f",tpad=start_duration={-off:.3f}:start_mode=clone"
    vf += ",fps=30,scale=-2:540:flags=bilinear,format=yuv420p"
    enc = working_encoder("auto")
    venc = (["-c:v", "h264_nvenc", "-preset", "p1", "-cq", "30", "-g", "15"] if enc == "h264_nvenc" else
            ["-c:v", "libx264", "-preset", "veryfast", "-crf", "28", "-g", "15", "-threads", "2"])
    cmd = [ffmpeg_path(), "-v", "error", "-y", "-ss", f"{max(0.0, off):.3f}", "-i", src["path"]]
    has_a = which == "screen" and (src.get("probe") or {}).get("has_audio")
    if has_a:
        cmd += ["-i", src["path"], "-map", "0:v:0", "-map", "1:a:0", "-af", "asetpts=PTS-STARTPTS", "-c:a", "aac", "-b:a", "128k"]
    else:
        cmd += ["-map", "0:v:0", "-an"]
    tmp = out.with_suffix(".part.mp4")
    cmd += ["-vf", vf, *venc, "-movflags", "+faststart", str(tmp)]
    if job is not None:
        job.update(None, "ساخت نسخه‌ی سبک پیش‌نمایش" + (" (اسکرین)" if which == "screen" else " (دوربین)"))
    r = run(cmd, job)
    if r.returncode != 0 and enc == "h264_nvenc":   # NVENC failed: CPU
        cmd = [c for c in cmd]
        i = cmd.index("h264_nvenc")
        cmd[i - 1:i + 7] = ["-c:v", "libx264", "-preset", "veryfast", "-crf", "28", "-g", "15"]
        r = run(cmd, job)
    if r.returncode != 0 or not tmp.exists():
        return None
    tmp.replace(out)
    return out
