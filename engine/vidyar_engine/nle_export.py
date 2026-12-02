"""Export the cut timeline to Premiere Pro / DaVinci Resolve (FCP7 XML), Final Cut Pro (FCPXML) and EDL."""
from __future__ import annotations

from pathlib import Path
from urllib.parse import quote
from xml.sax.saxutils import escape

from . import project, render


def _url(path: str) -> str:
    p = Path(path).resolve().as_posix()
    if not p.startswith("/"):
        p = "/" + p
    return "file://localhost" + quote(p)


def _timebase(fps: float) -> tuple[int, bool]:
    if abs(fps - 29.97) < 0.02:
        return 30, True
    if abs(fps - 59.94) < 0.02:
        return 60, True
    if abs(fps - 23.976) < 0.02:
        return 24, True
    return int(round(fps)), False


def _clips(p: dict):
    m = project.master(p)
    info = m["probe"]
    fps = render.target_fps(info)
    keep = render.project_keep(p, info, fps)
    return m, info, fps, keep


def to_xmeml(p: dict) -> str:
    m, info, fps, keep = _clips(p)
    tb, ntsc = _timebase(fps)
    face = project.role_source(p, "face")
    audio_src = project.source(p, p.get("audio_source")) or m
    ff = project.face_time_fn(p)
    dur_frames = int(round(info["duration"] * fps))

    def file_el(src: dict, fid: str) -> str:
        pi = src["probe"]
        return (f"<file id=\"{fid}\"><name>{escape(src['name'])}</name><pathurl>{_url(src['path'])}</pathurl>"
                f"<rate><timebase>{tb}</timebase><ntsc>{'TRUE' if ntsc else 'FALSE'}</ntsc></rate>"
                f"<duration>{int(round(pi['duration'] * fps))}</duration><media>"
                + (f"<video><samplecharacteristics><width>{pi.get('width', 1920)}</width><height>{pi.get('height', 1080)}</height></samplecharacteristics></video>" if pi.get("has_video") else "")
                + ("<audio><channelcount>2</channelcount></audio>" if pi.get("has_audio") else "") + "</media></file>")

    def clipitem(cid: str, src: dict, fid: str, start: int, end: int, src_in: int, src_out: int, first: set, kind: str) -> str:
        f = file_el(src, fid) if fid not in first else f"<file id=\"{fid}\"/>"
        first.add(fid)
        extra = "<sourcetrack><mediatype>audio</mediatype><trackindex>1</trackindex></sourcetrack>" if kind == "audio" else ""
        return (f"<clipitem id=\"{cid}\"><name>{escape(src['name'])}</name><duration>{int(round(src['probe']['duration'] * fps))}</duration>"
                f"<rate><timebase>{tb}</timebase><ntsc>{'TRUE' if ntsc else 'FALSE'}</ntsc></rate>"
                f"<start>{start}</start><end>{end}</end><in>{src_in}</in><out>{src_out}</out>{f}{extra}</clipitem>")

    v1, v2, a1 = [], [], []
    seen: set = set()
    pos = 0
    for i, (a, b) in enumerate(keep):
        fa, fb = int(round(a * fps)), int(round(b * fps))
        ln = fb - fa
        v1.append(clipitem(f"v1-{i}", m, "file-m", pos, pos + ln, fa, fb, seen, "video"))
        if face and face["id"] != m["id"]:
            ia, ib = int(round(ff(a) * fps)), int(round(ff(a) * fps)) + ln
            if ia >= 0:
                v2.append(clipitem(f"v2-{i}", face, "file-f", pos, pos + ln, ia, ib, seen, "video"))
        if audio_src["id"] == m["id"]:
            a1.append(clipitem(f"a1-{i}", m, "file-m", pos, pos + ln, fa, fb, seen, "audio"))
        else:
            ia = int(round(ff(a) * fps))
            if ia >= 0:
                a1.append(clipitem(f"a1-{i}", audio_src, "file-f", pos, pos + ln, ia, ia + ln, seen, "audio"))
        pos += ln
    W, H = render.canvas_for(info, int(p.get("export", {}).get("resolution", 1080)))
    tracks_v = f"<track>{''.join(v1)}</track>" + (f"<track>{''.join(v2)}</track>" if v2 else "")
    return ("<?xml version=\"1.0\" encoding=\"UTF-8\"?>\n<!DOCTYPE xmeml>\n<xmeml version=\"5\"><sequence id=\"seq-1\">"
            f"<name>{escape(p['name'])}</name><duration>{pos}</duration>"
            f"<rate><timebase>{tb}</timebase><ntsc>{'TRUE' if ntsc else 'FALSE'}</ntsc></rate><media>"
            f"<video><format><samplecharacteristics><width>{W}</width><height>{H}</height></samplecharacteristics></format>{tracks_v}</video>"
            f"<audio><track>{''.join(a1)}</track></audio></media></sequence></xmeml>\n") if dur_frames else ""


