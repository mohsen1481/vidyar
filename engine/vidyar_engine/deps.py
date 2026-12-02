"""Dependency & model manager: detect, ask (UI side), download with resume, install, remove."""
from __future__ import annotations

import fnmatch
import logging
import os
import re
import shutil
import stat
import subprocess
import tarfile
import zipfile
from pathlib import Path

import requests

from . import catalog, config, hardware
from .config import IS_MAC, IS_WIN, deps_dir, models_dir
from .ffmpeg_utils import ffmpeg_info, find_tool, popen_kwargs, reset_cache
from .jobs import Job, UserError

log = logging.getLogger("vidyar.deps")
UA = {"User-Agent": "Vidyar/0.1 (+https://github.com)"}


def platform_key() -> str:
    return "win" if IS_WIN else "mac" if IS_MAC else "linux"


def hf_endpoint() -> str:
    return (config.get("hf_endpoint") or os.environ.get("HF_ENDPOINT") or "https://huggingface.co").rstrip("/")


# ---------------------------------------------------------------- download helpers

def download(url: str, dst: Path, job=None, label: str = "", expected_size: int = 0, headers: dict | None = None) -> Path:
    """Resumable download into dst (via dst.part)."""
    dst.parent.mkdir(parents=True, exist_ok=True)
    part = dst.with_name(dst.name + ".part")
    pos = part.stat().st_size if part.exists() else 0
    h = dict(UA)
    h.update(headers or {})
    if pos:
        h["Range"] = f"bytes={pos}-"
    with requests.get(url, stream=True, headers=h, timeout=60, allow_redirects=True) as r:
        if r.status_code == 416:  # already complete
            os.replace(part, dst)
            return dst
        if r.status_code not in (200, 206):
            raise UserError(f"دانلود ناموفق بود (کد {r.status_code}). اتصال اینترنت یا فیلترشکن را بررسی کنید.")
        if r.status_code == 200 and pos:
            pos = 0  # server ignored range
        total = int(r.headers.get("Content-Length") or 0) + pos or expected_size
        mode = "ab" if pos else "wb"
        done = pos
        with open(part, mode) as f:
            for chunk in r.iter_content(chunk_size=1 << 20):
                if job is not None:
                    job.check()
                if not chunk:
                    continue
                f.write(chunk)
                done += len(chunk)
                if job is not None and total:
                    job.update(done / total, f"{label} {done / 1e6:.0f} از {total / 1e6:.0f} مگابایت")
    if total and done < total * 0.99:
        raise UserError("دانلود ناقص ماند. دوباره تلاش کنید؛ ادامه دانلود از همان‌جا انجام می‌شود.")
    os.replace(part, dst)
    return dst


def github_asset(repo: str, pattern: str) -> tuple[str, int, str]:
    r = requests.get(f"https://api.github.com/repos/{repo}/releases/latest", headers=UA, timeout=30)
    r.raise_for_status()
    rx = re.compile(pattern)
    for a in r.json().get("assets", []):
        if rx.search(a["name"]):
            return a["browser_download_url"], int(a.get("size", 0)), a["name"]
    raise UserError(f"فایل مناسب این سیستم در {repo} پیدا نشد.")


def pypi_wheel(spec: str, plat: str) -> tuple[str, int, str]:
    name, _, ver = spec.partition("==")
    r = requests.get(f"https://pypi.org/pypi/{name}/json", headers=UA, timeout=30)
    r.raise_for_status()
    data = r.json()
    versions = list(data.get("releases", {}).keys())

    def vkey(v: str):
        return [int(x) if x.isdigit() else 0 for x in re.split(r"[.\-]", v)]

    versions.sort(key=vkey, reverse=True)
    for v in versions:
        if ver and not fnmatch.fnmatch(v, ver):
            continue
        if re.search(r"[a-z]", v.split("+")[0].replace(".post", "")):
            continue  # skip pre-releases
        for f in data["releases"][v]:
            fn = f["filename"]
            if fn.endswith(".whl") and plat in fn and ("x86_64" in fn or plat == "win_amd64"):
                return f["url"], int(f.get("size", 0)), fn
    raise UserError(f"بسته {name} برای این سیستم پیدا نشد.")


