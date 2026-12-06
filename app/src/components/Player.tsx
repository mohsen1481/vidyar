import { forwardRef, useEffect, useImperativeHandle, useMemo, useRef, useState } from "react";
import { mediaUrl } from "../api";
import { fmtTime, t } from "../i18n";
import type { Project } from "../types";

export interface PlayerHandle {
  seek: (t: number) => void;
  play: () => void;
  pause: () => void;
  time: () => number;
  playRange: (s: number, e: number) => void;
}

function outTime(keep: [number, number][], t: number) {
  let acc = 0;
  for (const [a, b] of keep) {
    if (t < a) return acc;
    if (t <= b) return acc + (t - a);
    acc += b - a;
  }
  return acc;
}

export function keepRanges(p: Project): [number, number][] {
  const dur = p.sources.find((s) => s.id === p.master)?.probe.duration || 0;
  const rem = (p.cuts.done ? p.cuts.removals : []).filter((r) => r.enabled).map((r) => [r.s, r.e]).sort((a, b) => a[0] - b[0]);
  const out: [number, number][] = [];
  let cur = 0;
  for (const [s, e] of rem) {
    if (s > cur) out.push([cur, s]);
    cur = Math.max(cur, e);
  }
  if (cur < dur) out.push([cur, dur]);
  return out;
}

