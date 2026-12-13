"""Step 5 - render + mix + finalize (build_voice.py, audio.py, run_render.sh, finalize.sh of the skill).

voice   screen-recording audio only, kept segments with 10 ms fades, silence where MG inserts play
mix     voice: highpass 75, afftdn nr=12 nf=-42, loudnorm I=-16  +  the user's music as a seamless loop (2 s crossfade)
        23.5 LU under the voice, faded in/out, muted (0.6 s ramps) under MG inserts and demo playback  +  the MG
        video's own audio at each insert  +  the user's bell on the bell pop. No whoosh. ONE ffmpeg graph.
video   600-frame chunks of the compositor; only chunks whose content changed are rendered again
final   concat + mux (+faststart), blackdetect, loudness, tail check (last word complete), contact sheet
"""
from __future__ import annotations

import hashlib
import json
import re
import wave
from pathlib import Path

import numpy as np

from .. import config, render as old_render
from ..ffmpeg_utils import ffmpeg_path, ffprobe_path
from ..jobs import UserError
from . import plan as P
from . import work

SR = 48000


def _h(x) -> str:
    return hashlib.sha1(json.dumps(x, sort_keys=True, default=str).encode()).hexdigest()[:12]


def build_voice(p: dict, tl: P.TL, job=None) -> Path:
    out = work.wd(p) / f"voice_cut_{_h(tl.segs)}.wav"
    if out.exists():
        return out
    src = work.a48(p, job)
    w = wave.open(str(src))
    n_all = w.getnframes()
    fade = int(0.010 * SR)
    ramp = np.linspace(0, 1, fade, dtype=np.float32)
    o = wave.open(str(out) + ".part", "wb")
    o.setnchannels(1)
    o.setsampwidth(2)
    o.setframerate(SR)
    for k in tl.segs:
        n = int(round(k["duration"] * SR))
        if k["kind"] == "mg":
            o.writeframes(np.zeros(n, np.int16).tobytes())
            continue
        s = int(round(k["source_from"] * SR))
        w.setpos(min(max(0, s), n_all))
        x = np.frombuffer(w.readframes(n), np.int16).astype(np.float32)
        if len(x) < n:
            x = np.pad(x, (0, n - len(x)))
        x[:fade] *= ramp
        x[-fade:] *= ramp[::-1]
        o.writeframes(np.clip(x, -32768, 32767).astype(np.int16).tobytes())
    o.close()
    w.close()
    Path(str(out) + ".part").replace(out)
    return out


def lufs(path) -> float | None:
    r = work.run([ffmpeg_path(), "-hide_banner", "-i", str(path), "-af", "ebur128", "-f", "null", "-"])
    v = re.findall(r"I:\s+(-?[\d.]+) LUFS", r.stderr.decode(errors="replace"))
    return float(v[-1]) if v else None


def music_loop(path: str, wd: Path) -> Path:
    out = wd / f"music_loop_{_h([path, Path(path).stat().st_mtime])}.wav"
    if out.exists():
        return out
    r = work.run([ffmpeg_path(), "-v", "error", "-i", path, "-ac", "2", "-ar", str(SR), "-f", "f32le", "-"])
    m = np.frombuffer(r.stdout, np.float32).reshape(-1, 2)
    xf = 2 * SR
    if len(m) > 3 * xf:   # seamless loop: 2 s crossfade of the tail into the head
        rr = np.linspace(0, 1, xf, dtype=np.float32)[:, None]
        L = m[xf:].copy()
        L[-xf:] = m[-xf:] * (1 - rr) + m[:xf] * rr
    else:
        L = m.copy()
    del m
    w = wave.open(str(out), "wb")
    w.setnchannels(2)
    w.setsampwidth(2)
    w.setframerate(SR)
    w.writeframes((np.clip(L, -1, 1) * 32767).astype(np.int16).tobytes())
    w.close()
    return out


def bell_sound(p: dict, wd: Path) -> Path:
    b = old_render.bell_path(p) or config.get("brand.bell_sound") or ""
    if b and Path(b).exists():
        return Path(b)
    from ..audio import synth_bell
    return synth_bell(wd / "bell_default.wav")