def _make_exec(p: Path) -> None:
    if not IS_WIN:
        p.chmod(p.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)


def _extract(archive: Path, dest: Path) -> None:
    dest.mkdir(parents=True, exist_ok=True)
    name = archive.name.lower()
    if name.endswith(".zip") or name.endswith(".whl") or zipfile.is_zipfile(archive):
        with zipfile.ZipFile(archive) as z:
            z.extractall(dest)
    elif ".tar" in name:
        with tarfile.open(archive) as t:
            t.extractall(dest)
    else:
        raise RuntimeError("unknown archive")


# ---------------------------------------------------------------- status

def whisper_model_dir(model_id: str) -> Path:
    return models_dir() / "whisper" / model_id


def whisper_installed(model_id: str) -> bool:
    d = whisper_model_dir(model_id)
    return (d / "model.bin").exists() and (d / "config.json").exists()


def cuda_libs_dir() -> Path:
    return deps_dir() / "cuda"


def cuda_libs_installed() -> bool:
    d = cuda_libs_dir()
    if not d.exists():
        return False
    names = [p.name.lower() for p in d.iterdir()]
    return any("cublas" in n for n in names) and any("cudnn" in n for n in names)


def setup_cuda_paths() -> None:
    """Make downloaded CUDA DLLs visible to ctranslate2."""
    d = cuda_libs_dir()
    if not d.exists():
        return
    os.environ["PATH"] = str(d) + os.pathsep + os.environ.get("PATH", "")
    if IS_WIN and hasattr(os, "add_dll_directory"):
        try:
            os.add_dll_directory(str(d))
        except Exception:
            pass
    elif not IS_WIN:
        import ctypes
        for pat in ("libcublasLt.so*", "libcublas.so*", "libcudnn*.so*"):
            for so in sorted(d.glob(pat)):
                try:
                    ctypes.CDLL(str(so), mode=ctypes.RTLD_GLOBAL)
                except OSError:
                    pass


def tool_path(tool_id: str) -> str | None:
    if tool_id == "ffmpeg":
        return find_tool("ffmpeg")
    if tool_id == "yt-dlp":
        p = deps_dir() / "yt-dlp" / ("yt-dlp.exe" if IS_WIN else "yt-dlp")
        return str(p) if p.exists() else shutil.which("yt-dlp")
    if tool_id == "deepfilter":
        p = deps_dir() / "deepfilter" / ("deep-filter.exe" if IS_WIN else "deep-filter")
        return str(p) if p.exists() else shutil.which("deep-filter")
    if tool_id == "cuda-libs":
        return str(cuda_libs_dir()) if cuda_libs_installed() else None
    if tool_id == "ollama":
        return ollama_status().get("path") or (None if not ollama_status().get("running") else "running")
    return None


def ollama_base() -> str:
    return os.environ.get("OLLAMA_HOST_URL", "http://127.0.0.1:11434")


def ollama_status() -> dict:
    st = {"running": False, "models": [], "path": shutil.which("ollama")}
    if IS_WIN and not st["path"]:
        cand = Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Ollama" / "ollama.exe"
        if cand.exists():
            st["path"] = str(cand)
    try:
        r = requests.get(ollama_base() + "/api/tags", timeout=2)
        if r.ok:
            st["running"] = True
            st["models"] = [{"name": m["name"], "size_mb": round(m.get("size", 0) / 1e6)} for m in r.json().get("models", [])]
    except Exception:
        pass
    return st


def lmstudio_status() -> dict:
    try:
        r = requests.get("http://127.0.0.1:1234/v1/models", timeout=2)
        if r.ok:
            return {"running": True, "models": [m["id"] for m in r.json().get("data", [])]}
    except Exception:
        pass
    return {"running": False, "models": []}


