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
