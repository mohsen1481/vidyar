"""Project model & storage. Every edit lives in project.json (non-destructive timeline)."""
from __future__ import annotations

import hashlib
import json
import shutil
import threading
import time
import uuid
from pathlib import Path

from . import config
from .config import projects_dir, write_json_atomic
from .jobs import UserError

SCHEMA_VERSION = 1
_locks: dict[str, threading.RLock] = {}


def _lock(pid: str) -> threading.RLock:
    return _locks.setdefault(pid, threading.RLock())


def new_project(name: str, sources: list[dict], assets: list[dict] | None = None) -> dict:
    s = config.load_settings()
    pid = time.strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:4]
    return {
        "schema": SCHEMA_VERSION, "id": pid, "name": name or "پروژه جدید",
        "created": time.time(), "updated": time.time(),
        "sources": sources,              # [{id, path, role: main|screen|face, probe, proxy}]
        "assets": assets or [],          # [{id, path, kind: image|video|audio, name}]
        "master": sources[0]["id"] if sources else None,
        "sync": None,                    # {offset, drift, confidence}
        "audio_source": sources[0]["id"] if sources else None,
        "audio_quality": {},
        "transcript": None,              # {language, words[], engine}
        "speech": [],                    # VAD regions (master time)
        "cuts": {"settings": dict(s["cut"]), "removals": [], "done": False},
        "layout": {"mode": "pip", "pip": {"corner": "bottom-right", "size": 0.2, "shape": "portrait", "margin": 0.025},
                   "face_ranges": [], "screen_ranges": []},
        "zooms": [],                     # [{id, s, e, x, y, z, source}]  x,y = normalized center
        "overlays": [],                  # [{id, type: text|image|video|lower_third, s, e, ...}]
        "subtitles": {"enabled": False, "burn": True, "cues": [], "language": "fa", "style": dict(s["subtitle_style"]),
                      "translations": {}},
        "music": {"enabled": True, "asset": ""},
        "audio": {k: s["audio"][k] for k in ("denoise", "loudnorm", "target_lufs", "music_gap_lu")},
        "brand": {"use_intro": s["brand"]["use_intro"], "outro": s["brand"]["outro"],
                  "watermark": s["brand"]["watermark"], "bg": s["brand"]["colors"]["bg"]},
        "qc": None,                      # last quality-check report
        "recipe": "mohtips",             # edit recipe (guide + fixed parameters)
        "notes": "",                     # per-video instructions for the AI director
        "screen": {"style": "window", "radius": 26, "margin": 0.04, "taskbar": "auto", "taskbar_auto": None},
        "motion": [],                    # full-screen motion graphics ranges [{id, s, e, scenes:[{type,data,ms,me}]}]
        "director": None,                # last director plan summary
        "sfx": "pop",
        "export": dict(s["export"]),
        "reels": {"candidates": [], "settings": dict(s["reels"]), "topic": ""},
        "style_template": None,
        "youtube": None,
        "renders": [],
        "steps": {},                     # pipeline checkpoints
    }


def finite(x):
    """Replace NaN/inf (e.g. -inf dB of digital silence) so the project stays valid JSON."""
    import math
    if isinstance(x, float):
        return x if math.isfinite(x) else None
    if isinstance(x, dict):
        return {k: finite(v) for k, v in x.items()}
    if isinstance(x, list):
        return [finite(v) for v in x]
    return x


def pdir(pid: str) -> Path:
    if not pid or "/" in pid or "\\" in pid or ".." in pid:
        raise UserError("شناسه پروژه نامعتبر است")
    return projects_dir() / pid


def cache_dir(pid: str) -> Path:
    d = pdir(pid) / "cache"
    d.mkdir(parents=True, exist_ok=True)
    return d


def save(p: dict, snapshot: bool = False) -> dict:
    pid = p["id"]
    with _lock(pid):
        d = pdir(pid)
        d.mkdir(parents=True, exist_ok=True)
        p["updated"] = time.time()
        clean = finite(p)
        p.clear()
        p.update(clean)
        write_json_atomic(d / "project.json", p)
        if snapshot:
            hist = d / "history"
            hist.mkdir(exist_ok=True)
            write_json_atomic(hist / f"{int(time.time())}.json", p)
            snaps = sorted(hist.glob("*.json"))
            for old in snaps[:-25]:
                old.unlink(missing_ok=True)
    return p