def mix(p: dict, tl: P.TL, voice: Path, job=None) -> Path:
    mt = P.ensure(p)
    pl = mt["plan"]
    wd = work.wd(p)
    TT = (sum(int(round(k["duration"] * P.FPS)) for k in tl.segs) + P.TAILF) / P.FPS
    music = old_render.music_path(p)
    bell = bell_sound(p, wd)
    key = _h([voice.name, music, str(bell), pl["outro"], pl.get("protect"), pl.get("mg_file"), pl.get("music_under"), TT])
    out = wd / f"mix_{key}.m4a"
    if out.exists():
        return out
    vp = wd / f"voice_proc_{voice.stem}.wav"
    if not vp.exists():
        r = work.run([ffmpeg_path(), "-v", "error", "-y", "-i", str(voice), "-af", "highpass=f=75,afftdn=nr=12:nf=-42:tn=1,loudnorm=I=-16:TP=-1.5:LRA=11",
                      "-ar", str(SR), "-ac", "1", str(vp)], job)
        if r.returncode:
            raise UserError("پردازش صدا ناموفق بود: " + r.stderr.decode(errors="replace")[-300:])
    MG_T = [(k["timeline_at"], k["timeline_at"] + k["duration"]) for k in tl.segs if k["kind"] == "mg"]
    mga = None
    if MG_T and pl.get("mg_file"):
        mga = wd / f"mg_audio_{_h(pl['mg_file'])}.wav"
        if not mga.exists():
            work.run([ffmpeg_path(), "-v", "error", "-y", "-i", pl["mg_file"], "-vn", "-af",
                      f"loudnorm=I=-18:TP=-2:LRA=11,afade=t=out:st={float(pl['mg_dur']) - 0.4:.2f}:d=0.4", "-ar", str(SR), "-ac", "2", str(mga)], job)
        if not mga.exists():
            mga = None
    vl = lufs(vp) or -16.0
    fmt = f"aformat=sample_rates={SR}:channel_layouts=stereo"
    ins = ["-i", str(vp)]
    fc = f"[0:a]{fmt},apad=whole_dur={TT:.3f}[v];"
    labels = ["[v]"]
    n = 1
    rep = {"voice_lufs": vl, "music": music}
    if music and Path(music).exists():
        ml_path = music_loop(music, wd)
        ml = lufs(ml_path) or -16.0
        gdb = (vl - float(pl.get("music_under", P.MUSIC_UNDER))) - ml
        quiet = list(MG_T) + [(tl.s2t(x["s"]), tl.s2t(x["e"])) for x in pl.get("protect", [])]
        e = "1"
        for a, b in quiet:
            e = f"min({e},clip(max(({a:.3f}-t)/0.6,(t-{b:.3f})/0.6),0,1))"
        envx = f"{e}*clip(t/1.5,0,1)*clip(({TT:.3f}-t)/2.5,0,1)"
        ins += ["-stream_loop", "-1", "-i", str(ml_path)]
        fc += f"[{n}:a]{fmt},atrim=0:{TT:.3f},volume={gdb:.2f}dB,volume='{envx}':eval=frame[mu];"
        labels.append("[mu]")
        n += 1
        rep.update({"music_lufs": ml, "music_gain_db": round(gdb, 1), "music_target_lufs": round(vl - float(pl.get("music_under", P.MUSIC_UNDER)), 1)})
    tb = int(tl.s2t(pl["outro"]["bell"]) * 1000)
    ins += ["-i", str(bell)]
    fc += f"[{n}:a]{fmt},adelay={tb}|{tb},apad=whole_dur={TT:.3f}[b];"
    labels.append("[b]")
    n += 1
    if mga is not None:
        ins += ["-i", str(mga)]
        fc += f"[{n}:a]{fmt},afade=t=in:d=0.05,asplit={len(MG_T)}" + "".join(f"[g{j}]" for j in range(len(MG_T))) + ";"
        for j, (a, b) in enumerate(MG_T):
            d = int(a * 1000)
            fc += f"[g{j}]adelay={d}|{d},apad=whole_dur={TT:.3f}[m{j}];"
            labels.append(f"[m{j}]")
        n += 1
    fc += f"{''.join(labels)}amix=inputs={len(labels)}:normalize=0:duration=first,alimiter=limit=0.95:level=disabled,atrim=0:{TT:.3f}[o]"
    script = wd / "mix_graph.txt"
    script.write_text(fc, "utf-8")
    r = work.run([ffmpeg_path(), "-v", "error", "-y", *ins, "-filter_complex_script", str(script), "-map", "[o]", "-ar", str(SR),
                  "-c:a", "aac", "-b:a", "192k", str(out) + ".part.m4a"], job)
    if r.returncode:
        raise UserError("میکس صدا ناموفق بود: " + r.stderr.decode(errors="replace")[-400:])
    Path(str(out) + ".part.m4a").replace(out)
    (wd / f"{out.stem}.json").write_text(json.dumps(rep), "utf-8")
    return out


