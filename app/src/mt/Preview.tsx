// Preview (Program monitor): plays the cut video (removed parts skipped) or the whole recording; "clean" shows only
// the cut picture without any graphics; "exact frame" is the real rendered frame; "output" plays the built file.
import { forwardRef, useEffect, useImperativeHandle, useRef, useState } from "react";
import { engineUrl, mediaUrl, post } from "../api";
import { timeStore, useTime } from "./timeStore";
import { CARD_COLORS, MtView, Plan, bgCss, dsync, modeAt, nextKept, s2t, t2s, tc } from "./tl";

export interface PreviewHandle { seek: (s: number) => void; toggle: () => void; playing: () => boolean }
interface Props {
  pid: string; view: MtView; plan: Plan; version: number; output: string | null; seq: boolean; clean: boolean;
  pickPoint: ((x: number, y: number) => void) | null;
}

export default forwardRef<PreviewHandle, Props>(function Preview(p, ref) {
  const [mode, setMode] = useState<"fast" | "exact" | "out">(() => (localStorage.getItem("vidyar.pv") as any) || "fast");
  const scr = useRef<HTMLVideoElement>(null);
  const face = useRef<HTMLVideoElement>(null);
  const out = useRef<HTMLVideoElement>(null);
  const [playing, setPlaying] = useState(false);
  const [frameT, setFrameT] = useState(0);
  const [err, setErr] = useState<string | null>(null);
  // previews: light proxies (time == audio time); without them the originals (shifted by the audio/video offset)
  const pxs = p.view.proxies || { screen: null, face: null };
  const scrSrc = pxs.screen || p.view.screen.path, faceSrc = pxs.face || p.view.face?.path || "";
  const offS = pxs.screen ? 0 : Math.max(0, p.plan.aoff?.screen || 0);
  const offF = pxs.face ? 0 : Math.max(0, p.plan.aoff?.face || 0);
  const time = useTime(15);
  const { plan, view } = p;
  useEffect(() => localStorage.setItem("vidyar.pv", mode), [mode]);

  const syncFace = (s: number, force = false) => {
    const f = face.current;
    if (!f) return;
    const target = Math.max(0, s + dsync(plan, s) + offF);
    if (force || Math.abs(f.currentTime - target) > 0.12) f.currentTime = target;
  };
  const seek = (s: number) => {
    s = Math.max(0, Math.min(view.duration, s));
    if (p.seq) { const n = nextKept(view.segments, s); if (n !== null && n >= 0 && n > s) s = n; }
    if (mode === "out" && out.current) out.current.currentTime = s2t(view.segments, s);
    if (scr.current) scr.current.currentTime = s + offS;
    syncFace(s, true);
    timeStore.set(s);
  };
  const toggle = () => {
    const v = mode === "out" ? out.current : scr.current;
    if (!v) { setErr("ویدیو هنوز آماده نیست"); return; }
    if (v.paused) {
      if (mode === "exact") setMode("fast");     // the players stay mounted, so play works from any view
      if (p.seq && mode !== "out") { const n = nextKept(view.segments, v.currentTime - offS); if (n === -1) seek(plan.start); }
      setErr(null);
      v.play().catch((e) => setErr("پخش نشد: " + (e?.message || e)));
      if (mode !== "out") face.current?.play().catch(() => {});
    } else { v.pause(); face.current?.pause(); }
  };
  useImperativeHandle(ref, () => ({ seek, toggle, playing: () => playing }));

  // play loop (outside React state): skip removed parts in the cut view, keep the face in sync
  useEffect(() => {
    let raf = 0;
    const tick = () => {
      const v = scr.current;
      if (mode !== "out" && v && !v.paused) {
        let s = v.currentTime - offS;
        if (p.seq) {
          const n = nextKept(view.segments, s);
          if (n === -1) { v.pause(); face.current?.pause(); }
          else if (n !== null && n > s) { v.currentTime = n + offS; s = n; syncFace(n, true); }
        }
        syncFace(s);
        timeStore.set(s);
      }
      if (mode === "out" && out.current && !out.current.paused) timeStore.set(t2s(view.segments, out.current.currentTime));
      raf = requestAnimationFrame(tick);
    };
    raf = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(raf);
  }, [mode, view.segments, plan, p.seq, offS, offF]);

  useEffect(() => {
    if (mode !== "exact") return;
    const h = setTimeout(() => setFrameT(s2t(view.segments, time)), 200);
    return () => clearTimeout(h);
  }, [time, mode, view.segments, p.version]);

  const md = modeAt(plan, time);
  const removed = !p.seq && plan.cuts.some((c) => c.enabled !== false && c.s <= time && time < c.e);
  const z = plan.zooms.find((x) => x.s <= time && time <= x.e);
  let zs = 1;
  if (z && !p.clean) zs = 1 + (z.z - 1) * Math.max(0, Math.min(1, (time - z.s) / 0.6, (z.e - time) / 0.6));
  const faceBig = !p.clean && (md === "intro" || md === "talk" || md === "outro" || md === "mgfx");
  const chap = plan.chapters.find((c) => c.s <= time && time <= c.e);
  const cards = plan.cards.filter((c) => c.s <= time && time <= c.e);
  const tcards = plan.tcards.filter((c) => c.s <= time && time <= c.e);
  const broll = plan.broll.find((b) => b.s <= time && time <= b.e);
  const media = (plan.media || []).find((m) => m.s <= time && time <= m.e);
  const g = !p.clean;

  function clickScreen(e: React.MouseEvent<HTMLDivElement>) {
    if (!p.pickPoint) return;
    const r = (e.currentTarget as HTMLDivElement).getBoundingClientRect();
    p.pickPoint(Math.round(((e.clientX - r.left) / r.width) * 1920), Math.round(((e.clientY - r.top) / r.height) * 1032));
  }

  return (
    <div className="mt-pv">
      <div className="pv-tabs">
        {(["fast", "exact", "out"] as const).map((m) => (
          <button key={m} className={mode === m ? "on" : ""} disabled={m === "out" && !p.output}
            onClick={() => { scr.current?.pause(); face.current?.pause(); out.current?.pause(); setMode(m); }}>
            {{ fast: "پیش‌نمایش", exact: "فریم دقیق خروجی", out: "فایل ساخته‌شده" }[m]}
          </button>
        ))}
        <div className="grow" />
        <span className="tc" dir="ltr">{tc(p.seq ? s2t(view.segments, time) : time)} <small>/ {tc(p.seq ? view.total : view.duration)}</small></span>
      </div>
      <div className="pv-stage">
        <div className="pv-169">
          {p.output && <video ref={out} src={mediaUrl(p.output)} controls className={`pv-full ${mode === "out" ? "" : "gone"}`} onError={() => setErr("فایل خروجی پخش نشد")} />}
          {mode === "exact" && <img className="pv-full pv-top" src={engineUrl(`/projects/${p.pid}/mt/frame?t=${frameT.toFixed(3)}&w=960&v=${p.version}`)} />}
          {(
            <div className={`pv-fast ${p.clean ? "clean" : ""} mode-${md} ${mode === "fast" ? "" : "gone"}`} style={{ background: p.clean ? "#000" : bgCss(plan.bg) }}>
              <div className={`pv-win ${faceBig ? "hide" : ""} ${p.pickPoint ? "pick" : ""}`} onClick={clickScreen}>
                <video ref={scr} src={mediaUrl(scrSrc)} preload="auto" onPlay={() => setPlaying(true)} onPause={() => setPlaying(false)}
                  onError={() => setErr(view.proxies?.screen ? "پخش اسکرین ممکن نشد" : "این فرمت در پیش‌نمایش پخش نمی‌شود؛ نسخه‌ی سبک پیش‌نمایش را بسازید")}
                  style={{ transform: `scale(${zs})`, transformOrigin: z ? `${(z.cx / 1920) * 100}% ${(z.cy / 1032) * 100}%` : "50% 50%" }} />
              </div>
              {view.face && (
                <div className={`pv-face ${faceBig ? "big" : ""} ${p.clean || (!p.clean && md === "mgfx") ? "hide" : ""}`}>
                  <video ref={face} src={mediaUrl(faceSrc)} muted preload="auto" />
                </div>
              )}
              {g && md === "intro" && s2t(view.segments, time) < 6.8 && plan.title1 && <div className="pv-title"><b>{plan.title1}</b><span>{plan.title2}</span></div>}
              {g && broll && <div className="pv-broll"><span className="pill red">{broll.label || "بی‌رول"}</span><small>نمایش از {tc(broll.src)}</small></div>}
              {g && media && (
                <div className={`pv-media ${media.mode === "full" ? "full" : ""}`}>
                  {media.kind === "image" ? <img src={mediaUrl(media.path)} /> : <div className="vid">🎞 {media.path.split(/[\\/]/).pop()}</div>}
                  {media.label && <span className="pill red">{media.label}</span>}
                </div>
              )}
              {g && !faceBig && chap && <div className="pv-chap"><i />{chap.text}</div>}
              {g && !faceBig && cards.map((c, i) => (
                <div key={c.id} className="pv-card" style={{ top: `${12 + (c.y === 330 ? 20 : 0) + i * 2}%`, borderColor: CARD_COLORS[c.color] }}>
                  <small>{c.title}</small><b style={{ color: CARD_COLORS[c.color] }}>{c.value}</b><small>{c.sub}</small>
                </div>
              ))}
              {g && md === "talk" && tcards.map((c) => (
                <div key={c.id} className={`pv-tcard ${c.side === "L" ? "l" : "r"}`} style={{ borderColor: CARD_COLORS[c.color] }}>
                  <small>{c.title}</small><b style={{ color: CARD_COLORS[c.color] }}>{c.value}</b><small>{c.sub}</small>
                </div>
              ))}
              {g && md === "outro" && <div className="pv-outro">👍 SUBSCRIBE 🔔</div>}
              {g && md === "mgfx" && (() => {
                const seg = (plan.mg_segs || []).find((x) => x.s <= time && time < x.e)!;
                const sc = (seg?.scenes || []).find((x: any) => x.s <= time && time < x.e) || seg?.scenes?.[0];
                const d = sc?.data || {};
                const txt = d.title || d.text || d.name || d.value || (d.phrases || d.items || d.steps || []).map((x: any) => (typeof x === "string" ? x : x.text || x.title)).join(" · ");
                return <div className="pv-mg" style={{ background: bgCss(plan.bg) }}><small>موشن‌گرافیک · {sc?.type}</small><b dir="auto">{txt}</b><i>برای دیدن تصویر دقیق، «فریم دقیق خروجی» را بزنید</i></div>;
              })()}
              {g && !faceBig && plan.watermark && <div className="pv-wm">● {plan.watermark}</div>}
              {removed && <div className="pv-removed">این قسمت حذف شده است</div>}
              {!view.proxies?.screen && <div className="pv-noproxy">پیش‌نمایش از فایل اصلی <button onClick={() => post(`/projects/${p.pid}/mt/proxies`, {})}>ساخت نسخه‌ی سبک</button></div>}
            </div>
          )}
        </div>
      </div>
      <div className="pv-ctl" dir="ltr">
        <button title="شروع (Home)" onClick={() => seek(plan.start)}>|◀</button>
        <button title="۵ ثانیه عقب (J)" onClick={() => seek(timeStore.get() - 5)}>−5s</button>
        <button title="فریم قبل (←)" onClick={() => seek(timeStore.get() - 1 / 30)}>◀︎</button>
        <button className="play" title="پخش / توقف (Space)" onClick={toggle}>{playing ? "❚❚" : "▶"}</button>
        <button title="فریم بعد (→)" onClick={() => seek(timeStore.get() + 1 / 30)}>▶︎</button>
        <button title="۵ ثانیه جلو (L)" onClick={() => seek(timeStore.get() + 5)}>+5s</button>
        <button title="پایان (End)" onClick={() => seek(plan.end - 0.1)}>▶|</button>
        {p.pickPoint && <span className="pick-hint">روی تصویر کلیک کنید تا مرکز زوم انتخاب شود</span>}
        {err && <span className="pv-err" dir="rtl">⚠ {err}</span>}
      </div>
    </div>
  );
});
