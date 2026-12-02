"""Reference-video style analysis -> reusable editing style template."""
from __future__ import annotations

import json
import logging
import re
import subprocess
import time
import uuid
from pathlib import Path

import numpy as np

from . import config, deps, graphics
from .audio import load_wav, rms_db, speech_regions
from .config import data_dir, write_json_atomic
from .ffmpeg_utils import extract_audio, ffmpeg_path, popen_kwargs, probe
from .jobs import UserError
from .llm import LLM

log = logging.getLogger("vidyar.style")


def templates_dir() -> Path:
    d = data_dir() / "styles"
    d.mkdir(parents=True, exist_ok=True)
    return d


def list_templates() -> list[dict]:
    out = []
    for f in sorted(templates_dir().glob("*.json"), key=lambda x: x.stat().st_mtime, reverse=True):
        try:
            out.append(json.loads(f.read_text("utf-8")))
        except Exception:
            pass
    return out


def delete_template(tid: str) -> None:
    safe = re.sub(r"[^\w-]", "", tid)
    (templates_dir() / f"{safe}.json").unlink(missing_ok=True)


def download(url: str, job) -> Path:
    exe = deps.tool_path("yt-dlp")
    if not exe:
        raise UserError("برای دانلود از یوتیوب/آپارات ابزار yt-dlp لازم است. اجازه نصب آن را بدهید.")
    out_dir = data_dir() / "downloads"
    out_dir.mkdir(parents=True, exist_ok=True)
    tmpl = str(out_dir / "%(extractor)s_%(id)s.%(ext)s")
    ff = deps.tool_path("ffmpeg")
    cmd = [exe, "--no-playlist", "-f", "bv*[height<=720]+ba/b[height<=720]/b", "--merge-output-format", "mp4",
           "-o", tmpl, "--newline", "--print", "after_move:filepath", url]
    if ff:
        cmd[1:1] = ["--ffmpeg-location", str(Path(ff).parent)]
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8",
                            errors="replace", **popen_kwargs())
    job.register_proc(proc)
    path = None
    log_tail = []
    assert proc.stdout
    for line in proc.stdout:
        line = line.strip()
        log_tail = (log_tail + [line])[-15:]
        m = re.search(r"\[download\]\s+([\d.]+)%", line)
        if m:
            job.update(float(m.group(1)) / 100 * 0.95, f"دانلود ویدیوی نمونه {m.group(1)}٪")
        elif line and Path(line).suffix in (".mp4", ".mkv", ".webm") and Path(line).exists():
            path = Path(line)
    proc.wait()
    if proc.returncode != 0 or not path:
        tail = "\n".join(log_tail)
        if re.search(r"sign in|bot|captcha|403|429|confirm", tail, re.I):
            raise UserError("سایت مبدأ اجازه دانلود نداد (محدودیت یا تأیید ربات). لطفاً خود فایل ویدیو را دانلود کنید و از روی سیستم بدهید.")
        raise UserError("دانلود ویدیوی نمونه ناموفق بود. آدرس را بررسی کنید یا فایل را مستقیم بدهید.\n" + tail[-300:])
    return path


def _shots(path: str, dur: float, job) -> tuple[list[float], float, float]:
    """Shot boundaries (histogram + pixel difference), mean motion, text-band ratio."""
    import cv2
    fps = 4.0 if dur < 1800 else 2.0
    prev_h, prev = None, None
    cuts, motions, text_hits, n = [], [], 0, 0
    for t, fr in graphics.stream_frames(path, fps, 192, 108, gray=False, progress=job):
        hsv = cv2.cvtColor(fr, cv2.COLOR_BGR2HSV)
        h = cv2.calcHist([hsv], [0, 1], None, [16, 8], [0, 180, 0, 256])
        cv2.normalize(h, h)
        g = cv2.cvtColor(fr, cv2.COLOR_BGR2GRAY)
        if prev_h is not None:
            dh = cv2.compareHist(prev_h, h, cv2.HISTCMP_BHATTACHARYYA)
            dm = float(np.mean(np.abs(g.astype(np.int16) - prev.astype(np.int16)))) / 255
            motions.append(dm)
            if dh > 0.45 or (dh > 0.3 and dm > 0.18):
                if not cuts or t - cuts[-1] > 0.4:
                    cuts.append(t)
        # text detection in the lower band: dense, high-contrast horizontal edges
        band = g[int(108 * 0.68):int(108 * 0.95)]
        edges = cv2.Canny(band, 80, 200)
        if edges.mean() > 18:
            text_hits += 1
        prev_h, prev = h, g
        n += 1
        if n % 100 == 0:
            job.update(0.1 + 0.5 * min(1, t / dur), "تحلیل کات‌ها و حرکت تصویر")
    return cuts, float(np.mean(motions) if motions else 0), text_hits / max(1, n)


def _palette(path: str, dur: float) -> list[str]:
    import cv2
    frames = [f for f in graphics.sample_frames(path, [dur * (i + 0.5) / 8 for i in range(8)], 160) if f is not None]
    if not frames:
        return []
    px = np.concatenate([f.reshape(-1, 3) for f in frames]).astype(np.float32)
    px = px[np.random.default_rng(0).choice(len(px), min(20000, len(px)), replace=False)]
    _, labels, centers = cv2.kmeans(px, 5, None, (cv2.TERM_CRITERIA_EPS + cv2.TERM_CRITERIA_MAX_ITER, 20, 1.0), 3, cv2.KMEANS_PP_CENTERS)
    order = np.argsort(-np.bincount(labels.ravel()))
    return ["#%02X%02X%02X" % (int(c[2]), int(c[1]), int(c[0])) for c in centers[order]]


