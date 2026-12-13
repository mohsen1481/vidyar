"""Step 1 - sync (sync.py + facetrack.py of the skill).

Envelope cross-correlation of the screen audio (A) and the face-cam audio (B): a global offset from 40 s of
speech, then 25 s windows every ~80 s. Where the offset jumps between two windows, 8 s windows every 4 s locate
the jump. The result is the piecewise-linear DSYNC (face_time = screen_time + d). Windows with correlation < 0.2
are silence/music and are ignored. Face track: Haar cascade every 4 s on the face cam.
"""
from __future__ import annotations

import logging

import json
import subprocess

import numpy as np

from ..ffmpeg_utils import ffmpeg_path, popen_kwargs
from . import plan as P
from . import work

log = logging.getLogger("vidyar.mt.sync")
MIN_CORR = 0.2


def env(a: np.ndarray, hop: int = 16) -> np.ndarray:
    n = len(a) // hop
    return np.abs(a[:n * hop].astype(np.float32)).reshape(n, hop).mean(1)   # 1000 samples / s


def xc(b: np.ndarray, a: np.ndarray) -> np.ndarray:
    a = (a - a.mean()) / (a.std() + 1e-9)
    b = (b - b.mean()) / (b.std() + 1e-9)
    n = 1 << int(np.ceil(np.log2(len(a) + len(b))))
    return np.fft.irfft(np.fft.rfft(b, n) * np.conj(np.fft.rfft(a, n)), n)


def window(es, ef, st: float, L: float, guess: float, span: float):
    a = es[int(st * 1000):int((st + L) * 1000)]
    lo = max(0, int((st + guess - span) * 1000))
    b = ef[lo:int((st + guess + L + span) * 1000)]
    if len(a) < 1000 or len(b) <= len(a):
        return None, 0.0
    r = xc(b, a)
    m = len(b) - len(a) + 1
    k = int(np.argmax(r[:m]))
    return round((lo + k) / 1000 - st, 3), round(float(r[k] / len(a)), 3)


def global_offset(es, ef) -> tuple[float, float]:
    dur = len(es) / 1000
    L = min(40.0, max(5.0, dur * 0.5))
    best, g0 = -1.0, 0.0
    for st in np.arange(0, max(0.1, dur - L), 5.0):   # the 40 s with the most speech
        s = float(es[int(st * 1000):int((st + L) * 1000)].std())
        if s > best:
            best, g0 = s, float(st)
    a = es[int(g0 * 1000):int((g0 + L) * 1000)]
    r = xc(ef, a)
    m = len(ef) - len(a) + 1
    if m <= 0:  # face cam shorter than the window: correlate the other way round
        r = xc(es, ef)
        k = int(np.argmax(r[:len(es) - len(ef) + 1]))
        return -k / 1000, float(r[k] / len(ef))
    k = int(np.argmax(r[:m]))
    return (k - g0 * 1000) / 1000, round(float(r[k] / len(a)), 3)


def _ncc(a: np.ndarray, b: np.ndarray) -> float:
    n = min(len(a), len(b))
    if n < 200:
        return 0.0
    a, b = a[:n] - a[:n].mean(), b[:n] - b[:n].mean()
    return float((a * b).sum() / (np.sqrt((a * a).sum() * (b * b).sum()) + 1e-9))


def refine_jump(es, ef, near: float, da: float, db: float, span: float = 3.0) -> float:
    """Exact place of an offset jump (50 ms steps): the audio before x must match the old offset and the audio
    after x the new one. The split is put where the old offset stops fitting."""
    xs, s0, s1 = [], [], []
    sp = int(span * 1000)
    for x in np.arange(max(span, near - 6.0), near + 8.0, 0.05):
        i = int(x * 1000)
        j0, j1 = int((x + da) * 1000), int((x + db) * 1000)
        if j0 - sp < 0 or j1 + sp > len(ef) or i + sp > len(es):
            continue
        xs.append(float(x))
        s0.append(_ncc(es[i - sp:i], ef[j0 - sp:j0]))
        s1.append(_ncc(es[i:i + sp], ef[j1:j1 + sp]))
    if not xs:
        return near
    s0, s1 = np.array(s0), np.array(s1)
    new_ok = np.nonzero(s1 >= s1.max() - 0.02)[0]
    first_new = int(new_ok[0]) if len(new_ok) else len(xs) - 1
    old_ok = np.nonzero(s0[: first_new + 1] >= s0.max() - 0.02)[0]
    return xs[int(old_ok[-1])] if len(old_ok) else xs[first_new]