def render_chunks(p: dict, comp, job, only: list[int] | None = None) -> dict:
    cdir = work.wd(p) / f"chunks_{comp.H}"
    cdir.mkdir(exist_ok=True)
    nch = (comp.tl.nf + P.CH - 1) // P.CH
    files, rendered = [], 0
    order = range(nch) if only is None else [c for c in only if 0 <= c < nch]
    todo = []
    for ci in range(nch):
        sig = comp.chunk_sig(ci)
        f = cdir / f"c{ci:04d}_{sig}.mp4"
        files.append(f)
        if not f.exists() and ci in order:
            todo.append((ci, f))
    for k, (ci, f) in enumerate(todo):
        job.update(k / max(1, len(todo)), f"ساخت تصویر ({k + 1}/{len(todo)} تکه)")
        for old in cdir.glob(f"c{ci:04d}_*.mp4"):
            old.unlink(missing_ok=True)
        tmp = f.with_suffix(".tmp.mp4")
        comp.render_range(ci * P.CH, min(comp.tl.nf, (ci + 1) * P.CH), tmp, job=job)
        tmp.replace(f)
        rendered += 1
    for old in cdir.glob("c*_*.mp4"):   # chunks of an older timeline length
        if old not in files and not old.name.endswith(".tmp.mp4"):
            old.unlink(missing_ok=True)
    return {"chunks": nch, "rendered": rendered, "files": [str(f) for f in files]}


def out_path(p: dict, h: int = 1080) -> Path:
    d = config.get("export.output_dir") or str(Path(work.screen_src(p)["path"]).parent)
    Path(d).mkdir(parents=True, exist_ok=True)
    name = re.sub(r"[^\w\-\u0600-\u06FF]+", "_", p.get("name") or "edit").strip("_") or "edit"
    name = re.sub(r"_(720|1080|1440|2160|4k)p?$", "", name, flags=re.I)
    return Path(d) / f"{name}_{'4K' if h >= 2160 else str(h) + 'p'}.mp4"


def allowed_heights(p: dict) -> list[int]:
    """720/1080/1440 always; 4K only when the screen recording is 4K (no blown-up picture)."""
    sh = int((work.screen_src(p).get("probe") or {}).get("height") or 1080)
    return [h for h in P.EXPORT_HEIGHTS if h < 2160 or sh >= 2000]


def estimate(p: dict, h: int) -> dict:
    """Rough render time (s) on this machine: measured 1080p speed scaled by pixels."""
    mt = P.ensure(p)
    tl = P.TL(P.build_segments(mt["plan"], mt["sil"]))
    sp = float(config.get("perf.mt_sec_per_out_sec_1080", 2.5) or 2.5)
    return {"seconds": round(tl.t_end * sp * (h / 1080) ** 2), "duration": round(tl.t_end, 1)}


def qc(final: Path, voice: Path, mixf: Path, tl: P.TL, wd: Path) -> dict:
    r = work.run([ffmpeg_path(), "-v", "error", "-i", str(final), "-vf", "blackdetect=d=0.3:pix_th=0.05", "-an", "-f", "null", "-"])
    blacks = re.findall(r"black_start:([\d.]+)", r.stderr.decode(errors="replace"))
    # a fade to black at the very end is intended
    blacks = [float(b) for b in blacks if float(b) < tl.t_end - 1.2]
    sheet = wd / "final_sheet.jpg"
    work.run([ffmpeg_path(), "-v", "error", "-y", "-i", str(final), "-vf", "fps=1/23,scale=384:-1,tile=6x5", "-frames:v", "1", str(sheet)])
    # tail: the last word must be complete (no energy right at the end of the voice), the music fades after it
    w = wave.open(str(voice))
    n = w.getnframes()
    w.setpos(max(0, n - int(0.12 * SR)))
    tail = np.frombuffer(w.readframes(int(0.12 * SR)), np.int16).astype(np.float32) / 32768
    w.close()
    tail_db = float(20 * np.log10(np.sqrt(np.mean(tail ** 2)) + 1e-9)) if len(tail) else -99.0
    pr = work.run([ffprobe_path(), "-v", "error", "-show_entries", "format=duration", "-of", "default=nw=1:nk=1", str(final)])
    try:
        dur = float(pr.stdout.decode().strip())
    except Exception:
        dur = 0.0
    return {"duration": round(dur, 2), "black_segments": blacks, "mix_lufs": lufs(mixf), "voice_tail_db": round(tail_db, 1),
            "tail_ok": tail_db < -38, "sheet": str(sheet)}


