"""FFmpeg discovery and helpers."""
from __future__ import annotations

import json
import logging
import os
import re
import shutil
import subprocess
from functools import lru_cache
from pathlib import Path

from .config import IS_WIN, deps_dir
from .jobs import UserError

log = logging.getLogger("vidyar.ffmpeg")

NO_WINDOW = 0x08000000 if IS_WIN else 0


def popen_kwargs() -> dict:
    kw: dict = {}
    if IS_WIN:
        kw["creationflags"] = NO_WINDOW
    return kw


def _exe(name: str) -> str:
    return name + (".exe" if IS_WIN else "")


def find_tool(name: str) -> str | None:
    local = deps_dir() / "ffmpeg" / "bin" / _exe(name)
    if local.exists():
        return str(local)
    local2 = deps_dir() / "ffmpeg" / _exe(name)
    if local2.exists():
        return str(local2)
    found = shutil.which(name)
    return found


def ffmpeg_path() -> str:
    p = find_tool("ffmpeg")
    if not p:
        raise UserError("FFmpeg نصب نیست. از بخش «تنظیمات › ابزارها و مدل‌ها» آن را نصب کنید.")
    return p


def ffprobe_path() -> str:
    p = find_tool("ffprobe")
    if not p:
        raise UserError("FFprobe پیدا نشد. FFmpeg را از بخش تنظیمات نصب کنید.")
    return p


def reset_cache() -> None:
    ffmpeg_info.cache_clear()
    available_encoders.cache_clear()
    working_encoder.cache_clear()


@lru_cache(maxsize=1)
def ffmpeg_info() -> dict:
    p = find_tool("ffmpeg")
    if not p:
        return {"installed": False}
    try:
        out = subprocess.run([p, "-hide_banner", "-version"], capture_output=True, text=True, timeout=20, **popen_kwargs()).stdout
    except Exception as e:  # noqa: BLE001
        return {"installed": False, "error": str(e)}
    m = re.search(r"ffmpeg version (\S+)", out)
    ver = m.group(1) if m else "?"
    mm = re.match(r"n?(\d+)\.(\d+)", ver)
    major = int(mm.group(1)) if mm else 7  # git builds: assume modern
    return {
        "installed": True, "path": p, "version": ver, "major": major,
        "libass": "--enable-libass" in out, "harfbuzz": "harfbuzz" in out,
    }


@lru_cache(maxsize=1)
def available_encoders() -> set[str]:
    p = find_tool("ffmpeg")
    if not p:
        return set()
    out = subprocess.run([p, "-hide_banner", "-encoders"], capture_output=True, text=True, timeout=20, **popen_kwargs()).stdout
    encs = set()
    for line in out.splitlines():
        parts = line.split()
        if len(parts) >= 2 and parts[0].startswith("V"):
            encs.add(parts[1])
    return encs


def _encoder_works(enc: str) -> bool:
    try:
        r = subprocess.run(
            [ffmpeg_path(), "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i", "color=black:s=256x144:d=0.2",
             "-c:v", enc, "-f", "null", "-"], capture_output=True, text=True, timeout=30, **popen_kwargs())
        return r.returncode == 0
    except Exception:
        return False


@lru_cache(maxsize=8)
def working_encoder(preference: str = "auto") -> str:
    encs = available_encoders()
    order = {
        "nvenc": ["h264_nvenc"], "videotoolbox": ["h264_videotoolbox"], "qsv": ["h264_qsv"],
        "amf": ["h264_amf"], "x264": ["libx264"],
    }.get(preference, ["h264_nvenc", "h264_videotoolbox", "h264_qsv", "h264_amf"])
    for enc in order:
        if enc in encs and _encoder_works(enc):
            return enc
    return "libx264" if "libx264" in encs else "mpeg4"


def encoder_args(enc: str, quality: str = "high", fps: float = 30) -> list[str]:
    hq = quality == "high"
    gop = str(max(1, int(round(fps * 2))))
    if enc == "h264_nvenc":
        return ["-c:v", enc, "-preset", "p5", "-tune", "hq", "-rc", "vbr", "-cq", "19" if hq else "23", "-b:v", "0",
                "-pix_fmt", "yuv420p", "-g", gop]
    if enc == "h264_videotoolbox":
        return ["-c:v", enc, "-q:v", "65" if hq else "55", "-pix_fmt", "yuv420p", "-g", gop]
    if enc == "h264_qsv":
        return ["-c:v", enc, "-global_quality", "20" if hq else "24", "-preset", "medium", "-g", gop]
    if enc == "h264_amf":
        return ["-c:v", enc, "-quality", "quality", "-rc", "cqp", "-qp_i", "19", "-qp_p", "21", "-pix_fmt", "yuv420p", "-g", gop]
    if enc == "libx264":
        return ["-c:v", enc, "-preset", "medium" if hq else "veryfast", "-crf", "19" if hq else "23",
                "-pix_fmt", "yuv420p", "-g", gop]
    return ["-c:v", enc, "-q:v", "3"]


