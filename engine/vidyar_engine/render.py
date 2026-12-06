"""Rendering: builds one FFmpeg graph from the non-destructive project timeline.

Pipeline:
 1. keep ranges (frame-snapped) from enabled removals
 2. audio: chosen source -> sample-accurate assembly with micro fades -> highpass/afftdn/acompressor ->
    loudnorm (2 pass) -> alimiter -> amix with very low music + bell SFX (adelay) -> alimiter
 3. video: CFR + select kept frames for screen and (synced) face cam -> zoom -> layout (pip / side / full
    face, face-tracked crops, rounded frames with shadows) -> b-roll / images / logo -> Persian text
    (Pillow + Raqm PNGs) -> subtitles track -> animated outro (Like / Subscribe / Bell) -> intro -> encode
"""
from __future__ import annotations

import logging
import time
from pathlib import Path

import numpy as np

from . import config, graphics, motion, outro, project, screen, textrender
from .audio import assemble, enhance_voice, final_mix, safe_unlink, synth_bell, synth_pop, wav_duration
from .config import fonts_dir
from .cutter import TimeMap, keep_ranges
from .ffmpeg_utils import (ass_path_escape, encoder_args, extract_audio, filter_script_args, probe, run_ffmpeg,
                           working_encoder)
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
    return "+".join(f"between(t,{a - half:.5f},{b - half:.5f})" for a, b in keep) or "1"


def face_select(keep: list[tuple[float, float]], fmap, fps: float, chunk: float = 12.0) -> tuple[float, str, float]:
    """Pick the camera frames for every kept piece using the (piecewise) sync map.

    Each kept piece is split into chunks of <= `chunk` seconds; every chunk starts at the camera frame that the
    sync map gives for its start, snapped to the frame grid, and takes exactly as many frames as the piece in the
    output - so a sync error can never accumulate across cuts. Returns (pad, select expression, max error).
    """
    half = 0.5 / fps
    chunks = []
    for a, b in keep:
        t = a
        while t < b - 1e-6:
            e = min(b, round((t + chunk) * fps) / fps)
            chunks.append((t, e))
            t = e
    starts = [round(fmap(a) * fps) / fps for a, _ in chunks]
    pad = max(0.0, -min(starts)) if starts else 0.0
    pad = round(np.ceil(pad * fps) / fps, 6) if pad else 0.0
    parts, prev_end, err = [], -1e9, 0.0
    for (a, b), fa in zip(chunks, starts):
        want = fa
        fa = max(fa, prev_end)  # frames cannot be shown twice in one pass: shift (rare, tiny backwards jumps)
        err = max(err, abs(fa - want))
        n = round((b - a) * fps)
        A = fa + pad
        parts.append(f"between(t,{A - half:.5f},{A + n / fps - half:.5f})")
        prev_end = fa + n / fps
    return pad, "+".join(parts) or "1", err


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
    """zooms: (a, b, z, cx, cy) in output seconds -> zoompan z/x/y expressions (smoothstep in/out)."""
    if not zooms:
        return "1", "0", "0"
    T = f"(on/{fps:.5f})"
    zt, xt, yt = [], [], []
    for a, b, z, cx, cy in zooms:
        r = min(ramp, (b - a) / 3)
        u = f"(clip(({T}-{a:.3f})/{r:.3f},0,1)*clip(({b:.3f}-{T})/{r:.3f},0,1))"
        w = f"({u}*{u}*{u}*({u}*({u}*6-15)+10))"  # smootherstep: soft start and landing
        zt.append(f"{z - 1:.3f}*{w}")
        xt.append(f"{cx - 0.5:.4f}*{w}")
        yt.append(f"{cy - 0.5:.4f}*{w}")
    Z = "1+" + "+".join(zt)
    PX = "(0.5+" + "+".join(xt) + ")"
    PY = "(0.5+" + "+".join(yt) + ")"
    X = f"max(0,min(iw-iw/zoom,{PX}*iw-iw/zoom/2))"
    Y = f"max(0,min(ih-ih/zoom,{PY}*ih-ih/zoom/2))"
    return Z, X, Y


def _ss(u: str) -> str:
    return f"({u}*{u}*{u}*({u}*({u}*6-15)+10))"


