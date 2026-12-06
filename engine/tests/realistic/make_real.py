"""Realistic Persian test recording with ground truth.

Creates, in OUT:
  screen.mp4   1920x1080 screen recording (browser-like app, Windows taskbar, moving cursor, a button click,
               typing into an email field, two "results" playing on screen) + clean mic voice
  face.mp4     1280x720 camera: real face whose mouth moves with the voice, slow head drift; started 2.13 s
               before the screen recording and paused for 0.4 s in the middle (camera audio = noisy room mic)
  music.mp3    background music (given by the user as a project file)
  bell.wav, like.png, bell.png
  truth.json   every spoken segment with keep/cut label and time span, zoom targets, sync truth
Voice: Piper TTS Persian (fa_IR-amir-medium).
"""
import json
import math
import subprocess
import sys
import wave
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

OUT = Path(sys.argv[1] if len(sys.argv) > 1 else "realmedia")
VOICE = Path(sys.argv[2] if len(sys.argv) > 2 else "voice/fa_IR-amir-medium.onnx")
FONTS = Path(__file__).resolve().parents[2] / "vidyar_engine" / "assets" / "fonts"
OUT.mkdir(parents=True, exist_ok=True)
SR = 22050

# (text, label, pause_after_seconds)   label: keep | cut (retake / false start / filler / stutter)
SEGMENTS = [
    ("سلام دوستان، به کانال ام‌او‌اچ تیپس خوش اومدید.", "keep", 0.5),
    ("امروز می‌خوام درباره‌ی", "cut", 0.9),
    ("امروز می‌خوام درباره‌ی مدل جدید کوئن چهار صحبت کنم.", "keep", 0.45),
    ("این مدل خیلی خیلی سریع‌تر از نسخه قبلیه.", "keep", 0.6),
    ("اممم", "cut", 0.5),
    ("از نظر فنی، یکی از مهم‌ترین تغییرات کوئن چهار استفاده از معماری ترکیب متخصص‌هاست.", "keep", 0.4),
    ("یعنی برای هر سؤال فقط بخشی از مدل فعال میشه و همین باعث میشه سریع‌تر و ارزون‌تر باشه.", "keep", 0.7),
    ("برای شروع، اول وارد سایت میشیم و روی دکمه", "cut", 1.0),
    ("برای شروع، اول وارد سایت میشیم و روی دکمه ثبت نام کلیک می‌کنیم.", "keep", 2.6),
    ("بعد ایمیل خودمون رو اینجا وارد می‌کنیم.", "keep", 0.5),
    ("و دوباره روی دکمه ادامه کلیک می‌کنیم.", "keep", 0.8),
    ("یکی از مهم‌ترین قابلیت‌ها، ساخت بازی با یک دستور ساده است.", "keep", 0.5),
    ("مثلاً ازش خواستم یه بازی ماشین", "cut", 0.7),
    ("مثلاً ازش خواستم یه بازی ماشین‌سواری بسازه و در کمتر از یک دقیقه ساختش.", "keep", 0.5),
    ("همین‌طور یه شبیه‌سازی سیاه‌چاله هم درست کرد که واقعاً جالب بود.", "keep", 0.6),
    ("قیمتش هم نسبت به رقبا ارزون‌تره.", "keep", 0.5),
    ("من،", "cut", 0.35),
    ("من فکر می‌کنم برای کارهای برنامه‌نویسی بهترین انتخابه.", "keep", 0.8),
    ("اگه این ویدیو براتون مفید بود لایک کنید، سابسکرایب کنید و زنگوله رو هم بزنید. خدانگهدار.", "keep", 1.2),
]
LEAD = 1.2
FACE_LEAD = 2.13      # camera started 2.13 s before the screen recording
PAUSE_AT_FACE = 62.0  # camera paused (0.4 s lost) at this camera time
PAUSE_LEN = 0.4