const Player = forwardRef<PlayerHandle, { p: Project; onTime: (t: number) => void }>(({ p, onTime }, ref) => {
  const mv = useRef<HTMLVideoElement>(null);
  const fv = useRef<HTMLVideoElement>(null);
  const [playing, setPlaying] = useState(false);
  const [skip, setSkip] = useState(true);
  const [now, setNow] = useState(0);
  const [speed, setSpeed] = useState(1);
  const stopAt = useRef<number | null>(null);
  const lastEmit = useRef(0);
  const lastT = useRef(-1);
  const master = p.sources.find((s) => s.id === p.master)!;
  const face = p.sources.find((s) => s.role === "face" && s.id !== p.master);
  const dur = master?.probe.duration || 0;
  const keep = useMemo(() => keepRanges(p), [p.cuts]);
  const outDur = keep.reduce((a, [s, e]) => a + e - s, 0);
  const removals = useMemo(() => (p.cuts.done ? p.cuts.removals.filter((r) => r.enabled).sort((a, b) => a.s - b.s) : []), [p.cuts]);
  const off = p.sync?.offset || 0;
  const drift = p.sync?.drift || 0;
  const audioFromFace = face && p.audio_source === face.id;
  const mode = p.layout.mode;

  const inRange = (arr: { s: number; e: number }[], t: number) => arr.find((r) => t >= r.s && t < r.e);
  const faceFull = face && (mode === "face" || inRange(p.layout.face_ranges, now));
  const showPip = face && mode === "pip" && !faceFull && !inRange(p.layout.screen_ranges, now);
  const zoom = p.zooms.find((z) => z.enabled !== false && now >= z.s && now < z.e);
  const cue = p.subtitles.enabled ? p.subtitles.cues.find((c) => now >= c.s && now < c.e) : null;
  const texts = p.overlays.filter((o) => (o.type === "text" || o.type === "lower_third" || o.type === "callout") && o.enabled !== false && now >= o.s && now < o.e);

  useImperativeHandle(ref, () => ({
    seek: (t: number) => { if (mv.current) mv.current.currentTime = Math.max(0, Math.min(dur, t)); setNow(t); },
    play: () => mv.current?.play(),
    pause: () => mv.current?.pause(),
    time: () => mv.current?.currentTime || 0,
    playRange: (s: number, e: number) => {
      if (!mv.current) return;
      mv.current.currentTime = s;
      stopAt.current = e;
      mv.current.play();
    },
  }));

  useEffect(() => {
    let raf = 0;
    const tick = () => {
      const v = mv.current;
      if (v) {
        let t = v.currentTime;
        if (skip && !v.paused) {
          const r = removals.find((r) => t >= r.s && t < r.e - 0.02);
          if (r) {
            v.currentTime = r.e;
            t = r.e;
          }
        }
        if (stopAt.current !== null && t >= stopAt.current) {
          v.pause();
          stopAt.current = null;
        }
        const f = fv.current;
        if (f) {
          const want = off + t * (1 + drift);
          if (want < 0 || want > (face?.probe.duration || 0)) {
            if (!f.paused) f.pause();
          } else {
            if (Math.abs(f.currentTime - want) > 0.12) f.currentTime = want;
            if (v.paused !== f.paused) v.paused ? f.pause() : f.play().catch(() => {});
            f.playbackRate = v.playbackRate;
          }
        }
        const nowMs = performance.now();
        if (nowMs - lastEmit.current > 120 || Math.abs(t - lastT.current) > 0.5) {
          lastEmit.current = nowMs;
          lastT.current = t;
          setNow(t);
          onTime(t);
        }
      }
      raf = requestAnimationFrame(tick);
    };
    raf = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(raf);
  }, [skip, removals, off, drift, face]);

  useEffect(() => {
    if (mv.current) mv.current.playbackRate = speed;
  }, [speed]);

  const toggle = () => {
    const v = mv.current;
    if (!v) return;
    v.paused ? v.play() : v.pause();
  };

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const tag = (e.target as HTMLElement).tagName;
      if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT") return;
      if (e.code === "Space") { e.preventDefault(); toggle(); }
      if (e.code === "ArrowLeft" && mv.current) mv.current.currentTime += e.shiftKey ? 5 : 1;
      if (e.code === "ArrowRight" && mv.current) mv.current.currentTime -= e.shiftKey ? 5 : 1;
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  const sc = p.screen || ({} as any);
  const isScreen = master.role === "screen" || (!face && !(master as any).face?.found);
  const win = isScreen && sc.style === "window";
  const tbPx = !isScreen ? 0 : sc.taskbar === "off" ? 0 : sc.taskbar === "auto" ? (sc.taskbar_auto?.px || 0) : Number(sc.taskbar) || 0;
  const srcW = master.probe.width || 1920, srcH = master.probe.height || 1080;
  const contentAR = srcW / Math.max(1, srcH - tbPx);
  const mg = (p.motion || []).find((m) => m.enabled !== false && now >= m.s && now < m.e);
  const mgScene = mg?.scenes.find((x) => now >= x.ms && now < x.me);
  const clip = p.overlays.find((o) => o.type === "clip" && o.enabled !== false && now >= o.s && now < o.e);
  const kw = p.overlays.find((o) => o.type === "keyword" && o.enabled !== false && now >= o.s && now < o.e);
  const pip = p.layout.pip || {};
  const pipStyle: React.CSSProperties = {
    width: `${(pip.size || 0.2) * 100}%`,
    aspectRatio: pip.shape === "circle" || pip.shape === "square" ? "1" : pip.shape === "wide" ? "16/9" : pip.shape === "rounded" ? "4/3" : "3/4",
    borderRadius: pip.shape === "circle" ? "50%" : "10px",
    [String(pip.corner || "bottom-right").includes("left") ? "left" : "right"]: `${(pip.margin || 0.025) * 100}%`,
    [String(pip.corner || "bottom-right").includes("top") ? "top" : "bottom"]: `${(pip.margin || 0.025) * 100 * 16 / 9}%`,
  };
  const cueWords = cue?.words || [];
  const style = p.subtitles.style || {};

  return (
    <div className="player">
      <div className={`stage ${win ? "win" : ""}`} onClick={toggle}>
        <div className="stage-win" style={win ? { aspectRatio: String(contentAR), borderRadius: `${(sc.radius || 26) / 10.8}%/${(sc.radius || 26) / 10.8 * contentAR}%`, width: `min(${(1 - 2 * (sc.margin ?? 0.04)) * 100}%, ${(1 - 2 * (sc.margin ?? 0.04) * 16 / 9 * 0.9) * 100 * contentAR * 9 / 16}%)` } : undefined}>
        <div className="stage-in" style={zoom ? { transform: `scale(${zoom.z})`, transformOrigin: `${zoom.x * 100}% ${zoom.y * 100 * srcH / Math.max(1, srcH - tbPx)}%` } : undefined}>
          <video ref={mv} style={tbPx ? { height: `${100 * srcH / (srcH - tbPx)}%`, objectFit: "fill", objectPosition: "top" } : undefined} disableRemotePlayback playsInline src={mediaUrl(master.proxy || master.path)} muted={!!audioFromFace} onPlay={() => setPlaying(true)} onPause={() => setPlaying(false)} preload="auto" />
        </div>
        {clip && <div className="clip-flag">🎞 {clip.label || t("نمونه")}</div>}
        </div>
        {kw && <div className="kw-prev">{kw.text}</div>}
        {face && (
          <div className={`facecam ${faceFull ? "full" : showPip ? "pip" : "hidden"} ${mode === "side" && !faceFull ? "side" : ""}`} style={showPip ? pipStyle : undefined}>
            <video ref={fv} disableRemotePlayback playsInline src={mediaUrl(face.proxy || face.path)} muted={!audioFromFace} preload="auto" />
          </div>
        )}
        {texts.map((o) => (
          <div key={o.id} dir="auto" className={`ov-text ${o.type} ${o.style || ""}`} style={{ top: `${(o.y ?? 0.12) * 100}%`, left: `${(o.x ?? 0.5) * 100}%`, color: o.color }}>
            {o.text}
          </div>
        ))}
        {cue && (
          <div dir="auto" className={`sub-preview pos-${style.position || "bottom"} ${style.box ? "box" : ""}`} style={{ fontFamily: style.font, fontWeight: style.weight === "Black" ? 900 : style.weight === "ExtraBold" ? 800 : 700, color: style.color }}>
            {style.karaoke && cueWords.length
              ? cueWords.map((w, i) => (
                  <span key={i} style={now >= w.s && (i + 1 >= cueWords.length || now < cueWords[i + 1].s) ? { color: style.highlight } : undefined}>
                    {w.w}{" "}
                  </span>
                ))
              : cue.text}
          </div>
        )}
        {mg && <div className="mg-prev"><span className="tag">{t("موشن گرافیک")}</span><b>{mgScene ? (mgScene.data?.title || mgScene.data?.text || mgScene.data?.name || mgScene.data?.label || (mgScene.data?.items || mgScene.data?.steps || []).map((x: any) => (typeof x === "string" ? x : x.text)).join("، ") || mgScene.type) : ""}</b><small>{t("در خروجی ساخته می‌شود")}</small></div>}
        {!playing && <div className="play-big">▶</div>}
      </div>
      <div className="controls">
        <button className="btn small" onClick={toggle}>{playing ? "⏸" : "▶"}</button>
        <span className="time">
          {fmtTime(now)} / {fmtTime(dur)}
          {p.cuts.done && skip && <span className="muted"> · {t("خروجی")}: {fmtTime(outTime(keep, now))} / {fmtTime(outDur)}</span>}
        </span>
        <label className="chk" title={t("هنگام پخش، بخش‌های کات‌شده رد می‌شوند تا نتیجه نهایی را ببینید")}>
          <input type="checkbox" checked={skip} onChange={(e) => setSkip(e.target.checked)} /> {t("پیش‌نمایش با کات‌ها")}
        </label>
        <select value={speed} onChange={(e) => setSpeed(+e.target.value)}>
          {[0.75, 1, 1.25, 1.5, 2].map((s) => <option key={s} value={s}>{s}×</option>)}
        </select>
      </div>
    </div>
  );
});

export default Player;