def zoom_path(zooms: list[tuple[float, float, float, float, float]], fps: float, ramp: float = 0.6, chain_gap: float = 1.4):
    """Zoom keyframes -> zoompan z/x/y expressions. Consecutive zooms (< chain_gap apart) pan directly from one target
    to the next while staying zoomed in, like a camera operator; otherwise ease out to the full screen."""
    if not zooms:
        return "1", "0", "0"
    kf: list[tuple[float, float, float, float]] = []
    for i, (a, b, z, cx, cy) in enumerate(zooms):
        r = min(ramp, (b - a) / 3)
        prev = zooms[i - 1] if i else None
        nxt = zooms[i + 1] if i + 1 < len(zooms) else None
        if prev and a - prev[1] < chain_gap:
            kf.append((a, prev[2], prev[3], prev[4]))       # still on the previous target
        else:
            kf.append((a, 1.0, 0.5, 0.5))
        kf.append((a + r, z, cx, cy))
        if nxt and nxt[0] - b < chain_gap:
            kf.append((b, z, cx, cy))                       # hold until the next target, then pan
        else:
            kf.append((b - r, z, cx, cy))
            kf.append((b, 1.0, 0.5, 0.5))
    kf.sort(key=lambda k: k[0])
    T = f"(on/{fps:.5f})"

    def build(idx: int) -> str:
        expr = {1: "1", 2: "0.5", 3: "0.5"}[idx]
        for (t0, *v0), (t1, *v1) in reversed(list(zip(kf, kf[1:]))):
            a0, a1 = v0[idx - 1], v1[idx - 1]
            if t1 - t0 < 1e-3:
                continue
            seg = f"{a0:.4f}" if abs(a1 - a0) < 1e-6 else f"({a0:.4f}+({a1 - a0:.4f})*{_ss(f'clip(({T}-{t0:.3f})/{t1 - t0:.3f},0,1)')})"
            expr = f"if(between({T},{t0:.3f},{t1:.3f}),{seg},{expr})"
        return expr
    Z, PX, PY = build(1), build(2), build(3)
    X = f"max(0,min(iw-iw/zoom,({PX})*iw-iw/zoom/2))"
    Y = f"max(0,min(ih-ih/zoom,({PY})*ih-ih/zoom/2))"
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

    def overlay_png(self, base: str, png: Path, x, y, enable: str | None = None) -> str:
        i = self.add_input(["-i", str(png)])
        out = self.label("ov")
        en = f":enable='{enable}'" if enable else ""
        self.chain(f"[{base}][{i}:v]overlay={x}:{y}:format=auto{en}[{out}]")
        return out


def outro_range(p: dict, total: float, tm: TimeMap | None = None) -> tuple[float, float] | None:
    b = config.load_settings()["brand"]
    pb = p.get("brand", {})
    if not pb.get("outro", b.get("outro", True)):
        return None
    os_ = (p.get("director") or {}).get("outro_s")
    if tm is not None and os_ is not None:
        o = tm.to_out_clamped(float(os_))
        if 3.0 <= total - o <= 35.0 and o > total * 0.5:
            return (round(o, 3), total)
    secs = float(b.get("outro_seconds", 6.0))
    if total < secs + 4:
        return None
    return (round(total - secs, 3), total)


BELL_NAME = ("bell", "زنگ", "ding", "notif", "notification", "اعلان")


def music_path(p: dict) -> str | None:
    """Background music: the project's chosen file, otherwise any music file the user added to the project,
    otherwise the brand-kit music."""
    m = p.get("music", {})
    if not m.get("enabled", True):
        return None
    if m.get("asset"):
        asset = next((x for x in p.get("assets", []) if x["id"] == m["asset"]), None)
        if asset and Path(asset["path"]).exists():
            return asset["path"]
    for a in p.get("assets", []):
        if a.get("kind") == "audio" and Path(a["path"]).exists() and not any(k in a["name"].lower() for k in BELL_NAME):
            return a["path"]
    bm = config.get("brand.music") or ""
    if bm and Path(bm).exists():
        return bm
    return None


def bell_path(p: dict) -> str | None:
    for a in p.get("assets", []):
        if a.get("kind") == "audio" and Path(a["path"]).exists() and any(k in a["name"].lower() for k in BELL_NAME):
            return a["path"]
    bell = config.get("brand.bell_sound") or ""
    return bell if bell and Path(bell).exists() else None


def build_audio(p: dict, keep: list[tuple[float, float]], work: Path, job, out_dur: float,
                outro_info: dict | None = None, outro_start: float = 0.0, pops: list[float] | None = None) -> Path:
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
    assemble(wav, keep, cut, tmap, progress=job.sub(0.08, 0.1))
    a = dict(config.load_settings()["audio"])
    a.update(p.get("audio", {}))
    enh = work / "voice_enh.wav"
    enhance_voice(cut, enh, a, job.sub(0.1, 0.18), out_dur)
    sfx = []
    if outro_info:
        bell = bell_path(p) or str(synth_bell(work / "bell_default.wav"))
        sfx.append((bell, outro_start + float(outro_info["bell_at"]), -6.0))
    if pops:  # subtle "pop" when a highlight appears (never a whoosh)
        pop = str(synth_pop(work / "pop.wav"))
        for t in pops:
            sfx.append((pop, t, -17.0))
    mixed = work / "voice_final.wav"
    final_mix(enh, mixed, out_dur, music_path(p), float(a.get("music_gap_lu", 24)), float(a.get("target_lufs", -14)),
              sfx, job.sub(0.18, 0.22))
    return mixed


def _text_style(ov: dict, brand: dict, scale: float) -> dict:
    colors = brand.get("colors", {})
    kind = ov.get("type", "text")
    base = dict(family=ov.get("font") or brand.get("title_font", "Vazirmatn"), weight=ov.get("weight") or brand.get("title_weight", "Black"),
                size=int((ov.get("size") or (68 if kind == "text" else 46)) * scale), max_lines=3)
    if kind == "lower_third":
        base.update(color=ov.get("color") or colors.get("text", "#FFFFFF"), box=(ov.get("box_color") or colors.get("bg", "#24103F") + "E6"),
                    shadow=True, stroke=0)
    else:
        base.update(color=ov.get("color") or colors.get("primary", "#FFD400"), stroke=4 * scale, shadow=True)
    return base