def list_all() -> dict:
    info = hardware.detect()
    rec = catalog.recommended_whisper(info)
    tools = []
    for t in catalog.TOOLS:
        if platform_key() not in t["sources"]:
            continue
        if t.get("nvidia_only") and not info.get("cuda"):
            continue
        item = {k: v for k, v in t.items() if k != "sources"}
        path = tool_path(t["id"])
        item["installed"] = bool(path)
        item["path"] = path
        item["install_type"] = t["sources"][platform_key()]["type"]
        if t["id"] == "ffmpeg":
            item["details"] = ffmpeg_info()
        tools.append(item)
    whisper = []
    for m in catalog.WHISPER_MODELS:
        item = dict(m)
        item["installed"] = whisper_installed(m["id"])
        item["rating"] = hardware.rate(m["req"], info)
        item["recommended"] = m["id"] == rec
        whisper.append(item)
    ol = ollama_status()
    installed_names = {m["name"] for m in ol["models"]}
    llms = []
    for m in catalog.OLLAMA_MODELS:
        item = dict(m)
        item["installed"] = m["id"] in installed_names or (m["id"] + ":latest") in installed_names
        item["rating"] = hardware.rate(m["req"], info)
        llms.append(item)
    return {"hardware": info, "tools": tools, "whisper": whisper, "ollama": {"status": ol, "models": llms},
            "lmstudio": lmstudio_status(), "models_dir": str(models_dir()), "deps_dir": str(deps_dir()),
            "recommended_whisper": rec}


# ---------------------------------------------------------------- install

def install(item_id: str, job: Job) -> dict:
    if item_id.startswith("whisper-"):
        return _install_whisper(item_id, job)
    if item_id.startswith("ollama:"):
        return _ollama_pull(item_id.split(":", 1)[1], job)
    t = next((x for x in catalog.TOOLS if x["id"] == item_id), None)
    if not t:
        raise UserError("مورد ناشناخته")
    src = t["sources"].get(platform_key())
    if not src:
        raise UserError("برای این سیستم‌عامل در دسترس نیست")
    tmp = deps_dir() / "_downloads"
    tmp.mkdir(parents=True, exist_ok=True)
    if item_id == "ffmpeg":
        return _install_ffmpeg(src, tmp, job)
    if item_id == "yt-dlp":
        d = deps_dir() / "yt-dlp"
        f = download(src["url"], d / src["filename"], job, "yt-dlp")
        _make_exec(f)
        return {"path": str(f)}
    if item_id == "deepfilter":
        url, size, name = github_asset(src["repo"], src["pattern"])
        d = deps_dir() / "deepfilter"
        f = download(url, d / ("deep-filter.exe" if IS_WIN else "deep-filter"), job, "DeepFilterNet", size)
        _make_exec(f)
        return {"path": str(f)}
    if item_id == "cuda-libs":
        return _install_cuda(src, tmp, job)
    if item_id == "ollama":
        if src["type"] == "installer":
            f = download(src["url"], tmp / "OllamaSetup.exe", job, "Ollama")
            subprocess.Popen([str(f)], **popen_kwargs())
            return {"started_installer": True, "message": "نصب‌کننده Ollama باز شد؛ مراحل نصب را تمام کنید."}
        return {"open_url": src["url"]}
    raise UserError("نصب این مورد پشتیبانی نمی‌شود")


def _install_ffmpeg(src: dict, tmp: Path, job: Job) -> dict:
    dest = deps_dir() / "ffmpeg" / "bin"
    dest.mkdir(parents=True, exist_ok=True)
    urls = src.get("urls") or [src["url"]]
    for i, url in enumerate(urls):
        sub = job.sub(i / len(urls), (i + 0.9) / len(urls))
        ext = ".zip" if src["archive"] == "zip" else ".tar.xz"
        arc = download(url, tmp / f"ffmpeg_{i}{ext}", sub, "FFmpeg")
        job.update(None, "در حال باز کردن فایل…")
        ex = tmp / f"ffmpeg_x{i}"
        shutil.rmtree(ex, ignore_errors=True)
        _extract(arc, ex)
        for name in ("ffmpeg", "ffprobe"):
            exe = name + (".exe" if IS_WIN else "")
            for p in ex.rglob(exe):
                if p.is_file():
                    shutil.copy2(p, dest / exe)
                    _make_exec(dest / exe)
                    break
        shutil.rmtree(ex, ignore_errors=True)
        arc.unlink(missing_ok=True)
    reset_cache()
    if not find_tool("ffmpeg"):
        raise UserError("نصب FFmpeg کامل نشد.")
    return {"path": str(dest)}