def analyze(source: str, job, name: str = "", use_ai: bool = True) -> dict:
    path = Path(source)
    origin = source
    if re.match(r"^https?://", source):
        path = download(source, job.sub(0, 0.3))
        job = job.sub(0.3, 1.0)
    if not path.exists():
        raise UserError("فایل ویدیوی نمونه پیدا نشد")
    info = probe(str(path))
    dur = info["duration"]
    cuts, motion, text_ratio = _shots(str(path), dur, job)
    shots = len(cuts) + 1
    avg_shot = dur / shots
    # audio
    speech_ratio, loud = 0.0, -20.0
    music_bed = False
    if info.get("has_audio"):
        wav = extract_audio(str(path), data_dir() / "downloads" / (path.stem + "_16k.wav"), 16000, 1)
        x, sr = load_wav(wav)
        regs, _ = speech_regions(x[: sr * 900])
        speech_ratio = sum(b - a for a, b in regs) / max(1, min(dur, 900))
        db = rms_db(x, sr, 0.05)
        loud = float(np.median(db))
        # music bed: energy present in non-speech gaps
        mask = np.ones(len(db), dtype=bool)
        for a, b in regs:
            mask[int(a / 0.05):int(b / 0.05)] = False
        gaps = db[mask[: len(db)]] if mask.any() else db
        music_bed = bool(len(gaps) and np.median(gaps) > -45)
        wav.unlink(missing_ok=True)
    palette = _palette(str(path), dur)
    metrics = {"duration": round(dur, 1), "aspect": f"{info.get('width')}x{info.get('height')}", "shots": shots,
               "avg_shot_s": round(avg_shot, 2), "cuts_per_min": round(len(cuts) / max(1, dur / 60), 1),
               "motion": round(motion, 4), "text_ratio": round(text_ratio, 3), "speech_ratio": round(speech_ratio, 2),
               "music_bed": music_bed, "loudness_db": round(loud, 1), "palette": palette}
    job.update(0.75, "ساخت قالب سبک")
    params = rule_params(metrics)
    description = ""
    if use_ai:
        try:
            llm = LLM(vision=True)
            frames = graphics.sample_frames(str(path), [dur * (i + 0.5) / 6 for i in range(6)], 512)
            import cv2
            imgs = [cv2.imencode(".jpg", f, [cv2.IMWRITE_JPEG_QUALITY, 65])[1].tobytes() for f in frames if f is not None]
            res = llm.chat_json(
                "You are a video editing style analyst.",
                "Measured metrics of a reference video: " + json.dumps(metrics) + "\nBased on the metrics and frames describe its "
                "editing style and map it to parameters. JSON: {\"description_fa\":\"2-3 sentences in Persian\","
                "\"zoom_per_min\":0-6,\"zoom_scale\":1.2-2.2,\"subtitles\":true|false,\"karaoke\":true|false,"
                "\"subtitle_position\":\"bottom|middle\",\"text_overlays_per_min\":0-4,\"face_cam\":\"none|pip|full|split\","
                "\"pace\":\"calm|normal|fast\",\"music\":true|false}", images=imgs if llm.meta.get("vision") else None, max_tokens=800)
            description = res.get("description_fa", "")
            for k in ("zoom_per_min", "zoom_scale", "subtitles", "karaoke", "subtitle_position", "text_overlays_per_min",
                      "face_cam", "pace", "music"):
                if k in res:
                    params[k] = res[k]
        except UserError as e:
            description = f"(تحلیل هوش مصنوعی انجام نشد: {e})"
    tpl = {"id": uuid.uuid4().hex[:8], "name": name or path.stem[:40], "source": origin, "created": time.time(),
           "metrics": metrics, "params": params, "description": description}
    write_json_atomic(templates_dir() / f"{tpl['id']}.json", tpl)
    return tpl


def rule_params(m: dict) -> dict:
    pace = "fast" if m["avg_shot_s"] < 3 else "normal" if m["avg_shot_s"] < 8 else "calm"
    return {
        "pace": pace,
        "cut_aggressiveness": {"fast": "tight", "normal": "normal", "calm": "gentle"}[pace],
        "zoom_per_min": 3 if pace == "fast" else 1.5 if pace == "normal" else 0.5,
        "zoom_scale": 1.6,
        "subtitles": m["text_ratio"] > 0.25,
        "karaoke": m["text_ratio"] > 0.25 and pace == "fast",
        "subtitle_position": "bottom",
        "text_overlays_per_min": 1 if pace != "calm" else 0.3,
        "face_cam": "pip",
        "music": m["music_bed"],
        "palette": m.get("palette", []),
    }


def apply_template(p: dict, tpl: dict) -> dict:
    prm = tpl.get("params", {})
    p["style_template"] = {"id": tpl["id"], "name": tpl["name"], "params": prm}
    lvl = prm.get("cut_aggressiveness") or {"fast": "tight", "normal": "normal", "calm": "gentle"}.get(prm.get("pace", "normal"), "normal")
    p["cuts"]["settings"]["aggressiveness"] = lvl
    sub = p["subtitles"]
    sub["style"]["karaoke"] = bool(prm.get("karaoke", sub["style"].get("karaoke")))
    sub["style"]["position"] = prm.get("subtitle_position", sub["style"].get("position", "bottom"))
    if prm.get("subtitles"):
        sub["enabled"] = True
    fc = prm.get("face_cam")
    if fc in ("pip", "side"):
        p["layout"]["mode"] = fc
    elif fc == "split":
        p["layout"]["mode"] = "side"
    return p