def load(pid: str) -> dict:
    f = pdir(pid) / "project.json"
    if not f.exists():
        raise UserError("پروژه پیدا نشد")
    with _lock(pid):
        return finite(json.loads(f.read_text("utf-8")))


def update(pid: str, fn) -> dict:
    """Atomic read-modify-write."""
    with _lock(pid):
        p = load(pid)
        fn(p)
        return save(p)


def history(pid: str) -> list[dict]:
    hist = pdir(pid) / "history"
    if not hist.exists():
        return []
    return [{"id": f.stem, "time": int(f.stem)} for f in sorted(hist.glob("*.json"), reverse=True)]


def restore(pid: str, snap: str) -> dict:
    f = pdir(pid) / "history" / f"{snap}.json"
    if not f.exists():
        raise UserError("نسخه پیدا نشد")
    p = json.loads(f.read_text("utf-8"))
    return save(p, snapshot=True)


def list_projects() -> list[dict]:
    out = []
    for f in projects_dir().glob("*/project.json"):
        try:
            p = json.loads(f.read_text("utf-8"))
        except Exception:
            continue
        main = next((s for s in p.get("sources", []) if s["id"] == p.get("master")), None)
        out.append({"id": p["id"], "name": p.get("name"), "updated": p.get("updated"), "created": p.get("created"),
                    "duration": (main or {}).get("probe", {}).get("duration", 0),
                    "sources": len(p.get("sources", [])), "thumb": str(f.parent / "cache" / "thumb.jpg"),
                    "has_cuts": bool(p.get("cuts", {}).get("done")), "renders": p.get("renders", [])[-1:]})
    out.sort(key=lambda x: x.get("updated") or 0, reverse=True)
    return out


def delete(pid: str, keep_renders: bool = True) -> None:
    d = pdir(pid)
    if d.exists():
        shutil.rmtree(d, ignore_errors=True)


def source(p: dict, sid: str | None) -> dict | None:
    return next((s for s in p["sources"] if s["id"] == sid), None)


def role_source(p: dict, role: str) -> dict | None:
    return next((s for s in p["sources"] if s.get("role") == role), None)


def master(p: dict) -> dict:
    m = source(p, p.get("master"))
    if not m:
        raise UserError("ویدیوی اصلی پروژه مشخص نیست")
    return m


def face_time_fn(p: dict):
    """master video time -> face video time, using the sync result (piecewise map when the recording is not
    a straight line) plus the lip-sync correction measured from the picture."""
    import bisect
    sync = p.get("sync") or {}
    off, drift = float(sync.get("offset") or 0), float(sync.get("drift") or 0)
    av = float(sync.get("av_fix") or 0)
    vmap = sync.get("vmap") or []
    if len(vmap) >= 2:
        ts = [a for a, _ in vmap]

        def f(t: float) -> float:
            i = bisect.bisect_left(ts, t)
            if i <= 0:
                o = vmap[0][1]
            elif i >= len(vmap):
                o = vmap[-1][1]
            else:
                (t0, o0), (t1, o1) = vmap[i - 1], vmap[i]
                o = o0 + (o1 - o0) * (t - t0) / max(1e-6, t1 - t0)
            return t + o + av
        return f
    return lambda t: off + t * (1 + drift) + av


def file_key(path: str) -> str:
    """Cheap content key (size + mtime + head/tail hash) for caching per source file."""
    pth = Path(path)
    st = pth.stat()
    h = hashlib.sha1(f"{st.st_size}:{int(st.st_mtime)}".encode())
    with open(pth, "rb") as f:
        h.update(f.read(1 << 20))
        if st.st_size > 2 << 20:
            f.seek(-(1 << 20), 2)
            h.update(f.read(1 << 20))
    return h.hexdigest()[:16]
