"""Rendering: builds one FFmpeg graph from the non-destructive project timeline.

Pipeline:
 1. keep ranges (frame-snapped) from enabled removals
 2. audio: chosen source -> sample-accurate assembly with micro fades -> denoise/EQ/loudness -> music ducking
 3. video: CFR + select kept frames for screen and (synced) face cam -> layout (pip / face-full / side) ->
    zooms -> b-roll / images / logo -> ASS (subtitles + Persian text overlays) -> intro/outro concat -> encode
"""
from __future__ import annotations

import logging
import time
from pathlib import Path

from . import config, deps, graphics, project
from .audio import assemble, enhance_voice, mix_music, safe_unlink, wav_duration
from .cutter import TimeMap, keep_ranges
from .ffmpeg_utils import (ass_path_escape, encoder_args, extract_audio, filter_script_args, probe, run_ffmpeg,
                           working_encoder)
from .config import fonts_dir
from .jobs import UserError
from .subtitles import AssDoc, add_subtitles, add_text_overlay, cues_to_output

log = logging.getLogger("vidyar.render")


def even(x: float) -> int:
    return max(2, int(round(x / 2)) * 2)


def canvas_for(info: dict, res: int, aspect: str | None = None) -> tuple[int, int]:
    if aspect == "9:16":
        return even(res), even(res * 16 / 9)
    if aspect == "16:9":
        return even(res * 16 / 9), even(res)
    w, h = info.get("width", 1920), info.get("height", 1080)
    if w >= h:
        return even(res * 16 / 9), even(res)
    return even(res), even(res * 16 / 9)


def target_fps(info: dict, setting: float = 0) -> float:
    if setting:
        return float(setting)
    f = info.get("fps", 30) or 30
    for std in (23.976, 24, 25, 29.97, 30, 50, 59.94, 60):
        if abs(f - std) < 0.6:
            return std
    return min(60.0, round(f))


def select_expr(keep: list[tuple[float, float]], fps: float) -> str:
    half = 0.5 / fps
    return "+".join(f"between(t,{a:.5f},{b - half:.5f})" for a, b in keep) or "1"


def between_any(ranges: list[tuple[float, float]], var: str = "t") -> str:
    return "+".join(f"between({var},{a:.3f},{b:.3f})" for a, b in ranges)


def project_keep(p: dict, info: dict, fps: float) -> list[tuple[float, float]]:
    dur = info["duration"]
    rem = p.get("cuts", {}).get("removals", []) if p.get("cuts", {}).get("done") else []
    keep = keep_ranges(rem, dur, fps)
    if not keep:
        raise UserError("بعد از کات‌ها چیزی از ویدیو باقی نمانده است!")
    return keep


def _out_ranges(tm: TimeMap, ranges: list[dict]) -> list[tuple[float, float]]:
    out = []
    for r in ranges:
        out += tm.range_to_out(float(r["s"]), float(r["e"]))
    return out


def zoom_exprs(zooms: list[tuple[float, float, float, float, float]], fps: float, ramp: float = 0.45) -> tuple[str, str, str]:
    """zooms: (a, b, z, cx, cy) in output seconds -> zoompan z/x/y expressions."""
    if not zooms:
        return "1", "0", "0"
    T = f"(on/{fps:.5f})"
    zt, xt, yt = [], [], []
    for a, b, z, cx, cy in zooms:
        r = min(ramp, (b - a) / 3)
        u = f"(clip(({T}-{a:.3f})/{r:.3f},0,1)*clip(({b:.3f}-{T})/{r:.3f},0,1))"
        w = f"({u}*{u}*(3-2*{u}))"
        zt.append(f"{z - 1:.3f}*{w}")
        xt.append(f"{cx - 0.5:.4f}*{w}")
        yt.append(f"{cy - 0.5:.4f}*{w}")
    Z = "1+" + "+".join(zt)
    PX = "(0.5+" + "+".join(xt) + ")"
    PY = "(0.5+" + "+".join(yt) + ")"
    X = f"max(0,min(iw-iw/zoom,{PX}*iw-iw/zoom/2))"
    Y = f"max(0,min(ih-ih/zoom,{PY}*ih-ih/zoom/2))"
    return Z, X, Y