def build_text_layers(p: dict, g: Graph, base: str, tm: TimeMap, W: int, H: int, fps: float, work: Path) -> str:
    """Titles, lower thirds and callouts rendered with Pillow + Raqm, faded in/out over the video."""
    brand = config.load_settings()["brand"]
    scale = H / 1080 if W >= H else W / 1080
    tdir = work / "texts"
    tdir.mkdir(exist_ok=True)
    for k, ov in enumerate(p.get("overlays", [])):
        if ov.get("type") not in ("text", "lower_third") or not ov.get("enabled", True) or not ov.get("text"):
            continue
        rs = tm.range_to_out(float(ov["s"]), float(ov["e"]))
        if not rs:
            continue
        a, b = rs[0][0], rs[-1][1]
        im = textrender.text_block(str(ov["text"]), max_width=int(W * 0.8), **_text_style(ov, brand, scale))
        png = tdir / f"t{k}.png"
        im.save(png)
        x = int(float(ov.get("x", 0.5)) * W - im.width / 2)
        y = int(float(ov.get("y", 0.12 if ov.get("type") == "text" else 0.84)) * H - im.height / 2)
        x = max(0, min(W - im.width, x))
        y = max(0, min(H - im.height, y))
        i = g.add_input(["-loop", "1", "-framerate", f"{fps:.5f}", "-t", f"{b + 0.5:.3f}", "-i", str(png)])
        lbl, out = g.label("tx"), g.label("lay")
        fd = min(0.25, (b - a) / 4)
        g.chain(f"[{i}:v]format=rgba,fade=t=in:st={a:.3f}:d={fd:.3f}:alpha=1,fade=t=out:st={b - fd:.3f}:d={fd:.3f}:alpha=1[{lbl}]")
        g.chain(f"[{base}][{lbl}]overlay={x}:{y}:format=auto:eof_action=pass:enable='between(t,{a:.3f},{b:.3f})'[{out}]")
        base = out
    return base


def build_subtitles(p: dict, g: Graph, base: str, tm: TimeMap, W: int, H: int, fps: float, work: Path, job=None) -> str:
    sub = p.get("subtitles", {})
    if not (sub.get("enabled") and sub.get("burn", True) and sub.get("cues")):
        return base
    s = config.load_settings()
    lang = sub.get("burn_language") or sub.get("language", "fa")
    cues = sub["cues"] if lang == sub.get("language", "fa") else sub.get("translations", {}).get(lang, sub["cues"])
    out = cues_to_output(cues, tm)
    if not out:
        return base
    style = dict(s["subtitle_style"])
    style.update(sub.get("style") or {})
    scale = H / 1080 if W >= H else W / 1080
    if textrender.raqm_ok():
        res = textrender.subtitle_track(out, W, style, scale, work / "subs", progress=job)
        if not res:
            return base
        concat, band_h = res
        mv = int(style.get("margin_v", 70) * scale)
        pos = style.get("position", "bottom")
        y = H - mv - band_h if pos == "bottom" else (H - band_h) // 2 if pos == "middle" else mv
        i = g.add_input(["-f", "concat", "-safe", "0", "-i", str(concat)])
        lbl, o = g.label("sb"), g.label("lay")
        g.chain(f"[{i}:v]fps={fps:.5f},format=rgba[{lbl}]")
        g.chain(f"[{base}][{lbl}]overlay=0:{y}:format=auto:eof_action=pass[{o}]")
        return o
    # fallback: libass (when Raqm/FriBiDi is not available)
    doc = AssDoc(W, H)
    add_subtitles(doc, out, style, scale)
    ass = doc.save(work / "subs.ass")
    o = g.label("lay")
    g.chain(f"[{base}]ass=filename='{ass_path_escape(ass)}':fontsdir='{ass_path_escape(fonts_dir())}'[{o}]")
    return o


def keyword_times(p: dict, tm: TimeMap) -> list[float]:
    out = []
    for ov in p.get("overlays", []):
        if ov.get("type") in ("keyword", "clip") and ov.get("enabled", True):
            o = tm.to_out(float(ov["s"]))
            if o is not None:
                out.append(round(o, 3))
    out.sort()
    spaced = []
    for t in out:
        if not spaced or t - spaced[-1] > 3.0:
            spaced.append(t)
    return spaced