def run_step(p: dict, job, opts: dict | None = None) -> dict:
    opts = opts or {}
    from .compose import Comp
    mt = P.ensure(p)
    pl = mt["plan"]
    if not pl.get("out_src"):
        from . import enhance
        enhance.run_step(p, job.sub(0, 0.05), {"use_ai": False})
    if opts.get("height"):
        pl["export_h"] = int(opts["height"])
    if pl.get("export_h", 1080) not in allowed_heights(p):
        pl["export_h"] = 1080
    try:   # every kept piece is checked for sync once more with the final cuts
        from .sync import verify_segments
        verify_segments(p)
    except Exception:  # noqa: BLE001
        pass
    review = None
    from . import visual
    if visual.can_see() and opts.get("review", True) and opts.get("chunks") is None:
        try:   # like the manual edit: control frames are looked at and fixed before the full render
            from .. import llm as llm_mod
            review = visual.review_frames(p, llm_mod.LLM(), job.sub(0, 0.08))
        except Exception as e:  # noqa: BLE001
            review = {"error": str(e)[:160]}
    import time as _time
    t_start = _time.time()
    comp = Comp(p, pl["export_h"])
    tl = comp.tl
    if comp.MGFX:
        job.update(0.01, "ساخت موشن‌گرافیک")
        comp.ensure_mgfx(job.sub(0.01, 0.2))
        comp = Comp(p, pl["export_h"])
    job.update(0.02, "ساخت صدای کات‌شده")
    voice = build_voice(p, tl, job)
    job.update(0.05, "میکس صدا و موسیقی")
    mixf = mix(p, tl, voice, job)
    ch = render_chunks(p, comp, job.sub(0.08, 0.95), opts.get("chunks"))
    if opts.get("chunks") is not None:
        mt["steps"].setdefault("render", {})["partial"] = ch
        return {"partial": True, **{k: v for k, v in ch.items() if k != "files"}}
    job.update(0.96, "اتصال تکه‌ها و صدا")
    wd = work.wd(p)
    lst = wd / "concat.txt"
    lst.write_text("".join(f"file '{Path(f).as_posix()}'\n" for f in ch["files"]), "utf-8")
    final = out_path(p, comp.H)
    r = work.run([ffmpeg_path(), "-v", "error", "-y", "-f", "concat", "-safe", "0", "-i", str(lst), "-i", str(mixf), "-map", "0:v", "-map", "1:a",
                  "-c:v", "copy", "-c:a", "copy", "-shortest", "-movflags", "+faststart", str(final)], job)
    if r.returncode:
        raise UserError("ساخت فایل نهایی ناموفق بود: " + r.stderr.decode(errors="replace")[-400:])
    job.update(0.98, "بررسی نهایی")
    q = qc(final, voice, mixf, tl, wd)
    try:
        q.update(json.loads((wd / f"{mixf.stem}.json").read_text("utf-8")))
    except Exception:
        pass
    rep = {"path": str(final), "chunks": ch["chunks"], "rendered": ch["rendered"], **q, "frame_review": review, "height": comp.H}
    if ch["rendered"] == ch["chunks"] and tl.t_end > 5:   # learn this machine's speed for the time estimate
        sp_ = (_time.time() - t_start) / tl.t_end / (comp.H / 1080) ** 2
        config.save_settings({"perf": {"mt_sec_per_out_sec_1080": round(sp_, 2)}})
    mt["steps"]["render"] = {"report": rep}
    p.setdefault("renders", []).append({"path": str(final), "at": __import__("time").time(), "kind": "mt"})
    return rep