class Graph:
    def __init__(self):
        self.inputs: list[list[str]] = []
        self.chains: list[str] = []
        self.n = 0

    def add_input(self, args: list[str]) -> int:
        self.inputs.append(args)
        return len(self.inputs) - 1

    def label(self, base: str = "v") -> str:
        self.n += 1
        return f"{base}{self.n}"

    def chain(self, text: str) -> None:
        self.chains.append(text)

    def input_args(self) -> list[str]:
        out = []
        for a in self.inputs:
            out += a
        return out

    def script(self) -> str:
        return ";\n".join(self.chains)


def build_audio(p: dict, keep: list[tuple[float, float]], work: Path, job, out_dur: float) -> Path:
    src = project.source(p, p.get("audio_source")) or project.master(p)
    m = project.master(p)
    sp = src["probe"]
    if not sp.get("has_audio"):
        alt = next((s for s in p["sources"] if s["probe"].get("has_audio")), None)
        if not alt:
            raise UserError("هیچ‌کدام از فایل‌ها صدا ندارند")
        src, sp = alt, alt["probe"]
    wav = extract_audio(src["path"], project.cache_dir(p["id"]) / f"a48_{src['id']}.wav", 48000, 1,
                        progress=job.sub(0.0, 0.08), duration=sp["duration"])
    a_off = float(sp.get("av_offset", 0))
    if src["id"] != m["id"]:
        ff = project.face_time_fn(p)
        tmap = lambda t: ff(t) - a_off  # noqa: E731
    else:
        tmap = (lambda t: t - a_off) if a_off else None
    cut = work / "voice_cut.wav"
    assemble(wav, keep, cut, tmap, progress=job.sub(0.08, 0.12))
    a = p.get("audio", {})
    cur = cut
    if a.get("denoise", "auto") != "off" or a.get("loudnorm", True):
        enh = work / "voice_enh.wav"
        enhance_voice(cur, enh, a, job.sub(0.12, 0.2), out_dur, deps.tool_path("deepfilter"))
        cur = enh
    music = p.get("music", {}).get("asset")
    mpath = None
    if music:
        asset = next((x for x in p.get("assets", []) if x["id"] == music), None)
        mpath = asset["path"] if asset else (music if Path(music).exists() else None)
    if mpath:
        mixed = work / "voice_music.wav"
        mix_music(cur, Path(mpath), mixed, float(p["music"].get("volume_db", -26)), bool(p["music"].get("duck", True)),
                  job.sub(0.2, 0.24), out_dur)
        cur = mixed
    return cur


def build_ass(p: dict, tm: TimeMap, W: int, H: int, work: Path) -> Path | None:
    s = config.load_settings()
    brand = s["brand"]
    scale = H / 1080 if W >= H else W / 1080
    doc = AssDoc(W, H)
    has = False
    sub = p.get("subtitles", {})
    if sub.get("enabled") and sub.get("burn", True) and sub.get("cues"):
        lang = sub.get("burn_language") or sub.get("language", "fa")
        cues = sub["cues"] if lang == sub.get("language", "fa") else sub.get("translations", {}).get(lang, sub["cues"])
        out = cues_to_output(cues, tm)
        if out:
            add_subtitles(doc, out, sub.get("style", s["subtitle_style"]), scale)
            has = True
    for ov in p.get("overlays", []):
        if ov.get("type") not in ("text", "lower_third", "callout") or not ov.get("enabled", True):
            continue
        rs = tm.range_to_out(float(ov["s"]), float(ov["e"]))
        if not rs:
            continue
        add_text_overlay(doc, ov, rs[0][0], rs[-1][1], brand, scale)
        has = True
    if not has:
        return None
    return doc.save(work / "overlay.ass")