def to_fcpxml(p: dict) -> str:
    m, info, fps, keep = _clips(p)
    tb, ntsc = _timebase(fps)
    num, den = (1001, tb * 1000) if ntsc else (1, tb)

    def t(frames: int) -> str:
        return f"{frames * num}/{den}s"

    W, H = render.canvas_for(info, int(p.get("export", {}).get("resolution", 1080)))
    dur = int(round(info["duration"] * fps))
    clips, pos = [], 0
    for a, b in keep:
        fa, fb = int(round(a * fps)), int(round(b * fps))
        clips.append(f"<asset-clip ref=\"r2\" offset=\"{t(pos)}\" start=\"{t(fa)}\" duration=\"{t(fb - fa)}\" name=\"{escape(m['name'])}\"/>")
        pos += fb - fa
    return ("<?xml version=\"1.0\" encoding=\"UTF-8\"?>\n<!DOCTYPE fcpxml>\n<fcpxml version=\"1.10\"><resources>"
            f"<format id=\"r1\" frameDuration=\"{t(1)}\" width=\"{W}\" height=\"{H}\"/>"
            f"<asset id=\"r2\" name=\"{escape(m['name'])}\" start=\"0s\" duration=\"{t(dur)}\" hasVideo=\"1\" hasAudio=\"1\" format=\"r1\">"
            f"<media-rep kind=\"original-media\" src=\"{_url(m['path'])}\"/></asset></resources>"
            f"<library><event name=\"Vidyar\"><project name=\"{escape(p['name'])}\"><sequence format=\"r1\" duration=\"{t(pos)}\">"
            f"<spine>{''.join(clips)}</spine></sequence></project></event></library></fcpxml>\n")


def to_edl(p: dict) -> str:
    m, info, fps, keep = _clips(p)
    tb, _ = _timebase(fps)

    def tc(frames: int) -> str:
        f = frames % tb
        s = frames // tb
        return f"{s // 3600:02d}:{(s // 60) % 60:02d}:{s % 60:02d}:{f:02d}"

    lines = [f"TITLE: {p['name']}", "FCM: NON-DROP FRAME", ""]
    pos = 0
    for i, (a, b) in enumerate(keep, 1):
        fa, fb = int(round(a * fps)), int(round(b * fps))
        lines.append(f"{i:03d}  AX       AA/V  C        {tc(fa)} {tc(fb)} {tc(pos)} {tc(pos + fb - fa)}")
        lines.append(f"* FROM CLIP NAME: {m['name']}")
        pos += fb - fa
    return "\n".join(lines) + "\n"


def export(p: dict, fmt: str, out_dir: Path | None = None) -> Path:
    m = project.master(p)
    out_dir = out_dir or Path(p.get("export", {}).get("output_dir") or Path(m["path"]).parent)
    stem = Path(m["path"]).stem
    if fmt == "fcpxml":
        path, data = out_dir / f"{stem}_vidyar.fcpxml", to_fcpxml(p)
    elif fmt == "edl":
        path, data = out_dir / f"{stem}_vidyar.edl", to_edl(p)
    else:
        path, data = out_dir / f"{stem}_vidyar_premiere_resolve.xml", to_xmeml(p)
    path.write_text(data, "utf-8")
    return path
