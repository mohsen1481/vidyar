"""Entry point of the Vidyar engine (bundled as vidyar-engine.exe by PyInstaller)."""
from __future__ import annotations

import argparse
import logging
import logging.handlers
import os
import sys
import threading
import time

os.environ.setdefault("KMP_DUPLICATE_LIB_OK", "TRUE")
os.environ.setdefault("PYTHONIOENCODING", "utf-8")

# Windowed (no console) builds have no stdout/stderr; some libraries write to them anyway.
if sys.stdout is None:
    sys.stdout = open(os.devnull, "w", encoding="utf-8")
if sys.stderr is None:
    sys.stderr = open(os.devnull, "w", encoding="utf-8")


def _watch_parent(pid: int) -> None:
    import psutil
    while True:
        time.sleep(3)
        if not psutil.pid_exists(pid):
            os._exit(0)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=int(os.environ.get("VIDYAR_PORT", "8765")))
    ap.add_argument("--token", default=os.environ.get("VIDYAR_TOKEN", "dev"))
    ap.add_argument("--parent-pid", type=int, default=0)
    args = ap.parse_args()
    os.environ["VIDYAR_TOKEN"] = args.token

    from vidyar_engine import __version__, config

    handler = logging.handlers.RotatingFileHandler(config.logs_dir() / "engine.log", maxBytes=2_000_000, backupCount=3,
                                                   encoding="utf-8")
    handlers: list[logging.Handler] = [handler]
    if sys.stderr is not None:
        handlers.append(logging.StreamHandler())
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s", handlers=handlers)
    logging.getLogger("vidyar").info("Vidyar engine %s starting on port %s", __version__, args.port)

    if args.parent_pid:
        threading.Thread(target=_watch_parent, args=(args.parent_pid,), daemon=True).start()

    from vidyar_engine import deps
    deps.setup_cuda_paths()

    import uvicorn
    from vidyar_engine.server import app

    print(f"VIDYAR_ENGINE_READY port={args.port}", flush=True) if sys.stdout else None
    uvicorn.run(app, host="127.0.0.1", port=args.port, log_level="warning", access_log=False, log_config=None)


if __name__ == "__main__":
    main()
