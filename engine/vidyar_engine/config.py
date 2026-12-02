"""Paths and persistent settings."""
from __future__ import annotations

import json
import os
import sys
import threading
from copy import deepcopy
from pathlib import Path
from typing import Any

from . import APP_NAME

IS_WIN = sys.platform.startswith("win")
IS_MAC = sys.platform == "darwin"
IS_FROZEN = getattr(sys, "frozen", False)


def data_dir() -> Path:
    override = os.environ.get("VIDYAR_DATA_DIR")
    if override:
        p = Path(override)
    elif IS_WIN:
        p = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local")) / APP_NAME
    elif IS_MAC:
        p = Path.home() / "Library" / "Application Support" / APP_NAME
    else:
        p = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share")) / APP_NAME
    p.mkdir(parents=True, exist_ok=True)
    return p


def assets_dir() -> Path:
    if IS_FROZEN:
        base = Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent))
        cand = base / "vidyar_engine" / "assets"
        if cand.exists():
            return cand
    return Path(__file__).parent / "assets"


def fonts_dir() -> Path:
    return assets_dir() / "fonts"


DEFAULT_SETTINGS: dict[str, Any] = {
    "language": "fa",
    "ui_mode": "simple",          # simple | pro
    "first_run_done": False,
    "models_dir": "",             # empty = <data>/models
    "deps_dir": "",               # empty = <data>/deps
    "projects_dir": "",           # empty = <data>/projects
    "local_only": False,          # privacy mode: never call online APIs
    "transcription": {
        "engine": "local",        # local | api
        "local_model": "",        # whisper model id, empty = recommended
        "api_provider": "openai", # openai | groq | elevenlabs | deepgram | assemblyai
        "api_model": "",
        "language": "fa",         # fa | en | auto | ...
        "vocabulary": "",         # comma separated terms to help recognition
        "device": "auto",         # auto | cuda | cpu
    },
    "llm": {
        "provider": "ollama",     # openai | anthropic | gemini | openrouter | groq | ollama | lmstudio | custom
        "model": "",
        "vision_model": "",
        "base_url": "",           # only for custom
        "temperature": 0.3,
    },
    "cut": {
        "silence_min": 0.55,
        "keep_pause": 0.22,
        "pad_before": 0.10,
        "pad_after": 0.14,
        "remove_fillers": True,
        "remove_retakes": True,
        "remove_stutters": True,
        "trim_dead_air": True,
        "aggressiveness": "normal",   # gentle | normal | tight
    },
    "audio": {
        "denoise": "auto",        # off | ffmpeg | deepfilter | auto
        "loudnorm": True,
        "target_lufs": -14.0,
        "music_volume_db": -26.0,
        "duck": True,
    },
    "export": {
        "resolution": 1080,
        "fps": 0,                 # 0 = same as source
        "encoder": "auto",        # auto | nvenc | x264 | videotoolbox | qsv | amf
        "quality": "high",        # normal | high
        "output_dir": "",
    },
    "subtitle_style": {
        "font": "Vazirmatn",
        "size": 58,
        "color": "#FFFFFF",
        "highlight": "#FFD400",
        "outline_color": "#000000",
        "outline": 3,
        "shadow": 1,
        "box": False,
        "box_color": "#000000AA",
        "position": "bottom",     # bottom | middle | top
        "margin_v": 70,
        "karaoke": False,
        "max_chars": 42,
        "max_lines": 2,
    },
    "brand": {
        "name": "",
        "logo": "",
        "logo_position": "top-right",
        "logo_opacity": 0.85,
        "watermark": False,
        "intro": "",
        "outro": "",
        "use_intro": False,
        "use_outro": False,
        "colors": {"bg": "#24103F", "primary": "#FFD400", "accent": "#E53935", "text": "#FFFFFF"},
        "title_font": "Lalezar",
        "body_font": "Vazirmatn",
        "music": "",
    },
    "reels": {
        "max_seconds": 58,
        "min_seconds": 30,
        "layout": "split",        # split | crop | blur
        "subtitle_font": "Lalezar",
        "subtitle_size": 74,
        "count": 3,
        "hook_first": True,
    },
    "pricing": {
        # approximate USD prices; editable by the user
        "transcription_per_min": {"openai": 0.006, "groq": 0.0007, "elevenlabs": 0.0067, "deepgram": 0.0043, "assemblyai": 0.0062},
        "llm_per_mtok_in": {"openai": 0.4, "anthropic": 3.0, "gemini": 0.3, "openrouter": 0.5, "groq": 0.6, "ollama": 0, "lmstudio": 0, "custom": 0},
        "llm_per_mtok_out": {"openai": 1.6, "anthropic": 15.0, "gemini": 2.5, "openrouter": 1.5, "groq": 0.8, "ollama": 0, "lmstudio": 0, "custom": 0},
    },
    "provider_models": {},        # remembered model per provider
}

_lock = threading.RLock()
_settings: dict[str, Any] | None = None


def _merge(base: dict, override: dict) -> dict:
    out = deepcopy(base)
    for k, v in (override or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        else:
            out[k] = v
    return out


def settings_path() -> Path:
    return data_dir() / "settings.json"


def load_settings() -> dict[str, Any]:
    global _settings
    with _lock:
        if _settings is None:
            raw = {}
            try:
                raw = json.loads(settings_path().read_text("utf-8"))
            except Exception:
                raw = {}
            _settings = _merge(DEFAULT_SETTINGS, raw)
        return deepcopy(_settings)


def save_settings(new: dict[str, Any]) -> dict[str, Any]:
    global _settings
    with _lock:
        merged = _merge(load_settings(), new)
        write_json_atomic(settings_path(), merged)
        _settings = merged
        return deepcopy(merged)


def get(path: str, default: Any = None) -> Any:
    cur: Any = load_settings()
    for part in path.split("."):
        if not isinstance(cur, dict) or part not in cur:
            return default
        cur = cur[part]
    return cur


def _dir_setting(key: str, sub: str) -> Path:
    val = get(key) or ""
    p = Path(val) if val else data_dir() / sub
    p.mkdir(parents=True, exist_ok=True)
    return p


def models_dir() -> Path:
    return _dir_setting("models_dir", "models")


def deps_dir() -> Path:
    return _dir_setting("deps_dir", "deps")


def projects_dir() -> Path:
    return _dir_setting("projects_dir", "projects")


def logs_dir() -> Path:
    p = data_dir() / "logs"
    p.mkdir(parents=True, exist_ok=True)
    return p


def write_json_atomic(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), "utf-8")
    os.replace(tmp, path)