def fit(pts: list[tuple[float, float]]) -> tuple[float, float, float]:
    """(base, ref, slope) of d(s) = base + (s - ref) * slope."""
    if len(pts) == 1:
        return pts[0][1], pts[0][0], 0.0
    s = np.array([x for x, _ in pts])
    d = np.array([y for _, y in pts])
    ref = float(s.mean())
    slope = float(np.polyfit(s - ref, d, 1)[0]) if len(pts) >= 2 and np.ptp(s) > 20 else 0.0
    slope = max(-1e-3, min(1e-3, slope))
    return float(np.median(d - (s - ref) * slope)), ref, slope


def compute(p: dict, job=None) -> dict:
    a16 = work.a16(p, job)
    b16 = work.b16(p, job)
    if b16 is None:
        return {"dsync": [], "global": 0.0, "corr": 0.0, "windows": [], "note": "فایل دوربین صدا ندارد؛ سینک صفر در نظر گرفته شد."}
    A, _ = work.read_wav(a16)
    B, _ = work.read_wav(b16)
    es, ef = env(A), env(B)
    del A, B
    d0, c0 = global_offset(es, ef)
    dur = len(es) / 1000
    L, step = 15.0, 20.0          # a window every 20 s: a short dropped stretch can not hide between two checks
    wins = []
    starts = list(np.arange(min(25.0, dur * 0.1), dur - L - 2, step))
    if dur - L - 1 > (starts[-1] + L / 2 if starts else 0):   # always cover the end of the recording too
        starts.append(dur - L - 1)
    for st in starts:
        st = float(st)
        d, c = window(es, ef, st, L, d0, 8.0)
        if d is not None:
            wins.append((round(st, 1), d, c))
        if job is not None:
            job.update(min(0.9, st / dur), "سینک: مقایسه‌ی صدای دو فایل")
    good = [(s + L / 2, d) for s, d, c in wins if c >= MIN_CORR]
    if not good:
        good = [(dur / 2, d0)]
    # split at jumps (> 40 ms between neighbouring windows) located with 8 s windows every 4 s
    regions: list[list[tuple[float, float]]] = [[good[0]]]
    cuts: list[float] = []
    for (sa, da), (sb, db) in zip(good, good[1:]):
        if abs(db - da) > 0.04:
            jump = (sa + sb) / 2
            for fs in np.arange(sa - L / 2, sb + L / 2 - 8, 4.0):
                d, c = window(es, ef, float(fs), 8.0, da, 3.0 + abs(db - da))
                if d is not None and c >= MIN_CORR and abs(d - db) < 0.025:
                    jump = float(fs)
                    break
            jump = refine_jump(es, ef, jump, da, db)
            cuts.append(round(jump, 2))
            regions.append([(sb, db)])
        else:
            regions[-1].append((sb, db))
    ds = []
    for k, reg in enumerate(regions):
        base, ref, slope = fit(reg)
        until = cuts[k] if k < len(cuts) else 1e9
        ds.append([until, round(base, 4), round(ref, 2), slope])
    return {"dsync": ds, "global": round(d0, 3), "corr": c0, "windows": wins, "jumps": cuts}


def facetrack(p: dict, job=None) -> list[list[float]]:
    """Haar detection on the face cam every 4 s (single decoder pass) -> [t, cx, cy, w] in 1920x1080 px."""
    import cv2
    f = work.need_face(p)
    out_path = work.wd(p) / "face_track.json"
    if out_path.exists():
        return json.loads(out_path.read_text())
    casc = None
    if hasattr(cv2, "CascadeClassifier") and hasattr(cv2, "data"):   # the skill's Haar cascade (OpenCV 4)
        casc = cv2.CascadeClassifier(cv2.data.haarcascades + "haarcascade_frontalface_default.xml")
    det = None
    if casc is None or casc.empty():                                   # OpenCV 5 has no Haar: bundled YuNet
        from ..graphics import FaceDetector
        det = FaceDetector(640, 360)
    proc = subprocess.Popen([ffmpeg_path(), "-v", "error", "-i", f["path"], "-vf", f"fps=1/4,{work.FACE_VF},scale=640:360",
                             "-f", "rawvideo", "-pix_fmt", "bgr24", "-"], stdout=subprocess.PIPE, **popen_kwargs())
    if job is not None and hasattr(job, "register_proc"):
        job.register_proc(proc)
    res, i = [], 0
    dur = float(f["probe"].get("duration") or 1)
    n = 640 * 360 * 3
    while True:
        b = proc.stdout.read(n)
        if len(b) < n:
            break
        t = i * 4.0 + 2.0
        i += 1
        img = np.frombuffer(b, np.uint8).reshape(360, 640, 3)
        if det is None:
            faces = casc.detectMultiScale(cv2.cvtColor(img, cv2.COLOR_BGR2GRAY), 1.1, 5, minSize=(40, 40))
            if len(faces):
                x, y, w, h = max(faces, key=lambda r: r[2] * r[3])
                res.append([float(t), float((x + w / 2) * 3), float((y + h / 2) * 3), float(w * 3)])
        else:
            r = det.detect(img)
            if r:
                res.append([float(t), r[0][0] * 1920, r[0][1] * 1080, r[0][2] * 1920])
        if job is not None and i % 10 == 0:
            job.update(min(0.99, t / dur), "ردیابی صورت")
    proc.wait()
    if not res:
        res = [[0.0, 960.0, 430.0, 300.0]]
    out_path.write_text(json.dumps(res))
    return res