def build_keywords(p: dict, g: Graph, base: str, tm: TimeMap, W: int, H: int, fps: float, work: Path, geo: dict) -> str:
    """Important-word highlights: a brand pill that slides in at the top of the screen window and fades out."""
    brand = config.load_settings()["brand"]
    wx, wy, ww, wh = geo.get("window", (0, 0, W, H))
    for k, ov in enumerate(p.get("overlays", [])):
        if ov.get("type") != "keyword" or not ov.get("enabled", True) or not ov.get("text"):
            continue
        rs = tm.range_to_out(float(ov["s"]), float(ov["e"]))
        if not rs:
            continue
        a, b = rs[0][0], rs[-1][1]
        png = motion.keyword_png(str(ov["text"]), ov.get("icon"), W, H, brand, work / "kw" / f"k{k}.png")
        i = g.add_input(["-loop", "1", "-framerate", f"{fps:.5f}", "-t", f"{b + 0.5:.3f}", "-i", str(png)])
        lbl, out = g.label("kw"), g.label("lay")
        g.chain(f"[{i}:v]format=rgba,fade=t=in:st={a:.3f}:d=0.25:alpha=1,fade=t=out:st={b - 0.3:.3f}:d=0.3:alpha=1[{lbl}]")
        y0 = wy + int(28 * H / 1080)
        y = f"{y0}-{int(36 * H / 1080)}*pow(max(0,1-(t-{a:.3f})/0.35),3)"
        g.chain(f"[{base}][{lbl}]overlay=x={wx + ww // 2}-w/2:y='{y}':format=auto:eof_action=pass:"
                f"enable='between(t,{a:.3f},{b:.3f})'[{out}]")
        base = out
    return base