def build_video(p: dict, g: Graph, keep: list[tuple[float, float]], tm: TimeMap, W: int, H: int, fps: float,
                work: Path, ass: Path | None) -> str:
    s = config.load_settings()
    m = project.master(p)
    mi = m["probe"]
    bg = (p.get("brand", {}).get("bg") or s["brand"]["colors"]["bg"]).lstrip("#")
    sel = select_expr(keep, fps)

    i0 = g.add_input(["-i", m["path"]])
    scr = g.label("scr")
    g.chain(f"[{i0}:v]setpts=PTS-STARTPTS,fps={fps:.5f},select='{sel}',setpts=N/{fps:.5f}/TB,"
            f"scale={W}:{H}:force_original_aspect_ratio=decrease:flags=bicubic,pad={W}:{H}:(ow-iw)/2:(oh-ih)/2:color=0x{bg},setsar=1[{scr}]")
    # zooms
    zs = []
    for z in p.get("zooms", []):
        if not z.get("enabled", True):
            continue
        rs = tm.range_to_out(float(z["s"]), float(z["e"]))
        if rs and rs[-1][1] - rs[0][0] > 0.6:
            zs.append((rs[0][0], rs[-1][1], max(1.05, min(3.0, float(z.get("z", 1.6)))), float(z.get("x", 0.5)), float(z.get("y", 0.5))))
    zs.sort()
    merged = []
    for z in zs:
        if merged and z[0] < merged[-1][1]:
            continue
        merged.append(z)
    base = scr
    if merged:
        Z, X, Y = zoom_exprs(merged, fps)
        zl = g.label("zm")
        g.chain(f"[{base}]zoompan=z='{Z}':x='{X}':y='{Y}':d=1:s={W}x{H}:fps={fps:.5f}[{zl}]")
        base = zl

    face = project.role_source(p, "face")
    layout = p.get("layout", {})
    mode = layout.get("mode", "pip")
    if face and face["id"] != m["id"] and face["probe"].get("has_video") and mode != "screen":
        fi = face["probe"]
        sync = p.get("sync") or {}
        off, drift = float(sync.get("offset") or 0), float(sync.get("drift") or 0)
        i1 = g.add_input(["-i", face["path"]])
        pre = "setpts=PTS-STARTPTS"
        if drift:
            pre += f",setpts=PTS/{1 + drift:.8f}"
        o = off / (1 + drift)
        if o >= 0:
            pre += f",trim=start={o:.4f},setpts=PTS-STARTPTS"
        else:
            pre += f",tpad=start_duration={-o:.4f}:start_mode=clone"
        fc = face.get("face") or {"cx": 0.5, "cy": 0.42}
        fsel = g.label("fsel")
        g.chain(f"[{i1}:v]{pre},fps={fps:.5f},select='{sel}',setpts=N/{fps:.5f}/TB,setsar=1[{fsel}]")
        face_full = _out_ranges(tm, layout.get("face_ranges", []))
        screen_only = _out_ranges(tm, layout.get("screen_ranges", []))
        n_uses = 1 + (1 if face_full else 0)
        if mode == "face":
            n_uses = 1
        splits = [g.label("fs") for _ in range(n_uses)]
        if n_uses > 1:
            g.chain(f"[{fsel}]split={n_uses}" + "".join(f"[{x}]" for x in splits))
        else:
            splits = [fsel]

        def fill_crop(lbl_in: str, tw: int, th: int) -> str:
            """Scale to cover tw x th and crop around the detected face."""
            fw, fh = fi.get("width", 1920), fi.get("height", 1080)
            sc = max(tw / fw, th / fh)
            sw, sh = even(fw * sc), even(fh * sc)
            cx = min(max(0, fc["cx"] * sw - tw / 2), sw - tw)
            cy = min(max(0, fc["cy"] * sh - th / 2.4), sh - th)
            out = g.label("fc")
            g.chain(f"[{lbl_in}]scale={sw}:{sh}:flags=bicubic,crop={tw}:{th}:{int(cx)}:{int(cy)}[{out}]")
            return out

        if mode == "face":
            full = fill_crop(splits[0], W, H)
            out = g.label("lay")
            g.chain(f"[{base}][{full}]overlay=0:0:shortest=1[{out}]")
            base = out
        elif mode == "side":
            sw_ = even(W * 0.68)
            left = g.label("sl")
            g.chain(f"[{base}]scale={sw_}:-2,pad={W}:{H}:0:(oh-ih)/2:color=0x{bg}[{left}]")
            right = fill_crop(splits[0], W - sw_, H)
            out = g.label("lay")
            g.chain(f"[{left}][{right}]overlay={sw_}:0:shortest=1[{out}]")
            base = out
        else:  # pip
            pip = layout.get("pip", {})
            size = float(pip.get("size", 0.24))
            shape = pip.get("shape", "rounded")
            pw = even(W * size)
            ph = pw if shape == "circle" else even(pw * 9 / 16) if shape == "wide" else even(pw * 1.0) if shape == "square" else even(pw * 3 / 4)
            crop = fill_crop(splits[0], pw, ph)
            mask = graphics.rounded_mask(pw, ph, pw * 0.08, work / "pipmask.png", circle=(shape == "circle"))
            im = g.add_input(["-i", str(mask)])
            pm = g.label("pm")
            g.chain(f"[{im}:v]format=gray,scale={pw}:{ph}[{pm}]")
            pa = g.label("pa")
            g.chain(f"[{crop}]format=yuva420p[{pa}0];[{pa}0][{pm}]alphamerge[{pa}]")
            margin = int(W * float(pip.get("margin", 0.025)))
            corner = pip.get("corner", "bottom-right")
            x = margin if "left" in corner else W - pw - margin
            y = margin if "top" in corner else H - ph - margin
            hide = face_full + screen_only
            en = f":enable='not({between_any(hide)})'" if hide else ""
            out = g.label("lay")
            g.chain(f"[{base}][{pa}]overlay={x}:{y}:eof_action=pass{en}[{out}]")
            base = out
        if face_full and mode != "face":
            full = fill_crop(splits[-1], W, H)
            out = g.label("ff")
            g.chain(f"[{base}][{full}]overlay=0:0:eof_action=pass:enable='{between_any(face_full)}'[{out}]")
            base = out

    # image / video overlays (b-roll, stickers)
    assets = {a["id"]: a for a in p.get("assets", [])}
    for ov in p.get("overlays", []):
        if ov.get("type") not in ("image", "video") or not ov.get("enabled", True):
            continue
        asset = assets.get(ov.get("asset"))
        if not asset or not Path(asset["path"]).exists():
            continue
        rs = tm.range_to_out(float(ov["s"]), float(ov["e"]))
        if not rs:
            continue
        a, b = rs[0][0], rs[-1][1]
        full = ov.get("fullscreen", ov["type"] == "video")
        if ov["type"] == "image":
            ii = g.add_input(["-loop", "1", "-t", f"{b + 1:.3f}", "-i", asset["path"]])
        else:
            ii = g.add_input(["-i", asset["path"]])
        ol = g.label("ov")
        if full:
            g.chain(f"[{ii}:v]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},setsar=1,fps={fps:.5f},"
                    f"setpts=PTS-STARTPTS+{a:.3f}/TB[{ol}]")
            x, y = 0, 0
        else:
            ow = even(W * float(ov.get("w", 0.3)))
            g.chain(f"[{ii}:v]scale={ow}:-2,format=rgba,fps={fps:.5f},setpts=PTS-STARTPTS+{a:.3f}/TB[{ol}]")
            x = f"{float(ov.get('x', 0.5)) * W:.0f}-w/2"
            y = f"{float(ov.get('y', 0.5)) * H:.0f}-h/2"
        out = g.label("lay")
        g.chain(f"[{base}][{ol}]overlay={x}:{y}:eof_action=pass:enable='between(t,{a:.3f},{b:.3f})'[{out}]")
        base = out

    # logo watermark
    brand = s["brand"]
    if p.get("brand", {}).get("watermark") and brand.get("logo") and Path(brand["logo"]).exists():
        li = g.add_input(["-loop", "1", "-i", brand["logo"]])
        lw = even(W * 0.09)
        ll = g.label("logo")
        g.chain(f"[{li}:v]scale={lw}:-2,format=rgba,colorchannelmixer=aa={float(brand.get('logo_opacity', 0.85)):.2f}[{ll}]")
        pos = brand.get("logo_position", "top-right")
        mg = int(W * 0.02)
        x = mg if "left" in pos else f"W-w-{mg}"
        y = mg if "top" in pos else f"H-h-{mg}"
        out = g.label("lay")
        g.chain(f"[{base}][{ll}]overlay={x}:{y}:shortest=1[{out}]")
        base = out

    if ass:
        out = g.label("sub")
        g.chain(f"[{base}]ass=filename='{ass_path_escape(ass)}':fontsdir='{ass_path_escape(fonts_dir())}'[{out}]")
        base = out
    out = g.label("vmain")
    g.chain(f"[{base}]format=yuv420p,trim=duration={tm.duration:.4f}[{out}]")
    return out


