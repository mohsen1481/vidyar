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