def build_motion(p: dict, g: Graph, base: str, tm: TimeMap, W: int, H: int, fps: float, work: Path, job=None) -> str:
    """Full-screen code-rendered motion graphics replacing the picture during their ranges (voice continues)."""
    import hashlib
    import json as _json
    brand = config.load_settings()["brand"]
    m = project.master(p)
    segs = [x for x in p.get("motion", []) if x.get("enabled", True) and x.get("scenes")]
    for k, seg in enumerate(segs):
        rs = tm.range_to_out(float(seg["s"]), float(seg["e"]))
        if not rs:
            continue
        a, b = rs[0][0], rs[-1][1]
        dur = b - a
        scenes = []
        for sc in seg["scenes"]:
            ss = tm.to_out_clamped(float(sc.get("ms", seg["s"]))) - a
            ee = tm.to_out_clamped(float(sc.get("me", seg["e"]))) - a
            if ee - ss > 0.3:
                scenes.append({"type": sc["type"], "data": sc.get("data", {}), "s": max(0.0, ss), "e": min(dur, ee)})
        if not scenes:
            continue
        scenes[0]["s"], scenes[-1]["e"] = 0.0, dur
        key = hashlib.sha1(_json.dumps([scenes, W, H, fps, round(dur, 3), brand.get("colors")], sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:12]
        mp4 = work / "motion" / f"mg_{key}.mp4"
        if not mp4.exists():
            seg_words = []
            for w in (p.get("transcript") or {}).get("words", []):
                o = tm.to_out((w["s"] + w["e"]) / 2)
                if o is not None and a - 0.2 <= o <= b:
                    seg_words.append({"w": w["w"], "s": tm.to_out_clamped(w["s"]) - a, "e": tm.to_out_clamped(w["e"]) - a})
            motion.render_segment(scenes, dur, W, H, fps, brand, mp4, src=m["path"], words=seg_words,
                                  progress=job.sub(k / len(segs), (k + 1) / len(segs)) if job else None)
        i = g.add_input(["-i", str(mp4)])
        lbl, out = g.label("mg"), g.label("lay")
        g.chain(f"[{i}:v]format=rgba,setpts=PTS-STARTPTS+{a:.3f}/TB,fade=t=in:st={a:.3f}:d=0.2:alpha=1,"
                f"fade=t=out:st={max(a, b - 0.2):.3f}:d=0.2:alpha=1[{lbl}]")
        g.chain(f"[{base}][{lbl}]overlay=0:0:format=auto:eof_action=pass:enable='between(t,{a:.3f},{b:.3f})'[{out}]")
        base = out
    return base


def build_callouts(p: dict, g: Graph, base: str, tm: TimeMap, W: int, H: int, fps: float, work: Path) -> str:
    """Important words in stylish boxes beside the presenter (one transparent overlay video for all of them)."""
    import hashlib
    import json as _json
    brand = config.load_settings()["brand"]
    items = []
    for ov in p.get("overlays", []):
        if ov.get("type") != "callout" or not ov.get("enabled", True) or not ov.get("text"):
            continue
        rs = tm.range_to_out(float(ov["s"]), float(ov["e"]))
        if rs:
            items.append({"s": rs[0][0], "e": max(rs[-1][1], rs[0][0] + 1.6), "text": ov["text"], "style": ov.get("style"),
                          "x": float(ov.get("x", 0.78)), "y": float(ov.get("y", 0.3))})
    if not items:
        return base
    t0 = max(0.0, min(i["s"] for i in items) - 0.1)
    t1 = max(i["e"] for i in items) + 0.1
    rel = [dict(i, s=i["s"] - t0, e=i["e"] - t0) for i in items]
    key = hashlib.sha1(_json.dumps([rel, W, H, fps, brand.get("colors")], sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:12]
    mov = work / "motion" / f"co_{key}.mov"
    if not mov.exists():
        motion.render_callouts(rel, t1 - t0, W, H, fps, brand, mov)
    i = g.add_input(["-i", str(mov)])
    lbl, out = g.label("co"), g.label("lay")
    g.chain(f"[{i}:v]format=rgba,setpts=PTS-STARTPTS+{t0:.3f}/TB[{lbl}]")
    g.chain(f"[{base}][{lbl}]overlay=0:0:format=auto:eof_action=pass:enable='between(t,{t0:.3f},{t1:.3f})'[{out}]")
    return out


def face_crop(g: Graph, lbl_in: str, face: dict, tw: int, th: int, plan_args: dict, work: Path, name: str) -> str:
    """Scale the (selected) face stream to cover tw x th and crop a window that follows the face."""
    fi = face["probe"]
    fw, fh = fi.get("width", 1920), fi.get("height", 1080)
    sc = max(tw / fw, th / fh)
    sw, sh = even(fw * sc), even(fh * sc)
    track = plan_args.get("track") or []
    if track:
        plan = graphics.crop_plan(track, plan_args["keep"], plan_args["to_src"], sw, sh, tw, th)
    else:
        fc = face.get("face") or {"cx": 0.5, "cy": 0.42}
        plan = {"static": (int(min(max(0, fc["cx"] * sw - tw / 2), sw - tw)) // 2 * 2,
                           int(min(max(0, fc["cy"] * sh - th * 0.4), sh - th)) // 2 * 2)}
    out = g.label("fc")
    if "static" in plan:
        x, y = plan["static"]
        g.chain(f"[{lbl_in}]scale={sw}:{sh}:flags=bicubic,crop={tw}:{th}:{x}:{y}[{out}]")
    else:
        cmd = graphics.write_sendcmd(plan, name, work / f"{name}.cmd")
        x, y = plan["start"]
        g.chain(f"[{lbl_in}]scale={sw}:{sh}:flags=bicubic,sendcmd=f='{ass_path_escape(cmd)}',"
                f"crop@{name}=w={tw}:h={th}:x={x}:y={y}[{out}]")
    return out


def build_video(p: dict, g: Graph, keep: list[tuple[float, float]], tm: TimeMap, W: int, H: int, fps: float,
                work: Path, outro_rng: tuple[float, float] | None, outro_info: dict | None, job=None,
                geo_out: dict | None = None) -> str:
    s = config.load_settings()
    brand = s["brand"]
    m = project.master(p)
    bg = (p.get("brand", {}).get("bg") or brand["colors"]["bg"]).lstrip("#")
    scale = H / 1080
    sel = select_expr(keep, fps)
    geo: dict = geo_out if geo_out is not None else {}

    mi = m["probe"]
    sc_cfg = p.get("screen") or {}
    is_screen = m.get("role") == "screen" or (m.get("role") in ("main", "", None) and not (m.get("face") or {}).get("found"))
    tb = screen.taskbar_px(p, mi.get("height", 1080)) if is_screen else 0
    window = sc_cfg.get("style", "window") == "window" and is_screen
    src_w, src_h = mi.get("width", 1920), max(2, mi.get("height", 1080) - tb)
    if window:
        wx, wy, ww, wh = screen.window_box(W, H, src_w, src_h, float(sc_cfg.get("margin", 0.04)))
    else:
        wx, wy, ww, wh = 0, 0, W, H
    geo["window"] = (wx, wy, ww, wh)
    zs = []
    yk = mi.get("height", 1080) / max(1, src_h)  # zoom targets are stored in full-frame coordinates
    for z in p.get("zooms", []):
        if not z.get("enabled", True):
            continue
        rs = tm.range_to_out(float(z["s"]), float(z["e"]))
        if rs and rs[-1][1] - rs[0][0] > 0.6:
            zy = min(0.98, float(z.get("y", 0.5)) * yk)
            zs.append((rs[0][0], rs[-1][1], max(1.05, min(3.0, float(z.get("z", 1.6)))), float(z.get("x", 0.5)), zy))
    zs.sort()
    merged = []
    for z in zs:
        if merged and z[0] < merged[-1][1] - 0.02:
            # overlapping after cuts: keep the later one from where the previous ends (the camera pans across)
            if z[1] - merged[-1][1] < 1.0:
                continue
            z = (merged[-1][1],) + tuple(z[1:])
        elif merged and z[0] < merged[-1][1]:
            z = (merged[-1][1],) + tuple(z[1:])
        merged.append(z)
    geo["zooms_out"] = merged
    # Zoom is computed on a 2x supersampled picture taken straight from the source (detail kept, and zoompan's
    # whole-pixel rounding becomes half an output pixel -> no wobble during the move).
    ss = 2 if merged else 1
    i0 = g.add_input(["-i", m["path"]])
    scr = g.label("scr")
    crop = f"crop=iw:ih-{int(tb)}:0:0," if tb else ""
    head = f"[{i0}:v]setpts=PTS-STARTPTS,fps={fps:.5f},select='{sel}',setpts=N/{fps:.5f}/TB,{crop}"
    if window:
        g.chain(head + f"scale={even(ww * ss)}:{even(wh * ss)}:flags=lanczos,setsar=1[{scr}]")
    else:
        g.chain(head + f"scale={W * ss}:{H * ss}:force_original_aspect_ratio=decrease:flags=lanczos,"
                f"pad={W * ss}:{H * ss}:(ow-iw)/2:(oh-ih)/2:color=0x{bg},setsar=1[{scr}]")
    base = scr
    if merged:
        Z, X, Y = zoom_path(merged, fps, ramp=0.6)
        zl = g.label("zm")
        ow_, oh_ = (ww, wh) if window else (W, H)
        g.chain(f"[{base}]zoompan=z='{Z}':x='{X}':y='{Y}':d=1:s={ow_}x{oh_}:fps={fps:.5f}[{zl}]")
        base = zl
    if window:
        bgp = screen.background(W, H, brand.get("colors", {}), work / "bg.png")
        bi = g.add_input(["-loop", "1", "-framerate", f"{fps:.5f}", "-t", f"{tm.duration + 1:.3f}", "-i", str(bgp)])
        bgl = g.label("bg")
        g.chain(f"[{bi}:v]format=yuv420p,setsar=1[{bgl}]")
        fa = screen.window_assets(ww, wh, int(int(sc_cfg.get("radius", 26)) * H / 1080), work)
        geo["window_assets"] = fa
        base = _framed(g, bgl, base, fa, wx, wy, None)

    # teaser / example clips from other moments of the screen recording, shown in the window
    for ov in p.get("overlays", []):
        if ov.get("type") != "clip" or not ov.get("enabled", True):
            continue
        rs = tm.range_to_out(float(ov["s"]), float(ov["e"]))
        if not rs:
            continue
        a, b_ = rs[0][0], rs[-1][1]
        d = b_ - a
        ci = g.add_input(["-ss", f"{max(0.0, float(ov['source_s'])):.3f}", "-t", f"{d + 0.3:.3f}", "-i", m["path"]])
        cl = g.label("clip")
        g.chain(f"[{ci}:v]fps={fps:.5f},{crop}scale={ww}:{wh}:flags=bicubic,setsar=1,setpts=PTS-STARTPTS+{a:.3f}/TB[{cl}]")
        if window:
            base = _framed(g, base, cl, {"mask": geo["window_assets"]["mask"]}, wx, wy, f"between(t,{a:.3f},{b_:.3f})")
        else:
            o = g.label("lay")
            g.chain(f"[{base}][{cl}]overlay={wx}:{wy}:eof_action=pass:enable='between(t,{a:.3f},{b_:.3f})'[{o}]")
            base = o
        if ov.get("label"):
            pill = textrender.pill(str(ov["label"]), bg=brand["colors"].get("primary", "#FFD400"), color="#1A1033",
                                   size=int(46 * H / 1080))
            pp = work / f"clip_{ov['id']}.png"
            pill.save(pp)
            base = g.overlay_png(base, pp, f"{wx + ww // 2}-w/2", f"{wy + int(30 * H / 1080)}", f"between(t,{a:.3f},{b_:.3f})")

    face = project.role_source(p, "face")
    layout = p.get("layout", {})
    mode = layout.get("mode", "pip")
    full_face = _out_ranges(tm, layout.get("face_ranges", []))
    if outro_rng:
        full_face = full_face + [outro_rng]
    if face and face["id"] != m["id"] and face["probe"].get("has_video") and mode != "screen":
        i1 = g.add_input(["-i", face["path"]])
        pad, fexpr, ferr = face_select(keep, project.face_time_fn(p), fps)
        geo["face_sync_err"] = ferr
        pre = "setpts=PTS-STARTPTS" + (f",tpad=start_duration={pad:.4f}:start_mode=clone" if pad else "")
        fsel = g.label("fsel")
        # fps on timestamps = constant frame rate even for variable-frame-rate phone recordings
        g.chain(f"[{i1}:v]{pre},fps={fps:.5f},select='{fexpr}',setpts=N/{fps:.5f}/TB,setsar=1[{fsel}]")
        track = []
        try:
            track = graphics.track_source(face["path"], face["probe"]["duration"],
                                          project.cache_dir(p["id"]) / f"facetrack_{face['id']}.json",
                                          job.sub(0, 1) if job else None)
        except Exception as e:  # noqa: BLE001
            log.warning("face tracking unavailable: %s", e)
        plan_args = {"track": track, "keep": keep, "to_src": project.face_time_fn(p)}
        screen_only = _out_ranges(tm, layout.get("screen_ranges", []))
        need_full = bool(full_face) or mode == "face"
        uses = (1 if mode in ("pip", "side") else 0) + (1 if need_full else 0)
        splits = [g.label("fs") for _ in range(max(1, uses))]
        if uses > 1:
            g.chain(f"[{fsel}]split={uses}" + "".join(f"[{x}]" for x in splits))
        else:
            splits = [fsel]
        if mode == "side":
            sw_ = even(W * 0.66)
            left = g.label("sl")
            g.chain(f"[{base}]scale={sw_}:-2,pad={W}:{H}:{even(W * 0.02)}:(oh-ih)/2:color=0x{bg}[{left}]")
            right = face_crop(g, splits[0], face, W - sw_ - even(W * 0.06), even(H * 0.8), plan_args, work, "fside")
            fa = textrender.frame_assets(W - sw_ - even(W * 0.06), even(H * 0.8), 26 * scale, work, "side",
                                         border=int(3 * scale), border_color=brand["colors"].get("primary", "#FFD400"))
            base = _framed(g, left, right, fa, sw_ + even(W * 0.04), even(H * 0.1), None)
        elif mode == "pip":
            pip = layout.get("pip", {})
            shape = pip.get("shape", "portrait")
            size = float(pip.get("size", 0.2 if shape == "portrait" else 0.24))
            pw = even(W * size)
            ph = {"circle": pw, "square": pw, "wide": even(pw * 9 / 16), "portrait": even(pw * 4 / 3)}.get(shape, even(pw * 3 / 4))
            crop = face_crop(g, splits[0], face, pw, ph, plan_args, work, "fpip")
            fa = textrender.frame_assets(pw, ph, pw * 0.08, work, "pip", circle=(shape == "circle"), border=int(3 * scale),
                                         border_color="#FFFFFF")
            margin = int(W * float(pip.get("margin", 0.025)))
            corner = pip.get("corner", "bottom-right")
            x = margin if "left" in corner else W - pw - margin
            y = margin if "top" in corner else H - ph - margin
            hide = full_face + screen_only
            en = f"not({between_any(hide)})" if hide else None
            base = _framed(g, base, crop, fa, x, y, en)
        if need_full:
            full = face_crop(g, splits[-1], face, W, H, plan_args, work, "ffull")
            out = g.label("ff")
            en = "1" if mode == "face" else between_any(full_face)
            g.chain(f"[{base}][{full}]overlay=0:0:eof_action=pass:enable='{en}'[{out}]")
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
        ii = g.add_input(["-loop", "1", "-t", f"{b + 1:.3f}", "-i", asset["path"]] if ov["type"] == "image" else ["-i", asset["path"]])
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
        en = f":enable='not({between_any([outro_rng])})'" if outro_rng else ""
        g.chain(f"[{base}][{ll}]overlay={x}:{y}:shortest=1{en}[{out}]")
        base = out

    base = build_text_layers(p, g, base, tm, W, H, fps, work)
    base = build_keywords(p, g, base, tm, W, H, fps, work, geo)
    base = build_motion(p, g, base, tm, W, H, fps, work, job.sub(0, 0.6) if job else None)
    base = build_callouts(p, g, base, tm, W, H, fps, work)
    base = build_subtitles(p, g, base, tm, W, H, fps, work, job.sub(0.6, 1) if job else None)

    if outro_rng and outro_info:
        oi = g.add_input(["-framerate", f"{fps:.5f}", "-start_number", "0", "-i", outro_info["pattern"]])
        ol, out = g.label("outro"), g.label("lay")
        g.chain(f"[{oi}:v]format=rgba,setpts=PTS-STARTPTS+{outro_rng[0]:.3f}/TB[{ol}]")
        g.chain(f"[{base}][{ol}]overlay=0:{outro_info['y']}:format=auto:eof_action=pass[{out}]")
        base = out
    out = g.label("vmain")
    g.chain(f"[{base}]format=yuv420p,trim=duration={tm.duration:.4f}[{out}]")
    return out


def _framed(g: Graph, base: str, video: str, fa: dict, x: int, y: int, enable: str | None) -> str:
    """Shadow -> rounded (alphamerge) video -> border, all at (x, y)."""
    en = f":enable='{enable}'" if enable else ""
    if fa.get("shadow"):
        si = g.add_input(["-i", str(fa["shadow"])])
        o = g.label("sh")
        pad = fa["shadow_pad"]
        g.chain(f"[{base}][{si}:v]overlay={x - pad}:{y - pad}:format=auto{en}[{o}]")
        base = o
    mi = g.add_input(["-i", str(fa["mask"])])
    pm, pa = g.label("pm"), g.label("pa")
    g.chain(f"[{mi}:v]format=gray[{pm}];[{video}]format=yuva420p[{pa}0];[{pa}0][{pm}]alphamerge[{pa}]")
    o = g.label("pip")
    g.chain(f"[{base}][{pa}]overlay={x}:{y}:eof_action=pass{en}[{o}]")
    base = o
    if fa.get("border"):
        bi = g.add_input(["-i", str(fa["border"])])
        o = g.label("bd")
        g.chain(f"[{base}][{bi}:v]overlay={x}:{y}:format=auto{en}[{o}]")
        base = o
    return base


def add_intro(p: dict, g: Graph, vmain: str, audio_idx: int, W: int, H: int, fps: float) -> tuple[str, str, float]:
    s = config.load_settings()["brand"]
    pb = p.get("brand", {})
    ma = g.label("ma")
    g.chain(f"[{audio_idx}:a]aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo[{ma}]")
    if not (pb.get("use_intro") and s.get("intro") and Path(s["intro"]).exists()):
        return vmain, ma, 0.0
    bg = (pb.get("bg") or "#000000").lstrip("#")
    info = probe(s["intro"])
    ii = g.add_input(["-i", s["intro"]])
    v, a = g.label("bv"), g.label("ba")
    g.chain(f"[{ii}:v]scale={W}:{H}:force_original_aspect_ratio=decrease,pad={W}:{H}:(ow-iw)/2:(oh-ih)/2:color=0x{bg},"
            f"fps={fps:.5f},setsar=1,format=yuv420p,setpts=PTS-STARTPTS[{v}]")
    if info.get("has_audio"):
        g.chain(f"[{ii}:a]aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo,asetpts=PTS-STARTPTS[{a}]")
    else:
        g.chain(f"anullsrc=r=48000:cl=stereo,atrim=0:{info['duration']:.3f}[{a}]")
    vo, ao = g.label("vcat"), g.label("acat")
    g.chain(f"[{v}][{a}][{vmain}][{ma}]concat=n=2:v=1:a=1[{vo}][{ao}]")
    return vo, ao, info["duration"]


def render(p: dict, job, out_path: Path | None = None, preview: bool = False) -> dict:
    t0 = time.time()
    m = project.master(p)
    info = m["probe"]
    exp = dict(config.load_settings()["export"])
    exp.update(p.get("export", {}))
    res = 540 if preview else int(exp.get("resolution", 1080))
    fps = target_fps(info, exp.get("fps", 0))
    W, H = canvas_for(info, res, exp.get("aspect"))
    keep = project_keep(p, info, fps)
    tm = TimeMap(keep)
    work = project.cache_dir(p["id"]) / ("render_preview" if preview else "render")
    work.mkdir(parents=True, exist_ok=True)
    job.update(0.01, "آماده‌سازی رندر")

    rng = outro_range(p, tm.duration, tm)
    oinfo = None
    if rng:
        job.update(0.02, "ساخت انیمیشن اوترو")
        from .director import outro_icon_times
        oinfo = outro.build(W, H, fps, rng[1] - rng[0], config.load_settings()["brand"], work / "outro",
                            lang_fa=(p.get("transcript") or {}).get("language", "fa") == "fa",
                            times=outro_icon_times(p, tm, rng[0], tm.duration))
    pops = keyword_times(p, tm) if p.get("sfx", "pop") == "pop" else []
    voice = build_audio(p, keep, work, job, tm.duration, oinfo, rng[0] if rng else 0.0, pops)
    job.update(0.24, "ساخت لایه‌های تصویر")
    g = Graph()
    geo_last: dict = {}
    vmain = build_video(p, g, keep, tm, W, H, fps, work, rng, oinfo, job.sub(0.24, 0.3), geo_out=geo_last)
    ai = g.add_input(["-i", str(voice)])
    vout, aout, extra = add_intro(p, g, vmain, ai, W, H, fps)
    script = work / "graph.txt"
    script.write_text(g.script(), "utf-8")

    out_dir = Path(exp.get("output_dir") or (Path(m["path"]).parent))
    if preview:  # previews stay inside the project, not in the user's video folder
        out_dir = work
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
    total = tm.duration + extra

    def args_for(e: str) -> list[str]:
        venc = ["-c:v", "libx264", "-preset", "ultrafast", "-crf", "28", "-pix_fmt", "yuv420p"] if preview \
            else encoder_args(e, exp.get("quality", "high"), fps)
        return g.input_args() + filter_script_args(script) + ["-map", f"[{vout}]", "-map", f"[{aout}]"] + venc + [
            "-r", f"{fps:.5f}", "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-movflags", "+faststart",
            "-t", f"{total:.4f}", str(out_path)]

    try:
        run_ffmpeg(args_for(enc), job.sub(0.3, 1.0), total, "رندر ویدیو")
    except RuntimeError:
        if enc == "libx264" or preview:
            raise
        log.warning("hardware encoder failed, retrying with libx264")
        enc = "libx264"
        run_ffmpeg(args_for(enc), job.sub(0.3, 1.0), total, "رندر ویدیو (نرم‌افزاری)")
    if not preview:
        safe_unlink(work / "voice_cut.wav", work / "voice_enh.wav")
        for f in (work / "subs").glob("s*.png"):
            f.unlink(missing_ok=True)
        for f in (work / "outro").glob("o_*.png"):
            f.unlink(missing_ok=True)
        mdir = work / "motion"
        if mdir.exists():  # keep only the last 12 rendered motion segments (cache)
            for f in sorted(mdir.glob("mg_*.mp4"), key=lambda x: x.stat().st_mtime)[:-12]:
                f.unlink(missing_ok=True)
    return {"path": str(out_path), "duration": round(total, 2), "original": round(info["duration"], 2),
            "removed": round(info["duration"] - tm.duration, 2), "encoder": enc, "width": W, "height": H,
            "seconds": round(time.time() - t0, 1), "preview": preview, "time": time.time(),
            "outro": list(rng) if rng else None, "intro": round(extra, 3), "voice": str(voice),
            "voice_clean": str(work / "voice_enh.wav") if (work / "voice_enh.wav").exists() else None,
            "face_sync_err": round(float(geo_last.get("face_sync_err", 0.0)), 3)}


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


__all__ = ["render", "proxy", "canvas_for", "target_fps", "project_keep", "Graph", "even", "face_crop", "_framed",
           "add_text_overlay"]