def add_bookends(p: dict, g: Graph, vmain: str, audio_idx: int, W: int, H: int, fps: float) -> tuple[str, str, float]:
    s = config.load_settings()["brand"]
    pb = p.get("brand", {})
    parts: list[tuple[str, str]] = []
    extra = 0.0
    bg = (pb.get("bg") or "#000000").lstrip("#")

    def clip(path: str) -> tuple[str, str, float]:
        info = probe(path)
        ii = g.add_input(["-i", path])
        v, a = g.label("bv"), g.label("ba")
        g.chain(f"[{ii}:v]scale={W}:{H}:force_original_aspect_ratio=decrease,pad={W}:{H}:(ow-iw)/2:(oh-ih)/2:color=0x{bg},"
                f"fps={fps:.5f},setsar=1,format=yuv420p,setpts=PTS-STARTPTS[{v}]")
        if info.get("has_audio"):
            g.chain(f"[{ii}:a]aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo,asetpts=PTS-STARTPTS[{a}]")
        else:
            g.chain(f"anullsrc=r=48000:cl=stereo,atrim=0:{info['duration']:.3f}[{a}]")
        return v, a, info["duration"]

    if pb.get("use_intro") and s.get("intro") and Path(s["intro"]).exists():
        v, a, d = clip(s["intro"])
        parts.append((v, a))
        extra += d
    ma = g.label("ma")
    g.chain(f"[{audio_idx}:a]aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo[{ma}]")
    parts.append((vmain, ma))
    if pb.get("use_outro") and s.get("outro") and Path(s["outro"]).exists():
        v, a, d = clip(s["outro"])
        parts.append((v, a))
        extra += d
    if len(parts) == 1:
        return vmain, ma, 0.0
    vo, ao = g.label("vcat"), g.label("acat")
    g.chain("".join(f"[{v}][{a}]" for v, a in parts) + f"concat=n={len(parts)}:v=1:a=1[{vo}][{ao}]")
    return vo, ao, extra


