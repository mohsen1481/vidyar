"""YouTube -> Reels/Shorts: pick strong self-contained moments and render 9:16 clips."""
from __future__ import annotations

import logging
import re
import uuid
from pathlib import Path

from . import config, cutter, graphics, project, render
from .audio import assemble, enhance_voice
from .config import fonts_dir
from .ffmpeg_utils import ass_path_escape, encoder_args, extract_audio, run_ffmpeg, working_encoder
from .jobs import UserError
from .llm import LLM
from .smart import _output_sentences
from .subtitles import AssDoc, add_subtitles, build_cues

log = logging.getLogger("vidyar.reels")

HOT_WORDS = ["نکته", "مهم", "رایگان", "ترفند", "حتما", "حتماً", "اشتباه", "راز", "بهترین", "سریع", "فقط", "هیچ‌کس", "جالب",
             "secret", "free", "best", "mistake", "trick", "never", "always"]


def _windows(sents: list[dict], min_s: float, max_s: float) -> list[tuple[int, int, float]]:
    out = []
    for i in range(len(sents)):
        for j in range(i, len(sents)):
            d = sents[j]["oe"] - sents[i]["os"]
            if d > max_s:
                break
            if d >= min_s:
                out.append((i, j, d))
    return out


def _heuristic_score(text: str, dur: float) -> float:
    sc = 0.0
    sc += 2.0 * text.count("؟") + 2.0 * text.count("?")
    sc += 1.5 * len(re.findall(r"\d+|[۰-۹]+", text))
    sc += 2.5 * sum(text.count(w) for w in HOT_WORDS)
    wps = len(text.split()) / max(1, dur)
    sc += min(3.0, wps)
    return sc


def suggest(p: dict, job, count: int = 3, use_ai: bool = True) -> dict:
    rs = p["reels"]["settings"]
    min_s, max_s = float(rs.get("min_seconds", 30)), float(rs.get("max_seconds", 58))
    sents, tm = _output_sentences(p)
    if not sents:
        raise UserError("اول ویدیو را کات خودکار کنید تا متن آن موجود باشد.")
    if tm.duration < min_s:
        min_s = max(5.0, tm.duration * 0.6)
    cands = []
    if use_ai:
        llm = LLM()
        numbered = "\n".join(f"{s['i']}: ({s['oe'] - s['os']:.1f}s) {s['text']}" for s in sents)[:70000]
        job.update(0.2, "انتخاب بهترین بخش‌ها با هوش مصنوعی")
        res = llm.chat_json(
            "You are a viral short-form video editor (Instagram Reels, YouTube Shorts, TikTok).",
            f"From the numbered sentences of a tutorial pick the {count} best standalone clips. Each clip is a continuous range "
            f"of sentences [start..end], total {min_s:.0f}-{max_s:.0f} seconds, must start at a natural beginning and END ON A "
            "COMPLETE SENTENCE, be understandable without context, and have a strong hook. Optionally give a 'hook' sentence index "
            "(the most engaging line, max 6 s, from inside or near the clip) to show first. Also a 2-4 word topic title in the "
            "transcript language. Clips must not overlap. JSON: {\"clips\":[{\"start\":i,\"end\":j,\"hook\":k|null,"
            "\"title\":\"\",\"score\":1-10,\"reason\":\"\"}]}\n\n" + numbered, max_tokens=2000)
        for c in (res.get("clips", []) if isinstance(res, dict) else []):
            try:
                i, j = int(c["start"]), int(c["end"])
            except Exception:
                continue
            if not (0 <= i <= j < len(sents)):
                continue
            hk = c.get("hook")
            hk = int(hk) if isinstance(hk, (int, float)) and 0 <= int(hk) < len(sents) else None
            cands.append(_make(sents, i, j, hk, str(c.get("title", "")), float(c.get("score", 5)), str(c.get("reason", "")),
                               max_s, rs.get("hook_first", True)))
    if not cands:
        wins = _windows(sents, min_s, max_s)
        scored = sorted(((_heuristic_score(" ".join(s["text"] for s in sents[i:j + 1]), d), i, j) for i, j, d in wins), reverse=True)
        used: list[tuple[int, int]] = []
        for sc, i, j in scored:
            if any(not (j < a or i > b) for a, b in used):
                continue
            used.append((i, j))
            title = " ".join(sents[i]["text"].split()[:3])
            cands.append(_make(sents, i, j, None, title, round(min(10, sc), 1), "انتخاب خودکار", max_s, False))
            if len(cands) >= count:
                break
    cands = [c for c in cands if c]
    p["reels"]["candidates"] = cands
    project.save(p)
    return {"candidates": cands}