def tts(text: str) -> np.ndarray:
    from piper import PiperVoice
    global _voice
    try:
        _voice
    except NameError:
        _voice = PiperVoice.load(str(VOICE))
    tmp = OUT / "_seg.wav"
    with wave.open(str(tmp), "wb") as wf:
        _voice.synthesize_wav(text, wf)
    with wave.open(str(tmp), "rb") as wf:
        x = np.frombuffer(wf.readframes(wf.getnframes()), np.int16).astype(np.float32) / 32768
        sr = wf.getframerate()
    tmp.unlink()
    assert sr == SR, sr
    # trim TTS leading/trailing silence so pauses are exactly ours
    nz = np.nonzero(np.abs(x) > 0.01)[0]
    return x[max(0, nz[0] - 200): nz[-1] + 400] if len(nz) else x


def main():
    stage = sys.argv[3] if len(sys.argv) > 3 else "all"
    import soundfile as sf
    if stage in ("all", "tts") or not (OUT / "voice_clean.wav").exists():
        _make_tts()
        if stage == "tts":
            return
    voice, _ = sf.read(OUT / "voice_clean.wav", dtype="float32")
    truth = json.load(open(OUT / "segments.json"))
    _rest(voice, truth, stage)


def _make_tts():
    import soundfile as sf
    parts = [np.zeros(int(LEAD * SR), np.float32)]
    t = LEAD
    truth = []
    for text, label, pause in SEGMENTS:
        x = tts(text)
        truth.append({"text": text, "label": label, "s": round(t, 3), "e": round(t + len(x) / SR, 3)})
        parts += [x, np.zeros(int(pause * SR), np.float32)]
        t += len(x) / SR + pause
    voice = np.concatenate(parts)
    sf.write(OUT / "voice_clean.wav", voice, SR)
    json.dump(truth, open(OUT / "segments.json", "w"), ensure_ascii=False)