def render(p: dict, job, out_path: Path | None = None, preview: bool = False) -> dict:
    t0 = time.time()
    m = project.master(p)
    info = m["probe"]
    exp = p.get("export", {})
    res = 540 if preview else int(exp.get("resolution", 1080))
    fps = target_fps(info, exp.get("fps", 0))
    W, H = canvas_for(info, res, exp.get("aspect"))
    keep = project_keep(p, info, fps)
    tm = TimeMap(keep)
    work = project.cache_dir(p["id"]) / ("render_preview" if preview else "render")
    work.mkdir(parents=True, exist_ok=True)
    job.update(0.01, "آماده‌سازی رندر")

    voice = build_audio(p, keep, work, job, tm.duration)
    job.update(0.25, "ساخت لایه‌های تصویر")
    ass = build_ass(p, tm, W, H, work)
    g = Graph()
    vmain = build_video(p, g, keep, tm, W, H, fps, work, ass)
    ai = g.add_input(["-i", str(voice)])
    vout, aout, extra = add_bookends(p, g, vmain, ai, W, H, fps)
    script = work / "graph.txt"
    script.write_text(g.script(), "utf-8")

    out_dir = Path(exp.get("output_dir") or config.get("export.output_dir") or (Path(m["path"]).parent))
    out_dir.mkdir(parents=True, exist_ok=True)
    if out_path is None:
        stem = Path(m["path"]).stem
        suffix = "_preview" if preview else "_edited"
        out_path = out_dir / f"{stem}{suffix}.mp4"
        k = 2
        while out_path.exists() and not preview:
            out_path = out_dir / f"{stem}{suffix}_{k}.mp4"
            k += 1
    enc = "libx264" if preview else working_encoder(exp.get("encoder", "auto"))
    venc = ["-c:v", "libx264", "-preset", "ultrafast", "-crf", "28", "-pix_fmt", "yuv420p"] if preview \
        else encoder_args(enc, exp.get("quality", "high"), fps)
    total = tm.duration + extra
    args = g.input_args() + filter_script_args(script) + ["-map", f"[{vout}]", "-map", f"[{aout}]"] + venc + [
        "-r", f"{fps:.5f}", "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-movflags", "+faststart",
        "-t", f"{total:.4f}", str(out_path)]
    try:
        run_ffmpeg(args, job.sub(0.27, 1.0), total, "رندر ویدیو")
    except RuntimeError:
        if enc != "libx264" and not preview:
            log.warning("hardware encoder failed, retrying with libx264")
            args = g.input_args() + filter_script_args(script) + ["-map", f"[{vout}]", "-map", f"[{aout}]"] + \
                encoder_args("libx264", exp.get("quality", "high"), fps) + [
                "-r", f"{fps:.5f}", "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-movflags", "+faststart",
                "-t", f"{total:.4f}", str(out_path)]
            enc = "libx264"
            run_ffmpeg(args, job.sub(0.27, 1.0), total, "رندر ویدیو (نرم‌افزاری)")
        else:
            raise
    if not preview:
        safe_unlink(work / "voice_cut.wav", work / "voice_enh.wav", work / "voice_music.wav")
    result = {"path": str(out_path), "duration": round(total, 2), "original": round(info["duration"], 2),
              "removed": round(info["duration"] - tm.duration, 2), "encoder": enc, "width": W, "height": H,
              "seconds": round(time.time() - t0, 1), "preview": preview, "time": time.time()}
    return result