def verify_segments(p: dict, job=None) -> dict:
    """After the cuts: every kept piece is checked on its own (the face audio must match the screen audio at the offset
    used there). A consistent deviation is fixed for that piece only; the result is shown on the timeline."""
    mt = P.ensure(p)
    pl = mt["plan"]
    b16 = work.b16(p)
    if b16 is None or not pl.get("dsync"):
        pl["sync_check"] = []
        return {"checked": 0, "fixed": 0, "low": 0}
    A, _ = work.read_wav(work.a16(p))
    B, _ = work.read_wav(b16)
    es, ef = env(A), env(B)
    del A, B
    jumps = [d[0] for d in pl["dsync"][:-1]]
    pieces = []
    for k in P.build_segments(pl, mt["sil"]):   # kept pieces, split where the camera offset jumps
        if k["kind"] != "src":
            continue
        a, b = k["source_from"], k["source_from"] + k["duration"]
        for j in jumps:
            if a + 0.5 < j < b - 0.5:
                pieces.append((a, j))
                a = j
        pieces.append((a, b))
    user = [f for f in pl.get("sync_fix") or [] if f.get("by") == "user"]
    pl["sync_fix"] = list(user)
    checks, fixed, low = [], 0, 0
    for n, (a, b) in enumerate(pieces):
        if job is not None and n % 10 == 0:
            job.update(n / max(1, len(pieces)), "بررسی سینک هر تکه بعد از کات")
        if any(f["s"] <= a and b <= f["e"] for f in user):
            continue
        L = min(10.0, b - a)
        if L < 2.5:
            continue
        st = a + (b - a - L) / 2
        exp = P.dsync(pl, st + L / 2)
        d, c = window(es, ef, st, L, exp, 0.6)
        if d is None:
            continue
        ok = c >= 0.35
        item = {"s": round(a, 3), "e": round(b, 3), "d": round(d, 4), "exp": round(exp, 4), "corr": round(c, 2), "ok": bool(ok)}
        if ok and abs(d - exp) > 0.03:
            # confirm with a second, independent window before changing anything
            st2 = a + 0.2 if st > a + 0.5 else min(b - L, st + L / 2)
            d2, c2 = window(es, ef, st2, min(L, b - st2), exp, 0.6) if b - st2 >= 2.5 else (None, 0)
            if d2 is not None and c2 >= 0.3 and abs(d2 - d) < 0.02:
                pl["sync_fix"].append({"id": P.uid(), "s": item["s"], "e": item["e"], "d": round((d + d2) / 2, 4), "by": "auto"})
                item["fixed"] = True
                fixed += 1
        if not ok:
            low += 1
        checks.append(item)
    pl["sync_check"] = checks
    return {"checked": len(checks), "fixed": fixed, "low": low}


def run_step(p: dict, job) -> dict:
    mt = P.ensure(p)
    pl = mt["plan"]
    f = work.face_src(p)
    pl["aoff"] = {"screen": work.aoff(work.screen_src(p)), "face": work.aoff(f) if f else 0.0}
    for which in ("screen", "face"):   # light previews that always play (any format, any size)
        try:
            work.make_proxy(p, which, job)
        except Exception as e:  # noqa: BLE001
            log.warning("proxy %s failed: %s", which, e)
    r = compute(p, job.sub(0, 0.6))
    pl["dsync"] = r["dsync"]
    pl["sync_fix"] = [x for x in pl.get("sync_fix") or [] if x.get("by") == "user"]
    r["aoff"] = pl["aoff"]
    (work.wd(p) / "face_track.json").unlink(missing_ok=True)
    tr = facetrack(p, job.sub(0.6, 0.8))
    r["faces"] = len(tr)
    try:   # lip sync check on the face cam: a consistent offset is corrected in the sync
        from .visual import fix_lipsync
        ls = fix_lipsync(p, job.sub(0.8, 1.0))
        r["lipsync"] = {k: ls.get(k) for k in ("ok", "lag", "spread", "fixed", "reason")}
        if ls.get("fixed"):
            r["dsync"] = pl["dsync"]
    except Exception as e:  # noqa: BLE001
        r["lipsync"] = {"ok": False, "reason": str(e)[:80]}
    mt["steps"]["sync"] = {"done": True, "report": {k: v for k, v in r.items() if k != "windows"},
                           "windows": [[s, d, c] for s, d, c in r.get("windows", [])]}
    return mt["steps"]["sync"]
