# PyInstaller spec for the Vidyar engine (one-folder build: fast start, fewer antivirus false positives).
# Build:  pyinstaller vidyar-engine.spec --noconfirm   ->  dist/vidyar-engine/
# -*- mode: python ; coding: utf-8 -*-
import sys
from PyInstaller.utils.hooks import collect_all, collect_submodules

datas, binaries, hiddenimports = [], [], []
for pkg in ("faster_whisper", "ctranslate2", "onnxruntime", "tokenizers", "soundfile", "av", "PIL"):
    try:
        d, b, h = collect_all(pkg)
        datas += d
        binaries += b
        hiddenimports += h
    except Exception as e:  # optional packages
        print("skip", pkg, e)

hiddenimports += collect_submodules("uvicorn")
hiddenimports += collect_submodules("vidyar_engine")
hiddenimports += ["keyring.backends.Windows", "keyring.backends.macOS", "keyring.backends.SecretService",
                  "keyring.backends.fail", "keyring.backends.null"]

datas += [("vidyar_engine/assets", "vidyar_engine/assets")]

a = Analysis(
    ["run_engine.py"],
    pathex=["."],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    excludes=["tkinter", "matplotlib", "IPython", "pytest", "torch", "tensorflow", "PyQt5", "PySide6"],
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="vidyar-engine",
    debug=False,
    strip=False,
    upx=False,
    console=False if sys.platform == "win32" else True,
    icon="../app/src-tauri/icons/icon.ico" if sys.platform == "win32" else None,
)
coll = COLLECT(exe, a.binaries, a.datas, strip=False, upx=False, name="vidyar-engine")
