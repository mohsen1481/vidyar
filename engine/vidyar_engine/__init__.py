"""Vidyar engine: local processing backend for the Vidyar desktop video editor."""
import os as _os
import sys as _sys
from pathlib import Path as _Path

__version__ = "0.3.0"
APP_NAME = "Vidyar"
GITHUB_REPO = "mohsen1481/vidyar"  # change to your GitHub "owner/repo" before publishing


def _preload_fribidi() -> None:
    """Pillow's Raqm layout loads FriBiDi at runtime (Windows/macOS). The installer ships the library next to
    the engine; load it by absolute path before Pillow initialises so Persian text shaping is available."""
    names = ("fribidi-0.dll", "libfribidi-0.dll", "libfribidi.0.dylib", "libfribidi.dylib")
    exe_dir = _Path(_sys.executable).parent
    dirs = [exe_dir, _Path(getattr(_sys, "_MEIPASS", exe_dir)), _Path(__file__).parent / "native"]
    for d in dirs:
        for n in names:
            f = d / n
            if f.exists():
                try:
                    _os.environ["PATH"] = str(d) + _os.pathsep + _os.environ.get("PATH", "")
                    if hasattr(_os, "add_dll_directory"):
                        _os.add_dll_directory(str(d))
                    import ctypes
                    ctypes.CDLL(str(f))
                    return
                except Exception:
                    pass


_preload_fribidi()
