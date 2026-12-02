"""Hardware detection and capability tiers."""
from __future__ import annotations

import json
import logging
import os
import platform
import re
import shutil
import subprocess
from functools import lru_cache

from .config import IS_MAC, IS_WIN
from .ffmpeg_utils import popen_kwargs

log = logging.getLogger("vidyar.hw")


def _run(cmd: list[str], timeout: int = 15) -> str:
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, encoding="utf-8",
                              errors="replace", **popen_kwargs()).stdout
    except Exception:
        return ""


def _nvidia() -> list[dict]:
    exe = shutil.which("nvidia-smi")
    if not exe and IS_WIN:
        cand = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "nvidia-smi.exe")
        exe = cand if os.path.exists(cand) else None
    if not exe:
        return []
    out = _run([exe, "--query-gpu=name,memory.total,driver_version,compute_cap", "--format=csv,noheader,nounits"])
    gpus = []
    for line in out.strip().splitlines():
        parts = [p.strip() for p in line.split(",")]
        if len(parts) >= 2:
            try:
                vram = float(parts[1]) / 1024
            except ValueError:
                continue
            gpus.append({"vendor": "nvidia", "name": parts[0], "vram_gb": round(vram, 1),
                         "driver": parts[2] if len(parts) > 2 else "", "compute_cap": parts[3] if len(parts) > 3 else "",
                         "cuda": True})
    return gpus


def _windows_gpus() -> list[dict]:
    out = _run(["powershell", "-NoProfile", "-Command",
                "Get-CimInstance Win32_VideoController | Select-Object Name,AdapterRAM | ConvertTo-Json"], 25)
    try:
        data = json.loads(out) if out.strip() else []
    except Exception:
        return []
    if isinstance(data, dict):
        data = [data]
    gpus = []
    for d in data:
        name = d.get("Name") or ""
        ram = (d.get("AdapterRAM") or 0) / (1024 ** 3)
        vendor = "amd" if re.search(r"amd|radeon", name, re.I) else "intel" if "intel" in name.lower() else "nvidia" if "nvidia" in name.lower() else "other"
        gpus.append({"vendor": vendor, "name": name, "vram_gb": round(ram, 1), "cuda": False})
    return gpus


def _mac_info() -> dict:
    chip = _run(["sysctl", "-n", "machdep.cpu.brand_string"]).strip()
    apple = platform.machine() == "arm64"
    return {"apple_silicon": apple, "chip": chip}


@lru_cache(maxsize=1)
def detect() -> dict:
    import psutil

    ram_gb = psutil.virtual_memory().total / (1024 ** 3)
    cpu_name = platform.processor() or ""
    if IS_WIN:
        out = _run(["powershell", "-NoProfile", "-Command", "(Get-CimInstance Win32_Processor).Name"])
        cpu_name = out.strip().splitlines()[0] if out.strip() else cpu_name
    elif IS_MAC:
        cpu_name = _run(["sysctl", "-n", "machdep.cpu.brand_string"]).strip() or cpu_name
    else:
        try:
            for line in open("/proc/cpuinfo", encoding="utf-8"):
                if line.startswith("model name"):
                    cpu_name = line.split(":", 1)[1].strip()
                    break
        except Exception:
            pass
    gpus = _nvidia()
    if not gpus and IS_WIN:
        gpus = [g for g in _windows_gpus() if g["vendor"] != "other"]
    mac = _mac_info() if IS_MAC else {}
    if mac.get("apple_silicon"):
        gpus = [{"vendor": "apple", "name": mac.get("chip") or "Apple Silicon", "vram_gb": round(ram_gb * 0.65, 1),
                 "cuda": False, "unified": True}]
    best = max(gpus, key=lambda g: g.get("vram_gb", 0), default=None)
    disk_free = 0.0
    try:
        from .config import data_dir
        disk_free = shutil.disk_usage(str(data_dir())).free / (1024 ** 3)
    except Exception:
        pass
    info = {
        "os": platform.system(), "os_version": platform.version(), "arch": platform.machine(),
        "cpu": cpu_name, "cores": psutil.cpu_count(logical=False) or 1, "threads": psutil.cpu_count() or 1,
        "ram_gb": round(ram_gb, 1), "gpus": gpus, "disk_free_gb": round(disk_free, 1),
        "cuda": bool(best and best.get("cuda")), "vram_gb": best.get("vram_gb", 0) if best else 0,
        "apple_silicon": bool(mac.get("apple_silicon")),
    }
    info["tier"] = tier(info)
    return info


def tier(info: dict) -> str:
    """weak | medium | strong"""
    vram = info.get("vram_gb", 0)
    ram = info.get("ram_gb", 0)
    if info.get("cuda") and vram >= 10 and ram >= 16:
        return "strong"
    if info.get("apple_silicon") and ram >= 24:
        return "strong"
    if (info.get("cuda") and vram >= 4) or (info.get("apple_silicon") and ram >= 16) or (ram >= 16 and info.get("threads", 1) >= 8):
        return "medium"
    return "weak"


def rate(requirement: dict, info: dict | None = None) -> dict:
    """Rate a model requirement against this machine.

    requirement: {vram_gb, ram_gb, gpu_preferred(bool), cpu_ok(bool)}
    Returns {status: ok|slow|no, note}
    """
    info = info or detect()
    need_vram = requirement.get("vram_gb", 0)
    need_ram = requirement.get("ram_gb", 0)
    gpu_pref = requirement.get("gpu_preferred", False)
    cpu_ok = requirement.get("cpu_ok", True)
    has_gpu = info.get("cuda") or info.get("apple_silicon")
    vram = info.get("vram_gb", 0)
    ram = info.get("ram_gb", 0)
    if has_gpu and vram >= need_vram and ram >= need_ram * 0.6:
        return {"status": "ok", "note": "روی سیستم شما به‌خوبی اجرا می‌شود"}
    if ram < need_ram:
        return {"status": "no", "note": "رم سیستم کافی نیست؛ استفاده از API پیشنهاد می‌شود"}
    if not cpu_ok:
        return {"status": "no", "note": "به کارت گرافیک قوی‌تر نیاز دارد؛ از API استفاده کنید"}
    if gpu_pref:
        threads = info.get("threads", 4)
        if threads >= 12:
            return {"status": "slow", "note": "بدون کارت گرافیک مناسب، کند اجرا می‌شود"}
        return {"status": "slow", "note": "روی این سیستم خیلی کند است؛ API پیشنهاد می‌شود"}
    return {"status": "ok", "note": "روی سیستم شما اجرا می‌شود"}