def _rest(voice, truth, stage):
    import soundfile as sf
    dur = len(voice) / SR
    room = 0.004 * np.random.default_rng(1).standard_normal(len(voice)).astype(np.float32)  # mic noise floor
    mic = voice * 0.9 + room
    sf.write(OUT / "voice.wav", mic, SR)

    # ---------------- screen recording
    W, H = 1920, 1080
    do_screen = stage in ("all", "screen")
    do_face = stage in ("all", "face")
    tb = 48
    fa = ImageFont.truetype(str(FONTS / "Vazirmatn-Bold.ttf"), 34, layout_engine=ImageFont.Layout.RAQM)
    fs = ImageFont.truetype(str(FONTS / "Vazirmatn-Regular.ttf"), 26, layout_engine=ImageFont.Layout.RAQM)
    base = Image.new("RGB", (W, H), (245, 246, 250))
    d = ImageDraw.Draw(base)
    d.rectangle([0, 0, W, 70], fill=(40, 44, 52))
    d.text((40, 16), "Qwen Chat  -  chat.qwen.ai", font=fs, fill=(220, 220, 220))
    d.rectangle([W - 380, 70, W, H - tb], fill=(230, 232, 240))
    for k in range(9):
        d.rounded_rectangle([W - 360, 110 + k * 80, W - 20, 170 + k * 80], 10, fill=(214, 218, 230))
    d.text((1450, 150), "مدل Qwen4 معرفی شد", font=fa, fill=(20, 20, 30), direction="rtl", anchor="ra")
    for k in range(5):
        d.text((1450, 230 + k * 46), "این یک متن نمونه برای صفحه آموزش است که خوانا باشد", font=fs, fill=(70, 70, 80),
               direction="rtl", anchor="ra")
    BTN = (1180, 560, 1450, 630)
    EMAIL = (620, 700, 1450, 770)
    d.rounded_rectangle(BTN, 14, fill=(90, 70, 230))
    d.text(((BTN[0] + BTN[2]) // 2, (BTN[1] + BTN[3]) // 2), "ثبت نام", font=fa, fill="white", anchor="mm", direction="rtl")
    d.rounded_rectangle(EMAIL, 10, fill="white", outline=(160, 160, 175), width=2)
    RESULT = (60, 120, 1100, 640)
    d.rounded_rectangle(RESULT, 16, fill=(225, 228, 238))
    # taskbar
    d.rectangle([0, H - tb, W, H], fill=(28, 30, 38))
    for k in range(9):
        d.rounded_rectangle([20 + k * 56, H - tb + 8, 52 + k * 56, H - 8], 6, fill=[(60, 130, 220), (220, 160, 60), (90, 200, 120)][k % 3])
    seg_t = {i: s for i, s in enumerate(truth)}
    t_click = seg_t[8]["s"] + 3.4
    t_type0, t_type1 = seg_t[9]["s"] + 0.6, seg_t[9]["s"] + 2.8
    t_game0, t_game1 = seg_t[13]["s"], seg_t[13]["e"] + 0.5
    t_bh0, t_bh1 = seg_t[14]["s"], seg_t[14]["e"] + 0.5
    email = "mohtips.ir@gmail.com"
    fps = 30
    n = int(dur * fps)
    rng = np.random.default_rng(4)
    way = [(rng.uniform(100, 1800), rng.uniform(120, 1000)) for _ in range(int(dur / 2) + 3)]
    cursor = Image.new("RGBA", (26, 36), (0, 0, 0, 0))
    ImageDraw.Draw(cursor).polygon([(1, 1), (1, 30), (8, 23), (14, 34), (19, 32), (13, 21), (23, 21)], fill="white", outline="black")
    cmd = ["ffmpeg", "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-r", str(fps), "-i", "-",
           "-i", str(OUT / "voice.wav"), "-c:v", "libx264", "-preset", "ultrafast", "-tune", "zerolatency", "-threads", "2", "-crf", "20", "-pix_fmt", "yuv420p",
           "-c:a", "aac", "-b:a", "160k", "-shortest", str(OUT / "screen.mp4")]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE) if do_screen else None
    for i in range(n if do_screen else 0):
        tt = i / fps
        im = base.copy()
        dd = ImageDraw.Draw(im)
        # clock in the taskbar changes every second (like a real taskbar with seconds)
        dd.text((W - 120, H - tb + 10), f"10:{int(tt) // 60:02d}:{int(tt) % 60:02d}", font=fs, fill=(220, 220, 220))
        if t_click <= tt < t_click + 0.25:
            dd.rounded_rectangle(BTN, 14, fill=(50, 30, 160))
        if tt >= t_click + 0.25:  # result of the click stays on the page
            dd.rounded_rectangle((BTN[0], BTN[1] - 70, BTN[2], BTN[1] - 12), 10, fill=(40, 170, 90))
            dd.text(((BTN[0] + BTN[2]) // 2, BTN[1] - 41), "ثبت نام انجام شد", font=fs, fill="white", anchor="mm", direction="rtl")
        if tt >= t_type0:
            k = min(len(email), int((tt - t_type0) / (t_type1 - t_type0) * len(email)))
            dd.text((EMAIL[0] + 20, EMAIL[1] + 18), email[:k] + ("|" if int(tt * 2) % 2 else ""), font=fs, fill=(20, 20, 30))
        if t_game0 <= tt < t_game1:  # a racing game playing in the result area
            dd.rounded_rectangle(RESULT, 16, fill=(30, 120, 60))
            for lane in range(3):
                x = RESULT[0] + ((tt * (300 + lane * 90)) % (RESULT[2] - RESULT[0] - 80))
                dd.rounded_rectangle([x, 220 + lane * 140, x + 80, 270 + lane * 140], 8, fill=[(220, 40, 40), (240, 200, 30), (40, 90, 230)][lane])
        if t_bh0 <= tt < t_bh1:  # black hole simulation
            dd.rounded_rectangle(RESULT, 16, fill=(5, 5, 15))
            cx, cy = (RESULT[0] + RESULT[2]) // 2, (RESULT[1] + RESULT[3]) // 2
            for r in range(30, 230, 14):
                a0 = (tt * 90 + r * 3) % 360
                dd.arc([cx - r * 1.6, cy - r * 0.6, cx + r * 1.6, cy + r * 0.6], a0, a0 + 200, fill=(255, 150 + r // 4, 40), width=3)
            dd.ellipse([cx - 45, cy - 45, cx + 45, cy + 45], fill=(0, 0, 0))
        # cursor: wanders; goes to the button for the click and to the email field while typing
        if t_click - 1.2 <= tt <= t_click + 0.6:
            target = ((BTN[0] + BTN[2]) / 2, (BTN[1] + BTN[3]) / 2)
            u = min(1, (tt - (t_click - 1.2)) / 1.0)
            k0 = int(tt / 2)
            px = way[k0][0] + (target[0] - way[k0][0]) * u
            py = way[k0][1] + (target[1] - way[k0][1]) * u
        elif t_type0 - 0.8 <= tt <= t_type1 + 0.5:
            px, py = EMAIL[0] + 300, EMAIL[1] + 40
        else:
            k0 = int(tt / 2)
            u = (tt % 2) / 2
            u = u * u * (3 - 2 * u)
            px = way[k0][0] + (way[k0 + 1][0] - way[k0][0]) * u
            py = way[k0][1] + (way[k0 + 1][1] - way[k0][1]) * u
        im.paste(cursor, (int(px), int(py)), cursor)
        proc.stdin.write(im.tobytes())
    if proc:
        proc.stdin.close()
        proc.wait()

    # ---------------- face camera
    img = cv2.imread(str(Path(__file__).resolve().parents[4] / "realtest" / "lena.jpg"))
    det = cv2.FaceDetectorYN.create(str(FONTS.parent / "models" / "face_detection_yunet_2023mar.onnx"), "", (img.shape[1], img.shape[0]))
    _, faces = det.detect(img)
    f = faces[0]
    mr, ml = (f[10], f[11]), (f[12], f[13])
    mcx, mcy = int((mr[0] + ml[0]) / 2), int((mr[1] + ml[1]) / 2)
    mw = int(abs(ml[0] - mr[0]) * 1.5)
    FW, FH = 1280, 720
    bg = cv2.GaussianBlur(cv2.resize(img, (FW, FH)), (0, 0), 25)
    face_dur = dur + FACE_LEAD + 1.0
    fps_f = 30
    hop = SR // fps_f
    env = np.array([np.sqrt(np.mean(voice[k * hop:(k + 1) * hop] ** 2)) for k in range(len(voice) // hop + 1)])
    env = np.clip(env / (np.percentile(env, 95) + 1e-6), 0, 1)
    faud = np.concatenate([np.zeros(int(FACE_LEAD * SR), np.float32), voice, np.zeros(SR, np.float32)])
    faud = faud * 0.6 + 0.02 * np.random.default_rng(2).standard_normal(len(faud)).astype(np.float32)
    # camera pause: drop PAUSE_LEN s of picture and sound at PAUSE_AT_FACE (camera time)
    p0, p1 = int(PAUSE_AT_FACE * SR), int((PAUSE_AT_FACE + PAUSE_LEN) * SR)
    faud = np.concatenate([faud[:p0], faud[p1:]])
    sf.write(OUT / "face_audio.wav", faud, SR)
    cmd = ["ffmpeg", "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{FW}x{FH}", "-r", str(fps_f), "-i", "-",
           "-i", str(OUT / "face_audio.wav"), "-c:v", "libx264", "-preset", "ultrafast", "-tune", "zerolatency", "-threads", "2", "-crf", "22", "-pix_fmt", "yuv420p",
           "-c:a", "aac", "-shortest", str(OUT / "face.mp4")]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE) if do_face else None
    nf = int((face_dur - PAUSE_LEN) * fps_f)
    for i in range(nf if do_face else 0):
        ft = i / fps_f
        orig = ft if ft < PAUSE_AT_FACE else ft + PAUSE_LEN  # camera time before the pause
        vt = orig - FACE_LEAD                                # voice time
        o = float(env[int(vt * fps_f)]) if 0 <= vt * fps_f < len(env) else 0.0
        fr = img.copy()
        if o > 0.05:  # jaw drop: stretch the area under the mouth line
            h0 = int(mw * 0.55)
            y0 = mcy - 4
            strip = fr[y0:y0 + h0, mcx - mw // 2: mcx + mw // 2]
            nh = int(h0 * (1 + 0.45 * o))
            st = cv2.resize(strip, (strip.shape[1], nh))
            fr[y0:y0 + h0, mcx - mw // 2: mcx + mw // 2] = st[:h0]
            cv2.ellipse(fr, (mcx, mcy + 2), (int(mw * 0.3), max(1, int(9 * o))), 0, 0, 360, (40, 20, 60), -1)
        canvas = bg.copy()
        dx = int(140 * math.sin(ft / 9.0))          # slow head drift left/right
        x0, y0 = (FW - img.shape[1]) // 2 + dx, (FH - img.shape[0]) // 2 + 60
        canvas[max(0, y0):y0 + img.shape[0], x0:x0 + img.shape[1]] = fr[: FH - y0 if y0 + img.shape[0] > FH else None]
        proc.stdin.write(canvas.tobytes())
    if proc:
        proc.stdin.close()
        proc.wait()

    # ---------------- user's files: music (mp3), bell, icons
    m = OUT / "music.mp3"
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i",
                    "aevalsrc='0.25*sin(2*PI*220*t)*(0.6+0.4*sin(2*PI*0.5*t))+0.2*sin(2*PI*277.2*t)+0.18*sin(2*PI*329.6*t)"
                    "+0.15*sin(2*PI*110*t)*(1+sgn(sin(2*PI*2*t)))/2':s=44100:d=24", "-ac", "2", "-c:a", "libmp3lame", "-b:a", "192k", str(m)],
                   check=True)
    tt = np.arange(int(48000 * 1.5)) / 48000
    sf.write(OUT / "bell.wav", (0.5 * np.exp(-tt * 3) * (np.sin(2 * np.pi * 1568 * tt) + 0.4 * np.sin(2 * np.pi * 3136 * tt))).astype(np.float32), 48000)
    for name, col in (("like", (66, 133, 244)), ("bell", (255, 200, 0))):
        ic = Image.new("RGBA", (256, 256), (0, 0, 0, 0))
        ImageDraw.Draw(ic).ellipse([8, 8, 248, 248], fill=col + (255,))
        ic.save(OUT / f"{name}.png")

    sep = [s for s in truth]
    json.dump({"segments": sep, "duration": dur, "face_lead": FACE_LEAD, "pause_at_master": PAUSE_AT_FACE - FACE_LEAD,
               "pause_len": PAUSE_LEN, "taskbar": tb, "zoom_targets": [
                   {"t0": t_click - 1.2, "t1": t_click + 0.6, "box": [b / s for b, s in zip((BTN[0], BTN[1] - 70, BTN[2], BTN[3]), (W, H, W, H))], "name": "button"},
                   {"t0": t_type0, "t1": t_type1, "box": [b / s for b, s in zip(EMAIL, (W, H, W, H))], "name": "email"}],
               "results": [{"t0": t_game0, "t1": t_game1, "name": "game"}, {"t0": t_bh0, "t1": t_bh1, "name": "blackhole"}]},
              open(OUT / "truth.json", "w"), ensure_ascii=False, indent=1)
    print("duration", round(dur, 2), "segments", len(truth))


if __name__ == "__main__":
    main()