def _install_cuda(src: dict, tmp: Path, job: Job) -> dict:
    dest = cuda_libs_dir()
    dest.mkdir(parents=True, exist_ok=True)
    pkgs = src["packages"]
    for i, spec in enumerate(pkgs):
        url, size, fn = pypi_wheel(spec, src["platform"])
        sub = job.sub(i / len(pkgs), (i + 0.95) / len(pkgs))
        whl = download(url, tmp / fn, sub, spec.split("==")[0], size)
        job.update(None, "در حال استخراج کتابخانه‌ها…")
        with zipfile.ZipFile(whl) as z:
            for member in z.namelist():
                base = os.path.basename(member)
                if not base:
                    continue
                if (IS_WIN and base.lower().endswith(".dll")) or (not IS_WIN and ".so" in base):
                    with z.open(member) as srcf, open(dest / base, "wb") as out:
                        shutil.copyfileobj(srcf, out)
        whl.unlink(missing_ok=True)
    setup_cuda_paths()
    return {"path": str(dest)}


def _install_whisper(model_id: str, job: Job) -> dict:
    m = next((x for x in catalog.WHISPER_MODELS if x["id"] == model_id), None)
    if not m:
        raise UserError("مدل ناشناخته")
    ep = hf_endpoint()
    r = requests.get(f"{ep}/api/models/{m['repo']}", params={"blobs": "true"}, headers=UA, timeout=30)
    if not r.ok:
        raise UserError("اتصال به HuggingFace برقرار نشد. اینترنت را بررسی کنید یا در تنظیمات آدرس میرور (HF mirror) بدهید.")
    files = [(s["rfilename"], int(s.get("size") or 0)) for s in r.json().get("siblings", [])
             if not s["rfilename"].endswith((".md", ".gitattributes")) and "/" not in s["rfilename"]]
    total = sum(sz for _, sz in files) or m["size_mb"] * 1e6
    d = whisper_model_dir(model_id)
    d.mkdir(parents=True, exist_ok=True)
    done = 0
    for fn, sz in files:
        target = d / fn
        if target.exists() and (not sz or target.stat().st_size == sz):
            done += sz
            continue
        sub = job.sub(done / total, (done + sz) / total if total else 1)
        download(f"{ep}/{m['repo']}/resolve/main/{fn}", target, sub, m["name"], sz)
        done += sz
    if not whisper_installed(model_id):
        raise UserError("دانلود مدل کامل نشد.")
    return {"path": str(d)}


def _ollama_pull(name: str, job: Job) -> dict:
    if not ollama_status()["running"]:
        raise UserError("Ollama در حال اجرا نیست. اول Ollama را نصب و اجرا کنید.")
    import json as _json
    with requests.post(ollama_base() + "/api/pull", json={"name": name, "stream": True}, stream=True, timeout=None) as r:
        for line in r.iter_lines():
            job.check()
            if not line:
                continue
            d = _json.loads(line)
            if d.get("error"):
                raise UserError(d["error"])
            tot, comp = d.get("total"), d.get("completed")
            if tot and comp:
                job.update(comp / tot, f"{name}: {comp / 1e6:.0f} از {tot / 1e6:.0f} مگابایت")
            elif d.get("status"):
                job.update(None, d["status"])
    return {"model": name}


def uninstall(item_id: str) -> dict:
    if item_id.startswith("whisper-"):
        shutil.rmtree(whisper_model_dir(item_id), ignore_errors=True)
    elif item_id.startswith("ollama:"):
        requests.delete(ollama_base() + "/api/delete", json={"name": item_id.split(":", 1)[1]}, timeout=30)
    elif item_id == "cuda-libs":
        shutil.rmtree(cuda_libs_dir(), ignore_errors=True)
    elif item_id in ("ffmpeg", "yt-dlp", "deepfilter"):
        shutil.rmtree(deps_dir() / item_id, ignore_errors=True)
        reset_cache()
    return {"ok": True}


def missing_for(feature: str) -> list[str]:
    """Return dependency ids that a feature needs and that are not installed."""
    need = {"core": ["ffmpeg"], "style": ["ffmpeg", "yt-dlp"]}.get(feature, ["ffmpeg"])
    return [n for n in need if not tool_path(n)]
