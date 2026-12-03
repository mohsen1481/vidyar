"""Small image helpers: masks, pills, face detection and frame sampling (OpenCV)."""
from __future__ import annotations

import logging
import subprocess
from pathlib import Path

import numpy as np

from .config import assets_dir
from .ffmpeg_utils import ffmpeg_path, popen_kwargs

log = logging.getLogger("vidyar.gfx")


def _cv2():
    import cv2  # noqa: WPS433
    return cv2


def rounded_mask(w: int, h: int, radius: float, path: Path, circle: bool = False, feather_top: int = 0) -> Path:
    """Anti-aliased white-on-black mask PNG (used with alphamerge)."""
    cv2 = _cv2()
    ss = 4
    W, H = w * ss, h * ss
    m = np.zeros((H, W), np.uint8)
    if circle:
        cv2.ellipse(m, (W // 2, H // 2), (W // 2 - ss, H // 2 - ss), 0, 0, 360, 255, -1, cv2.LINE_AA)
    else:
        r = int(min(radius * ss, W // 2, H // 2))
        cv2.rectangle(m, (r, 0), (W - r, H), 255, -1)
        cv2.rectangle(m, (0, r), (W, H - r), 255, -1)
        for cx, cy in ((r, r), (W - r - 1, r), (r, H - r - 1), (W - r - 1, H - r - 1)):
            cv2.circle(m, (cx, cy), r, 255, -1, cv2.LINE_AA)
    m = cv2.resize(m, (w, h), interpolation=cv2.INTER_AREA)
    if feather_top > 0:
        ramp = np.linspace(0, 1, feather_top) ** 1.5
        m[:feather_top] = (m[:feather_top].astype(np.float32) * ramp[:, None]).astype(np.uint8)
    path.parent.mkdir(parents=True, exist_ok=True)
    cv2.imwrite(str(path), m)
    return path


def solid_pill(w: int, h: int, color_hex: str, path: Path) -> Path:
    """RGBA rounded pill (for the reels topic badge)."""
    cv2 = _cv2()
    mask = cv2.imread(str(rounded_mask(w, h, h / 2, path.with_suffix(".mask.png"))), cv2.IMREAD_GRAYSCALE)
    hx = color_hex.lstrip("#")
    r, g, b = int(hx[0:2], 16), int(hx[2:4], 16), int(hx[4:6], 16)
    img = np.zeros((h, w, 4), np.uint8)
    img[..., 0], img[..., 1], img[..., 2], img[..., 3] = b, g, r, mask
    cv2.imwrite(str(path), img)
    return path


def sample_frames(src: str, times: list[float], width: int = 320, gray: bool = False) -> list[np.ndarray]:
    """Grab frames at given times (fast seek)."""
    cv2 = _cv2()
    out = []
    for t in times:
        r = subprocess.run([ffmpeg_path(), "-hide_banner", "-loglevel", "error", "-ss", f"{max(0, t):.3f}", "-i", src,
                            "-frames:v", "1", "-vf", f"scale={width}:-2", "-f", "image2pipe", "-vcodec", "png", "-"],
                           capture_output=True, timeout=60, **popen_kwargs())
        if not r.stdout:
            out.append(None)
            continue
        img = cv2.imdecode(np.frombuffer(r.stdout, np.uint8), cv2.IMREAD_GRAYSCALE if gray else cv2.IMREAD_COLOR)
        out.append(img)
    return out


def stream_frames(src: str, fps: float, width: int, height: int, gray: bool = True, start: float = 0, duration: float = 0,
                  progress=None):
    """Yield (time, frame) decoded continuously at a low rate (efficient for long videos)."""
    pix = "gray" if gray else "bgr24"
    ch = 1 if gray else 3
    cmd = [ffmpeg_path(), "-hide_banner", "-loglevel", "error"]
    if start:
        cmd += ["-ss", f"{start:.3f}"]
    cmd += ["-i", src]
    if duration:
        cmd += ["-t", f"{duration:.3f}"]
    cmd += ["-vf", f"fps={fps},scale={width}:{height}", "-f", "rawvideo", "-pix_fmt", pix, "-"]
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, **popen_kwargs())
    if progress is not None and hasattr(progress, "register_proc"):
        progress.register_proc(proc)
    size = width * height * ch
    i = 0
    try:
        assert proc.stdout
        while True:
            buf = proc.stdout.read(size)
            if len(buf) < size:
                break
            arr = np.frombuffer(buf, np.uint8).reshape((height, width) if gray else (height, width, 3))
            yield start + i / fps, arr
            i += 1
    finally:
        proc.kill()
        proc.wait()


class FaceDetector:
    def __init__(self, w: int = 320, h: int = 320):
        cv2 = _cv2()
        model = assets_dir() / "models" / "face_detection_yunet_2023mar.onnx"
        self.det = cv2.FaceDetectorYN.create(str(model), "", (w, h), 0.7, 0.3, 50)

    def detect(self, img: np.ndarray) -> list[tuple[float, float, float, float, float]]:
        """Return faces as normalized (cx, cy, w, h, score)."""
        h, w = img.shape[:2]
        self.det.setInputSize((w, h))
        _, faces = self.det.detect(img)
        out = []
        if faces is not None:
            for f in faces:
                x, y, fw, fh, score = float(f[0]), float(f[1]), float(f[2]), float(f[3]), float(f[-1])
                out.append(((x + fw / 2) / w, (y + fh / 2) / h, fw / w, fh / h, score))
        out.sort(key=lambda f: f[2] * f[3], reverse=True)
        return out


def face_center(src: str, duration: float, samples: int = 12) -> dict:
    """Median position of the main face over the video (for static crops)."""
    try:
        det = FaceDetector()
    except Exception as e:  # noqa: BLE001
        log.warning("face detector unavailable: %s", e)
        return {"found": False, "cx": 0.5, "cy": 0.42, "size": 0.3}
    times = [duration * (i + 0.5) / samples for i in range(samples)]
    pts = []
    for img in sample_frames(src, times, 480):
        if img is None:
            continue
        f = det.detect(img)
        if f:
            pts.append(f[0])
    if not pts:
        return {"found": False, "cx": 0.5, "cy": 0.42, "size": 0.3}
    a = np.array(pts)
    return {"found": True, "cx": float(np.median(a[:, 0])), "cy": float(np.median(a[:, 1])),
            "size": float(np.median(a[:, 3])), "count": len(pts)}


def face_track(src: str, start: float, duration: float, fps: float = 2.0, progress=None) -> list[tuple[float, float, float]]:
    """Track the main face (t, cx, cy) with smoothing, for moving crops."""
    det = FaceDetector()
    w, h = 384, 216
    raw = []
    for t, frame in stream_frames(src, fps, w, h, gray=False, start=start, duration=duration, progress=progress):
        f = det.detect(frame)
        if f:
            raw.append((t, f[0][0], f[0][1]))
    if not raw:
        return []
    # dead-zone + exponential smoothing keeps the frame calm
    out = []
    cx, cy = raw[0][1], raw[0][2]
    for t, x, y in raw:
        if abs(x - cx) > 0.04:
            cx = cx + (x - cx) * 0.35
        if abs(y - cy) > 0.05:
            cy = cy + (y - cy) * 0.3
        out.append((t, cx, cy))
    return out


# ---------------------------------------------------------------- face tracking for moving crops

def track_source(src: str, duration: float, cache: Path, progress=None, fps: float = 2.0) -> list[list[float]]:
    """Track the main face over the whole source: [[t, cx, cy, h], ...] (normalized), cached as JSON."""
    import json
    if cache.exists():
        try:
            return json.loads(cache.read_text("utf-8"))
        except Exception:
            pass
    det = FaceDetector()
    w, h = 384, 216
    pts: list[list[float]] = []
    last = None
    for t, frame in stream_frames(src, fps, w, h, gray=False, progress=progress):
        f = det.detect(frame)
        if f:
            cx, cy, fw, fh, _ = f[0]
            if last is not None and len(f) > 1:  # prefer the face closest to the previous one
                cx, cy, fw, fh, _ = min(f, key=lambda q: (q[0] - last[0]) ** 2 + (q[1] - last[1]) ** 2)
            last = (cx, cy)
            pts.append([round(t, 2), round(cx, 4), round(cy, 4), round(fh, 4)])
        if progress is not None and len(pts) % 120 == 0 and duration:
            progress.update(min(0.99, t / duration), "دنبال کردن صورت گوینده")
    cache.parent.mkdir(parents=True, exist_ok=True)
    cache.write_text(json.dumps(pts), "utf-8")
    return pts


def _interp(track: list[list[float]], t: float) -> tuple[float, float, float] | None:
    if not track:
        return None
    import bisect
    ts = [p[0] for p in track]
    i = bisect.bisect_left(ts, t)
    if i <= 0:
        return tuple(track[0][1:4])  # type: ignore[return-value]
    if i >= len(track):
        return tuple(track[-1][1:4])  # type: ignore[return-value]
    a, b = track[i - 1], track[i]
    if b[0] - a[0] > 4:  # gap without a face: hold nearest
        return tuple((a if t - a[0] < b[0] - t else b)[1:4])  # type: ignore[return-value]
    u = (t - a[0]) / max(1e-6, b[0] - a[0])
    return tuple(a[k] + (b[k] - a[k]) * u for k in (1, 2, 3))  # type: ignore[return-value]


def crop_plan(track: list[list[float]], keep: list[tuple[float, float]], to_src, sw: int, sh: int, tw: int, th: int,
              face_y: float = 0.40, rate: float = 5.0, smooth: float = 0.18, deadzone: float = 0.035) -> dict:
    """Plan a crop window (tw x th inside the scaled sw x sh face video) that follows the face.

    keep: kept master ranges; to_src: master time -> source time. Returns {static: (x, y)} when the face
    barely moves, otherwise {cmds: [(out_t, x, y)], start: (x, y)}.
    """
    samples = []
    out_t = 0.0
    for a, b in keep:
        t = a
        while t < b:
            p = _interp(track, to_src(t))
            if p:
                samples.append((out_t + (t - a), p[0], p[1], p[2]))
            t += 1.0 / rate
        out_t += b - a

    def clamp_xy(cx: float, cy: float) -> tuple[int, int]:
        x = min(max(0.0, cx * sw - tw / 2), sw - tw)
        y = min(max(0.0, cy * sh - th * face_y), sh - th)
        return int(x) // 2 * 2, int(y) // 2 * 2

    if not samples:
        return {"static": clamp_xy(0.5, 0.42)}
    xs = np.array([s[1] for s in samples])
    ys = np.array([s[2] for s in samples])
    if xs.std() < 0.02 and ys.std() < 0.02:
        return {"static": clamp_xy(float(np.median(xs)), float(np.median(ys)))}
    cmds = []
    cx, cy = float(samples[0][1]), float(samples[0][2])
    last = None
    for t, x, y, _h in samples:
        if abs(x - cx) > deadzone:
            cx += (x - cx) * smooth
        if abs(y - cy) > deadzone:
            cy += (y - cy) * smooth
        xy = clamp_xy(cx, cy)
        if xy != last:
            cmds.append((round(t, 3), xy[0], xy[1]))
            last = xy
    return {"cmds": cmds, "start": cmds[0][1:] if cmds else clamp_xy(cx, cy)}


def write_sendcmd(plan: dict, name: str, path: Path) -> Path:
    lines = [f"{t:.3f} [enter] crop@{name} x {x}, [enter] crop@{name} y {y};" for t, x, y in plan.get("cmds", [])]
    path.write_text("\n".join(lines) + "\n", "utf-8")
    return path
