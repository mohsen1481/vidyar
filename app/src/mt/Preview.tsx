// Preview: fast (the source videos played live with cuts skipped, the face synced, layout/zoom approximated),
// exact (the compositor's real frame) and the rendered output.
import { forwardRef, useEffect, useImperativeHandle, useRef, useState } from "react";
import { engineUrl, mediaUrl } from "../api";
import { CARD_COLORS, MtView, Plan, dsync, fmt, modeAt, nextKept, s2t, t2s } from "./tl";

export interface PreviewHandle { seek: (s: number) => void; toggle: () => void }
interface Props {
  pid: string; view: MtView; plan: Plan; time: number; onTime: (s: number) => void; version: number;
  output: string | null; pickPoint: ((x: number, y: number) => void) | null;
}

export default forwardRef<PreviewHandle, Props>(function Preview(p, ref) {
  const [mode, setMode] = useState<"fast" | "exact" | "out">(() => (localStorage.getItem("vidyar.pv") as any) || "fast");
  const scr = useRef<HTMLVideoElement>(null);
  const face = useRef<HTMLVideoElement>(null);
  const out = useRef<HTMLVideoElement>(null);
  const [playing, setPlaying] = useState(false);
  const [frameT, setFrameT] = useState(0);
  const raf = useRef(0);
  const { plan, view } = p;
  useEffect(() => localStorage.setItem("vidyar.pv", mode), [mode]);

  const seek = (s: number) => {
    if (mode === "out" && out.current) { out.current.currentTime = s2t(view.segments, s); return; }
    if (scr.current) scr.current.currentTime = s;
    if (face.current) face.current.currentTime = Math.max(0, s + dsync(plan, s));
    p.onTime(s);
  };
  const toggle = () => {
    const v = mode === "out" ? out.current : scr.current;
    if (!v) return;
    if (v.paused) { if (mode === "exact") setMode("fast"); v.play(); face.current?.play().catch(() => {}); }
    else { v.pause(); face.current?.pause(); }
  };
  useImperativeHandle(ref, () => ({ seek, toggle }));

  // play loop: skip removed parts, keep the face in sync
  useEffect(() => {
    const tick = () => {
      const v = scr.current;
      if (mode === "fast" && v && !v.paused) {
        let s = v.currentTime;
        const n = nextKept(view.segments, s);
        if (n === -1) { v.pause(); face.current?.pause(); }
        else if (n !== null && n > s) { v.currentTime = n; s = n; }
        const f = face.current;
        if (f) {
          const target = Math.max(0, s + dsync(plan, s));
          if (Math.abs(f.currentTime - target) > 0.15) f.currentTime = target;
        }
        p.onTime(s);
      }
      if (mode === "out" && out.current && !out.current.paused) p.onTime(t2s(view.segments, out.current.currentTime));
      raf.current = requestAnimationFrame(tick);
    };
    raf.current = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(raf.current);
  }, [mode, view.segments, plan]);

  // exact frame after the playhead settles
  useEffect(() => {
    if (mode !== "exact") return;
    const h = setTimeout(() => setFrameT(s2t(view.segments, p.time)), 250);
    return () => clearTimeout(h);
  }, [p.time, mode, view.segments, p.version]);

  const md = modeAt(plan, p.time);
  const z = plan.zooms.find((x) => x.s <= p.time && p.time <= x.e);
  let zs = 1;
  if (z) zs = 1 + (z.z - 1) * Math.min(1, (p.time - z.s) / 0.6, (z.e - p.time) / 0.6);
  const faceBig = md === "intro" || md === "talk" || md === "outro";
  const chap = plan.chapters.find((c) => c.s <= p.time && p.time <= c.e);
  const cards = plan.cards.filter((c) => c.s <= p.time && p.time <= c.e);
  const tcards = plan.tcards.filter((c) => c.s <= p.time && p.time <= c.e);
  const broll = plan.broll.find((b) => b.s <= p.time && p.time <= b.e);

  function clickScreen(e: React.MouseEvent<HTMLDivElement>) {
    if (!p.pickPoint) return;
    const r = (e.currentTarget as HTMLDivElement).getBoundingClientRect();
    p.pickPoint(Math.round(((e.clientX - r.left) / r.width) * 1920), Math.round(((e.clientY - r.top) / r.height) * 1032));
  }

  return (
    <div className="mt-pv">
      <div className="pv-tabs">
        {(["fast", "exact", "out"] as const).map((m) => (
          <button key={m} className={mode === m ? "on" : ""} disabled={m === "out" && !p.output} onClick={() => { scr.current?.pause(); face.current?.pause(); out.current?.pause(); setMode(m); }}>
            {{ fast: "پیش‌نمایش سریع", exact: "فریم دقیق ادیت", out: "خروجی ساخته‌شده" }[m]}
          </button>
        ))}
        <div className="grow" />
        <span className="muted small nowrap" dir="ltr">src {fmt(p.time)} · out {fmt(s2t(view.segments, p.time))} / {fmt(view.total)}</span>
      </div>
      <div className="pv-stage">
        <div className="pv-169">
          {mode === "out" && p.output && <video ref={out} src={mediaUrl(p.output)} controls className="pv-full" />}
          {mode === "exact" && <img className="pv-full" src={engineUrl(`/projects/${p.pid}/mt/frame?t=${frameT.toFixed(3)}&w=960&v=${p.version}`)} />}
          {mode === "fast" && (
            <div className={`pv-fast mode-${md}`}>
              <div className={`pv-win ${faceBig ? "hide" : ""} ${p.pickPoint ? "pick" : ""}`} onClick={clickScreen}>
                <video ref={scr} src={mediaUrl(view.screen.path)} preload="auto" onPlay={() => setPlaying(true)} onPause={() => setPlaying(false)}
                  style={{ transform: `scale(${zs})`, transformOrigin: z ? `${(z.cx / 1920) * 100}% ${(z.cy / 1032) * 100}%` : "50% 50%" }} />
              </div>
              {view.face && (
                <div className={`pv-face ${faceBig ? "big" : ""}`}>
                  <video ref={face} src={mediaUrl(view.face.path)} muted preload="auto" />
                </div>
              )}
              {md === "intro" && p.time < plan.intro_end && s2t(view.segments, p.time) < 6.8 && plan.title1 && (
                <div className="pv-title"><b>{plan.title1}</b><span>{plan.title2}</span></div>
              )}
              {broll && <div className="pv-broll"><span className="pill red">{broll.label || "b-roll"}</span><small>نمایش از {fmt(broll.src)}</small></div>}
              {!faceBig && chap && <div className="pv-chap"><i />{chap.text}</div>}
              {!faceBig && cards.map((c, i) => (
                <div key={c.id} className="pv-card" style={{ top: `${12 + (c.y === 330 ? 20 : 0) + i * 2}%`, borderColor: CARD_COLORS[c.color] }}>
                  <small>{c.title}</small><b style={{ color: CARD_COLORS[c.color] }}>{c.value}</b><small>{c.sub}</small>
                </div>
              ))}
              {md === "talk" && tcards.map((c) => (
                <div key={c.id} className={`pv-tcard ${c.side === "L" ? "l" : "r"}`} style={{ borderColor: CARD_COLORS[c.color] }}>
                  <small>{c.title}</small><b style={{ color: CARD_COLORS[c.color] }}>{c.value}</b><small>{c.sub}</small>
                </div>
              ))}
              {md === "outro" && <div className="pv-outro">👍 SUBSCRIBE 🔔</div>}
              {!faceBig && <div className="pv-wm">● {plan.watermark}</div>}
            </div>
          )}
        </div>
      </div>
      <div className="pv-ctl">
        <button onClick={() => seek(Math.max(0, p.time - 5))}>⏪ ۵</button>
        <button onClick={() => seek(Math.max(0, p.time - 1 / 30))}>◀︎</button>
        <button className="play" onClick={toggle}>{playing ? "⏸" : "▶"}</button>
        <button onClick={() => seek(p.time + 1 / 30)}>▶︎</button>
        <button onClick={() => seek(p.time + 5)}>۵ ⏩</button>
        {p.pickPoint && <span className="pick-hint">روی تصویر کلیک کنید تا مرکز زوم انتخاب شود</span>}
      </div>
    </div>
  );
});