def _make(sents, i, j, hook, title, score, reason, max_s, hook_first) -> dict | None:
    main = {"s": round(sents[i]["s"] - 0.08, 3), "e": round(sents[j]["e"] + 0.25, 3)}
    pieces = [main]
    dur = sents[j]["oe"] - sents[i]["os"]
    if hook_first and hook is not None and hook != i:
        h = sents[hook]
        hd = h["oe"] - h["os"]
        if hd <= 7:
            hpiece = {"s": round(h["s"] - 0.08, 3), "e": round(h["e"] + 0.2, 3)}
            if i <= hook <= j:
                # move the hook sentence to the front, cut it from its original place
                before = {"s": main["s"], "e": hpiece["s"]}
                after = {"s": hpiece["e"], "e": main["e"]}
                pieces = [hpiece] + [x for x in (before, after) if x["e"] - x["s"] > 0.3]
            elif dur + hd <= max_s:
                pieces = [hpiece, main]
                dur += hd
    return {"id": uuid.uuid4().hex[:8], "title": title.strip()[:40], "score": score, "reason": reason, "pieces": pieces,
            "duration": round(dur, 1), "text": " ".join(s["text"] for s in sents[i:j + 1])[:600]}


def _play_ranges(p: dict, cand: dict, fps: float) -> list[list[tuple[float, float]]]:
    """Kept (master) ranges per piece, honouring the project's cuts."""
    info = project.master(p)["probe"]
    keep = render.project_keep(p, info, fps)
    out = []
    for pc in cand["pieces"]:
        rs = []
        for a, b in keep:
            lo, hi = max(a, pc["s"]), min(b, pc["e"])
            if hi - lo >= 1.0 / fps:
                rs.append((round(lo * fps) / fps, round(hi * fps) / fps))
        if rs:
            out.append(rs)
    return out