def proxy(src: str, dst: Path, info: dict, job) -> Path:
    """Light H.264 copy for smooth preview in the app."""
    if dst.exists() and dst.stat().st_size > 10000:
        return dst
    tmp = dst.with_name(dst.stem + ".part.mp4")
    enc = working_encoder("auto")
    if enc == "h264_nvenc":
        venc = ["-c:v", "h264_nvenc", "-preset", "p2", "-cq", "30", "-b:v", "0"]
    elif enc == "h264_videotoolbox":
        venc = ["-c:v", "h264_videotoolbox", "-q:v", "45"]
    else:
        venc = ["-c:v", "libx264", "-preset", "ultrafast", "-crf", "30", "-tune", "fastdecode"]
    h = 540 if info.get("height", 1080) >= info.get("width", 1920) * 0.9 else 720
    vf = f"scale=-2:{min(h, info.get('height', h))}" if info.get("width", 0) >= info.get("height", 0) else "scale=540:-2"
    run_ffmpeg(["-i", src, "-map", "0:v:0", "-map", "0:a:0?", "-vf", vf + ",format=yuv420p", *venc, "-g", "30",
                "-c:a", "aac", "-b:a", "96k", "-ac", "2", "-movflags", "+faststart", str(tmp)], job, info.get("duration", 0),
               "ساخت نسخه سبک برای پیش‌نمایش")
    tmp.replace(dst)
    return dst


def audio_only_duration(path: Path) -> float:
    return wav_duration(path)
