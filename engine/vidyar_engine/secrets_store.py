"""API keys stored in the OS keychain (Windows Credential Manager / macOS Keychain).

Falls back to a local file with restricted permissions when no keychain backend exists.
"""
from __future__ import annotations

import json
import logging
import os

from . import APP_NAME
from .config import data_dir

log = logging.getLogger("vidyar.secrets")

KNOWN = [
    "openai", "anthropic", "gemini", "openrouter", "groq", "custom_llm",
    "elevenlabs", "deepgram", "assemblyai", "huggingface",
]

try:
    import keyring  # type: ignore
    from keyring.errors import NoKeyringError  # type: ignore
except Exception:  # pragma: no cover
    keyring = None
    NoKeyringError = Exception


def _fallback_path():
    return data_dir() / ".keys.json"


def _fallback_load() -> dict:
    try:
        return json.loads(_fallback_path().read_text("utf-8"))
    except Exception:
        return {}


def _fallback_save(d: dict) -> None:
    p = _fallback_path()
    p.write_text(json.dumps(d), "utf-8")
    try:
        os.chmod(p, 0o600)
    except Exception:
        pass


_KR_OK: bool | None = None


def _keyring_ok() -> bool:
    global _KR_OK
    if _KR_OK is not None:
        return _KR_OK
    if keyring is None:
        _KR_OK = False
        return False
    try:
        kr = keyring.get_keyring()
        name = type(kr).__name__.lower()
        ok = "fail" not in name and "null" not in name
        if ok:
            keyring.get_password(APP_NAME, "__probe__")  # raises when no usable backend
        _KR_OK = ok
    except Exception:
        _KR_OK = False
    return _KR_OK


def get_secret(name: str) -> str | None:
    env = os.environ.get(f"VIDYAR_KEY_{name.upper()}")
    if env:
        return env
    if _keyring_ok():
        try:
            v = keyring.get_password(APP_NAME, name)
            if v:
                return v
        except Exception as e:  # noqa: BLE001
            log.warning("keyring read failed: %s", e)
    return _fallback_load().get(name)


def set_secret(name: str, value: str) -> None:
    value = (value or "").strip()
    if not value:
        delete_secret(name)
        return
    if _keyring_ok():
        try:
            keyring.set_password(APP_NAME, name, value)
            return
        except Exception as e:  # noqa: BLE001
            log.warning("keyring write failed, using file fallback: %s", e)
    d = _fallback_load()
    d[name] = value
    _fallback_save(d)


def delete_secret(name: str) -> None:
    if _keyring_ok():
        try:
            keyring.delete_password(APP_NAME, name)
        except Exception:
            pass
    d = _fallback_load()
    if name in d:
        d.pop(name)
        _fallback_save(d)


def status() -> dict:
    out = {}
    for n in KNOWN:
        v = get_secret(n)
        out[n] = {"set": bool(v), "hint": (v[:3] + "…" + v[-4:]) if v and len(v) > 10 else ("•••" if v else "")}
    return {"keys": out, "backend": "keychain" if _keyring_ok() else "file"}