def render_reel(p: dict, cand_id: str, job) -> dict:
    cand = next((c for c in p["reels"]["candidates"] if c["id"] == cand_id), None)
    if not cand:
        raise UserError("پیشنهاد ریلز پیدا نشد")
    s = config.load_settings()
    rs = p["reels"]["settings"]
    brand = s["brand"]
    m = project.master(p)
    info = m["probe"]
    fps = render.target_fps(info)
    W, H = 1080, 1920
    groups = _play_ranges(p, cand, fps)
    if not groups:
        raise UserError("این بخش بعد از کات‌ها خالی است")
    flat = [r for g in groups for r in g]
    total = sum(b - a for a, b in flat)
    max_s = float(rs.get("max_seconds", 58))
    if total > max_s:  # trim at the last range boundary that fits (ends on a kept phrase)
        acc, keep_flat = 0.0, []
        for r in flat:
            if acc + (r[1] - r[0]) > max_s:
                break
            keep_flat.append(r)
            acc += r[1] - r[0]
        flat = keep_flat
        allowed = set(flat)
        groups = [[r for r in g if r in allowed] for g in groups]
        groups = [g for g in groups if g]
        total = acc
    work = project.cache_dir(p["id"]) / f"reel_{cand_id}"
    work.mkdir(parents=True, exist_ok=True)

    # ---- audio
    src = project.source(p, p.get("audio_source")) or m
    wav = extract_audio(src["path"], project.cache_dir(p["id"]) / f"a48_{src['id']}.wav", 48000, 1,
                        progress=job.sub(0, 0.1), duration=src["probe"]["duration"])
    a_off = float(src["probe"].get("av_offset", 0))
    if src["id"] != m["id"]:
        ff = project.face_time_fn(p)
        tmap = lambda t: ff(t) - a_off  # noqa: E731
    else:
        tmap = lambda t: t - a_off  # noqa: E731
    cut = work / "voice.wav"
    assemble(wav, flat, cut, tmap)
    voice = work / "voice_enh.wav"
    enhance_voice(cut, voice, p.get("audio", s["audio"]), job.sub(0.1, 0.25), total)

    # ---- subtitles (directly from words, in play order)
    words = (p.get("transcript") or {}).get("words", [])
    ow, off = [], 0.0
    for a, b in flat:
        for w in words:
            mid = (w["s"] + w["e"]) / 2
            if a <= mid <= b:
                ow.append({"w": w["w"], "s": off + max(0, w["s"] - a), "e": off + min(b - a, w["e"] - a)})
        off += b - a
    layout = rs.get("layout", "split")
    face = project.role_source(p, "face")
    if layout == "split" and not (face and face["id"] != m["id"]):
        layout = "crop" if (m.get("face") or {}).get("found") or m.get("role") in ("main", "face") else "blur"
    doc = AssDoc(W, H)
    sub_y = {"split": int(H * 0.465), "crop": int(H * 0.72), "blur": int(H * 0.76)}[layout]
    st = dict(p["subtitles"].get("style") or s["subtitle_style"])
    st.update({"font": rs.get("subtitle_font", "Lalezar"), "size": int(rs.get("subtitle_size", 74)), "karaoke": True,
               "max_chars": 26, "max_lines": 2, "outline": 4, "highlight": brand["colors"].get("primary", "#FFD400")})
    if ow:
        add_subtitles(doc, build_cues(ow, 26, 2, 3.2), st, 1.0, pos=(W // 2, sub_y))
    title = (cand.get("title") or p["reels"].get("topic") or "").strip()
    pill_png = None
    if title and layout == "split":
        doc.style("Pill", brand.get("title_font", "Lalezar"), 64, "#1A1A1A", "#000000", 0, 0, "#00000000", False, 5, 0, 0)
        doc.event(0, total + 1, "Pill", f"{{\\an5\\pos({W // 2},{int(H * 0.09)})}}\u200f{title}\u200f", layer=3, raw=True)
        pw = min(int(W * 0.8), 160 + 44 * len(title))
        pill_png = graphics.solid_pill(pw, 120, brand["colors"].get("primary", "#FFD400"), work / "pill.png")
    ass = doc.save(work / "reel.ass")

    # ---- video graph
    g = render.Graph()
    bg = (brand["colors"].get("bg") or "#24103F").lstrip("#")

    def piece_inputs(source: dict, tfn) -> list[str]:
        labels = []
        for gi, grp in enumerate(groups):
            a0, b0 = grp[0][0], grp[-1][1]
            st_ = max(0.0, tfn(a0))
            ii = g.add_input(["-ss", f"{st_:.3f}", "-t", f"{b0 - a0 + 0.5:.3f}", "-i", source["path"]])
            sel = "+".join(f"between(t,{a - a0:.4f},{b - a0 - 0.5 / fps:.4f})" for a, b in grp)
            lbl = g.label("pc")
            g.chain(f"[{ii}:v]setpts=PTS-STARTPTS,fps={fps:.5f},select='{sel}',setpts=N/{fps:.5f}/TB,setsar=1[{lbl}]")
            labels.append(lbl)
        if len(labels) == 1:
            return labels[0]
        out = g.label("cat")
        g.chain("".join(f"[{x}]" for x in labels) + f"concat=n={len(labels)}:v=1:a=0[{out}]")
        return out

    scr = piece_inputs(m, lambda t: t)
    bgl = g.label("bg")
    g.chain(f"color=c=0x{bg}:s={W}x{H}:r={fps:.5f}:d={total + 1:.3f}[{bgl}]")
    base = bgl
    if layout == "split":
        cw = render.even(W * 0.88)
        ch = render.even(cw * 9 / 16)
        cs = g.label("cs")
        g.chain(f"[{scr}]scale={cw}:{ch}:force_original_aspect_ratio=decrease,pad={cw}:{ch}:(ow-iw)/2:(oh-ih)/2:color=black,format=yuva420p[{cs}0]")
        mk = g.add_input(["-i", str(graphics.rounded_mask(cw, ch, 34, work / "cmask.png"))])
        g.chain(f"[{mk}:v]format=gray[{cs}m];[{cs}0][{cs}m]alphamerge[{cs}]")
        out = g.label("l")
        g.chain(f"[{base}][{cs}]overlay=(W-w)/2:{int(H * 0.13)}:shortest=1[{out}]")
        base = out
        fsrc = face
        ffn = project.face_time_fn(p)
        fl = piece_inputs(fsrc, ffn)
        fh = render.even(H * 0.48)
        fc = fsrc.get("face") or graphics.face_center(fsrc["path"], fsrc["probe"]["duration"], 8)
        fw0, fh0 = fsrc["probe"].get("width", 1920), fsrc["probe"].get("height", 1080)
        sc = max(W / fw0, fh / fh0)
        sw, sh = render.even(fw0 * sc), render.even(fh0 * sc)
        cx = int(min(max(0, fc["cx"] * sw - W / 2), sw - W))
        cy = int(min(max(0, fc["cy"] * sh - fh / 2.6), sh - fh))
        fm = g.add_input(["-i", str(graphics.rounded_mask(W, fh, 0, work / "fmask.png", feather_top=int(fh * 0.16)))])
        fl2 = g.label("fl")
        g.chain(f"[{fl}]scale={sw}:{sh},crop={W}:{fh}:{cx}:{cy},format=yuva420p[{fl2}0];[{fm}:v]format=gray[{fl2}m];"
                f"[{fl2}0][{fl2}m]alphamerge[{fl2}]")
        out = g.label("l")
        g.chain(f"[{base}][{fl2}]overlay=0:{H - fh}:eof_action=pass[{out}]")
        base = out
        if pill_png:
            pi = g.add_input(["-i", str(pill_png)])
            out = g.label("l")
            g.chain(f"[{base}][{pi}:v]overlay=(W-w)/2:{int(H * 0.09)}-h/2[{out}]")
            base = out
    elif layout == "crop":
        fc = m.get("face") or graphics.face_center(m["path"], info["duration"], 8)
        fw0, fh0 = info.get("width", 1920), info.get("height", 1080)
        sc = max(W / fw0, H / fh0)
        sw, sh = render.even(fw0 * sc), render.even(fh0 * sc)
        cx = int(min(max(0, fc["cx"] * sw - W / 2), sw - W))
        out = g.label("l")
        g.chain(f"[{scr}]scale={sw}:{sh},crop={W}:{H}:{cx}:0[{out}]")
        base = out
    else:  # blur
        a_, b_ = g.label("ba"), g.label("bb")
        g.chain(f"[{scr}]split=2[{a_}][{b_}]")
        bl = g.label("blur")
        g.chain(f"[{a_}]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},boxblur=30:3,eq=brightness=-0.15[{bl}]")
        fg = g.label("fg")
        g.chain(f"[{b_}]scale={W}:-2[{fg}]")
        out = g.label("l")
        g.chain(f"[{bl}][{fg}]overlay=0:(H-h)/2-{int(H * 0.06)}[{out}]")
        base = out
    out = g.label("sub")
    g.chain(f"[{base}]ass=filename='{ass_path_escape(ass)}':fontsdir='{ass_path_escape(fonts_dir())}',format=yuv420p,"
            f"trim=duration={total:.4f}[{out}]")
    ai = g.add_input(["-i", str(voice)])
    script = work / "graph.txt"
    script.write_text(g.script(), "utf-8")
    exp = p.get("export", {})
    out_dir = Path(exp.get("output_dir") or Path(m["path"]).parent)
    safe_title = re.sub(r"[^\w\-]+", "_", cand.get("title") or cand_id)[:30]
    dst = out_dir / f"{Path(m['path']).stem}_reel_{safe_title}.mp4"
    enc = working_encoder(exp.get("encoder", "auto"))
    from .ffmpeg_utils import filter_script_args
    args = g.input_args() + filter_script_args(script) + ["-map", f"[{out}]", "-map", f"{ai}:a"] + encoder_args(enc, "high", fps) + [
        "-r", f"{fps:.5f}", "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", "-t", f"{total:.4f}", str(dst)]
    try:
        run_ffmpeg(args, job.sub(0.25, 1.0), total, "رندر ریلز")
    except RuntimeError:
        if enc == "libx264":
            raise
        args = [a if a != enc else "libx264" for a in args]
        args = g.input_args() + filter_script_args(script) + ["-map", f"[{out}]", "-map", f"{ai}:a"] + encoder_args("libx264", "high", fps) + [
            "-r", f"{fps:.5f}", "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", "-t", f"{total:.4f}", str(dst)]
        run_ffmpeg(args, job.sub(0.25, 1.0), total, "رندر ریلز")
    res = {"path": str(dst), "duration": round(total, 2), "candidate": cand_id, "layout": layout}
    cand["render"] = res
    project.save(p)
    return res