def probe(path: str | Path) -> dict:
    path = str(path)
    if not os.path.exists(path):
        raise UserError(f"فایل پیدا نشد: {path}")
    r = subprocess.run([ffprobe_path(), "-v", "error", "-print_format", "json", "-show_format", "-show_streams", path],
                       capture_output=True, text=True, timeout=120, encoding="utf-8", errors="replace", **popen_kwargs())
    if r.returncode != 0:
        raise UserError(f"این فایل قابل خواندن نیست یا خراب است: {Path(path).name}")
    data = json.loads(r.stdout or "{}")
    fmt = data.get("format", {})
    v = next((s for s in data.get("streams", []) if s.get("codec_type") == "video" and not s.get("disposition", {}).get("attached_pic")), None)
    a = next((s for s in data.get("streams", []) if s.get("codec_type") == "audio"), None)
    info: dict = {
        "duration": float(fmt.get("duration") or 0) or float((v or a or {}).get("duration") or 0),
        "size": int(fmt.get("size") or 0),
        "format": fmt.get("format_name", ""),
        "has_video": v is not None,
        "has_audio": a is not None,
        "audio_streams": sum(1 for s in data.get("streams", []) if s.get("codec_type") == "audio"),
    }
    if v:
        fr = v.get("avg_frame_rate") or v.get("r_frame_rate") or "30/1"
        try:
            num, den = fr.split("/")
            fps = float(num) / float(den) if float(den) else 30.0
        except Exception:
            fps = 30.0
        if fps <= 1 or fps > 240:
            fps = 30.0
        rot = 0
        for sd in v.get("side_data_list", []) or []:
            if "rotation" in sd:
                rot = int(sd["rotation"])
        rot = int(v.get("tags", {}).get("rotate", rot) or 0)
        w, h = int(v.get("width") or 0), int(v.get("height") or 0)
        if abs(rot) in (90, 270):
            w, h = h, w
        info.update({"width": w, "height": h, "fps": fps, "vcodec": v.get("codec_name", ""),
                     "pix_fmt": v.get("pix_fmt", ""), "rotation": rot,
                     "vfr": (v.get("avg_frame_rate") != v.get("r_frame_rate"))})
    if a:
        info.update({"acodec": a.get("codec_name", ""), "sample_rate": int(a.get("sample_rate") or 48000),
                     "channels": int(a.get("channels") or 2)})
    return info


WEB_FRIENDLY_V = {"h264", "vp8", "vp9", "av1"}
WEB_FRIENDLY_A = {"aac", "mp3", "opus", "vorbis", ""}


def needs_proxy(info: dict, path: str) -> bool:
    ext = Path(path).suffix.lower()
    if not info.get("has_video"):
        return False
    if ext not in (".mp4", ".m4v", ".mov", ".webm"):
        return True
    if info.get("vcodec") not in WEB_FRIENDLY_V or info.get("acodec", "") not in WEB_FRIENDLY_A:
        return True
    if info.get("pix_fmt", "yuv420p") not in ("yuv420p", "yuvj420p"):
        return True
    return max(info.get("width", 0), info.get("height", 0)) > 2560


_time_re = re.compile(r"out_time_(?:ms|us)=(\d+)")


def run_ffmpeg(args: list[str], progress=None, duration: float = 0.0, label: str = "") -> None:
    """Run ffmpeg with progress parsing. `progress` is a Job/SubProgress-like object."""
    cmd = [ffmpeg_path(), "-hide_banner", "-y", "-nostdin", "-progress", "pipe:1", "-nostats", "-loglevel", "error"] + args
    log.info("ffmpeg %s", " ".join(cmd[1:])[:2000])
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                            encoding="utf-8", errors="replace", **popen_kwargs())
    if progress is not None and hasattr(progress, "register_proc"):
        progress.register_proc(proc)
    err_lines: list[str] = []

    import threading

    def _drain():
        assert proc.stderr
        for line in proc.stderr:
            err_lines.append(line)
            if len(err_lines) > 200:
                del err_lines[:100]

    t = threading.Thread(target=_drain, daemon=True)
    t.start()
    assert proc.stdout
    for line in proc.stdout:
        m = _time_re.search(line)
        if m and progress is not None and duration > 0:
            secs = int(m.group(1)) / 1_000_000
            try:
                progress.update(min(0.999, secs / duration), label or None)
            except Exception:
                proc.kill()
                raise
    proc.wait()
    t.join(timeout=2)
    if progress is not None and getattr(progress, "cancelled", False):
        from .jobs import Cancelled
        raise Cancelled()
    if proc.returncode != 0:
        tail = "".join(err_lines[-15:])
        log.error("ffmpeg failed: %s", tail)
        raise RuntimeError(f"FFmpeg error: {tail.strip()[-800:]}")


def extract_audio(src: str, dst: Path, sr: int = 16000, channels: int = 1, stream: int = 0,
                  progress=None, duration: float = 0.0) -> Path:
    dst.parent.mkdir(parents=True, exist_ok=True)
    if dst.exists() and dst.stat().st_size > 1000:
        return dst
    tmp = dst.with_name(dst.stem + ".part.wav")
    run_ffmpeg(["-i", src, "-map", f"0:a:{stream}", "-vn", "-ac", str(channels), "-ar", str(sr), "-c:a", "pcm_s16le", str(tmp)],
               progress, duration, "استخراج صدا")
    os.replace(tmp, dst)
    return dst


def filter_script_args(script_path: Path) -> list[str]:
    info = ffmpeg_info()
    if info.get("major", 7) >= 7:
        return ["-/filter_complex", str(script_path)]
    return ["-filter_complex_script", str(script_path)]


def thumbnail(src: str, t: float, dst: Path, width: int = 320) -> Path:
    dst.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run([ffmpeg_path(), "-hide_banner", "-loglevel", "error", "-y", "-ss", f"{max(0, t):.3f}", "-i", src,
                    "-frames:v", "1", "-vf", f"scale={width}:-2", "-q:v", "4", str(dst)],
                   capture_output=True, timeout=60, **popen_kwargs())
    return dst


def ass_path_escape(p: Path | str) -> str:
    """Escape a path for use inside ffmpeg filter args (ass=filename=...)."""
    s = str(p).replace("\\", "/")
    s = s.replace(":", "\\:").replace("'", "\\'").replace(",", "\\,").replace("[", "\\[").replace("]", "\\]")
    return s
