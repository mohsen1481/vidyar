"""Edit recipes: a written editing guide (given to the AI director) + fixed parameters (applied by the engine).

The built-in recipe "mohtips" is the user's standing YouTube-tutorial style. Users can edit it or add more.
Per-video instructions are NOT part of a recipe; they live in project["notes"].
"""
from __future__ import annotations

import json
import re
import time
import uuid
from copy import deepcopy
from pathlib import Path

from .config import assets_dir, data_dir, write_json_atomic

DEFAULT_PARAMS = {
    "audio_source": "screen",      # screen | face | auto  (screen = the screen-recording mic, face audio only for sync)
    "music_gap_lu": 24.0,          # music this many LU under the voice
    "resolution": 1080,
    "layout": "pip",               # pip | side | screen | face
    "pip_shape": "portrait",
    "pip_size": 0.2,
    "pip_corner": "bottom-right",
    "screen_style": "window",      # window (rounded, shadow, on brand background) | full
    "screen_radius": 26,
    "screen_margin": 0.04,
    "taskbar_crop": "auto",        # auto | off | <pixels>
    "zoom_per_min": 1.5,           # upper limit, only purposeful zooms
    "zoom_scale_max": 2.2,
    "keyword_per_min": 1.2,
    "sfx": "pop",                  # pop | off   (whoosh never exists)
    "intro": "auto",               # auto: AI decides (teaser of later examples / motion graphics)
    "open_with_face": True,        # the video opens on the presenter full screen until the intro starts
    "outro": True,
    "subtitles": False,
    "aggressiveness": "normal",
}

_BUILTIN = {"id": "mohtips", "name": "سبک mohtips (آموزش یوتیوب)", "builtin": True}


def rdir() -> Path:
    d = data_dir() / "recipes"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _builtin() -> dict:
    text = (assets_dir() / "recipes" / "mohtips.md").read_text("utf-8")
    return dict(_BUILTIN, text=text, params=deepcopy(DEFAULT_PARAMS), reference="", updated=0)


def list_recipes() -> list[dict]:
    out = {}
    b = _builtin()
    out[b["id"]] = b
    for f in rdir().glob("*.json"):
        try:
            r = json.loads(f.read_text("utf-8"))
            r["params"] = {**DEFAULT_PARAMS, **r.get("params", {})}
            out[r["id"]] = r  # a saved copy of "mohtips" overrides the built-in
        except Exception:
            pass
    return sorted(out.values(), key=lambda r: (r["id"] != "mohtips", r.get("name", "")))


def get(rid: str | None) -> dict:
    rs = {r["id"]: r for r in list_recipes()}
    return rs.get(rid or "mohtips") or rs["mohtips"]


def save(r: dict) -> dict:
    r = dict(r)
    r["id"] = re.sub(r"[^\w-]", "", r.get("id") or uuid.uuid4().hex[:8]) or uuid.uuid4().hex[:8]
    r["params"] = {**DEFAULT_PARAMS, **r.get("params", {})}
    r["updated"] = time.time()
    r.pop("builtin", None)
    write_json_atomic(rdir() / f"{r['id']}.json", r)
    return r


def reset(rid: str) -> None:
    safe = re.sub(r"[^\w-]", "", rid)
    (rdir() / f"{safe}.json").unlink(missing_ok=True)


def apply_to_project(p: dict, r: dict) -> dict:
    """Copy the recipe's fixed parameters into a project (the AI-only parts are used later by the director)."""
    prm = {**DEFAULT_PARAMS, **r.get("params", {})}
    p["recipe"] = r["id"]
    p.setdefault("audio", {})["music_gap_lu"] = float(prm["music_gap_lu"])
    p.setdefault("export", {})["resolution"] = int(prm["resolution"])
    lay = p.setdefault("layout", {})
    lay["mode"] = prm["layout"]
    lay.setdefault("pip", {}).update({"shape": prm["pip_shape"], "size": float(prm["pip_size"]), "corner": prm["pip_corner"]})
    p["screen"] = {"style": prm["screen_style"], "radius": int(prm["screen_radius"]), "margin": float(prm["screen_margin"]),
                   "taskbar": prm["taskbar_crop"], "taskbar_auto": (p.get("screen") or {}).get("taskbar_auto")}
    p.setdefault("brand", {})["outro"] = bool(prm["outro"])
    p.setdefault("cuts", {}).setdefault("settings", {})["aggressiveness"] = prm["aggressiveness"]
    p["sfx"] = prm["sfx"] if prm["sfx"] in ("pop", "off") else "off"
    p["audio_pref"] = prm["audio_source"]
    p["open_with_face"] = bool(prm.get("open_with_face", True))
    return p
