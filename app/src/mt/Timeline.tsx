// Premiere-like multi-track timeline.
//  * two views: the cut sequence (output time, removed parts closed up) or the whole recording (source time)
//  * tools: V selection (move / trim items, select clips), C razor (split a clip); Ctrl+K splits at the playhead,
//    Delete on a selected clip removes it and closes the gap (ripple delete)
//  * fast: the playhead is moved outside React, lanes are memoised and only the visible part is drawn
import { memo, useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { thumbUrl } from "../api";
import { timeStore } from "./timeStore";
import { CARD_COLORS, Item, MtView, Plan, clips, dsync, reasonOf, s2t, t2s, tc } from "./tl";

export type TrackKey = "cuts" | "protect" | "zooms" | "chapters" | "cards" | "tcards" | "talk" | "broll" | "inserts" | "outro" | "plan" | "media" | "clip" | "mg_segs" | "sync";
export interface Sel { track: TrackKey; id: string }
export type Tool = "select" | "razor";

interface Props {
  view: MtView; plan: Plan; seq: boolean; tool: Tool;
  onSeek: (src: number) => void;
  sel: Sel | null; onSelect: (s: Sel | null) => void;
  onItem: (track: TrackKey, item: Item, commit: boolean) => void;
  onPlan: (patch: Partial<Plan>, commit: boolean) => void;
  onSplit: (src: number) => void;
  peaks: number[] | null; perSec: number;
  wordSel: [number, number] | null; onWordSel: (r: [number, number] | null) => void;
}

const HEAD = 118;
const ROWS: { key: string; label: string; h: number; cls?: string }[] = [
  { key: "modes", label: "حالت‌ها", h: 22 },
  { key: "mgfx", label: "V5 · موشن‌گرافیک", h: 24 },
  { key: "media", label: "V4 · رسانه / بی‌رول", h: 26 },
  { key: "graphics", label: "V3 · فصل / کارت", h: 26 },
  { key: "zooms", label: "V2 · زوم", h: 24 },
  { key: "talk", label: "توضیح (صورت)", h: 22 },
  { key: "v1", label: "V1 · ویدیو", h: 46, cls: "v1" },
  { key: "face", label: "دوربین · سینک", h: 18 },
  { key: "a1", label: "A1 · صدا", h: 46, cls: "a1" },
  { key: "cuts", label: "کات‌ها", h: 24 },
  { key: "outro", label: "اوترو", h: 22 },
  { key: "words", label: "متن", h: 26 },
];
const MODE_COL: Record<string, string> = { mgfx: "#b8860b", intro: "#6b4fa8", main: "#2c2c34", talk: "#2d6aa3", vert: "#9a6420", outro: "#3b8a5a" };
const MODE_LABEL: Record<string, string> = { mgfx: "موشن‌گرافیک", intro: "اینترو", main: "اسکرین", talk: "توضیح", vert: "عمودی", outro: "اوترو" };

type Ghost = { track: TrackKey; item: Item } | null;
type Map = { x: (src: number) => number; inv: (x: number) => number; pps: number };

export default function Timeline(p: Props) {
  const { view, plan, seq } = p;
  const total = Math.max(1, seq ? view.total : view.duration);
  const scroller = useRef<HTMLDivElement>(null);
  const playhead = useRef<HTMLDivElement>(null);
  const canvas = useRef<HTMLCanvasElement>(null);
  const [pps, setPps] = useState(() => +(localStorage.getItem("vidyar.pps") || 14));
  const [vw, setVw] = useState(900);
  const [win, setWin] = useState<[number, number]>([0, 2000]);   // visible x range, quantised (re-render rarely)
  const scrollX = useRef(0);
  const [ghost, setGhost] = useState<Ghost>(null);
  const drag = useRef<{ track: TrackKey; mode: "move" | "l" | "r" | "pt"; x0: number; orig: Item; key?: string; moved: boolean } | null>(null);
  const width = total * pps;

  const map: Map = useMemo(() => seq
    ? { x: (s) => s2t(view.segments, s) * pps, inv: (x) => t2s(view.segments, x / pps), pps }
    : { x: (s) => s * pps, inv: (x) => x / pps, pps }, [seq, pps, view.segments]);
  const mapRef = useRef(map);
  mapRef.current = map;

  useLayoutEffect(() => {
    const el = scroller.current;
    if (!el) return;
    const ro = new ResizeObserver(() => setVw(el.clientWidth));
    ro.observe(el);
    setVw(el.clientWidth);
    return () => ro.disconnect();
  }, []);
  useEffect(() => localStorage.setItem("vidyar.pps", String(pps)), [pps]);

  const updWin = useCallback(() => {
    const x = scrollX.current, q = 600;
    const a = Math.max(0, Math.floor((x - q) / q) * q), b = Math.ceil((x + vw + q) / q) * q;
    setWin((w) => (w[0] === a && w[1] === b ? w : [a, b]));
  }, [vw]);
  useEffect(updWin, [updWin, pps, seq]);

  // playhead outside React + auto scroll while playing
  useEffect(() => {
    const move = (src: number) => {
      const el = playhead.current, sc = scroller.current;
      if (!el || !sc) return;
      const x = mapRef.current.x(src);
      el.style.transform = `translateX(${x}px)`;
      if (!drag.current && (x < sc.scrollLeft || x > sc.scrollLeft + sc.clientWidth - HEAD - 30)) sc.scrollLeft = Math.max(0, x - (sc.clientWidth - HEAD) * 0.25);
    };
    move(timeStore.get());
    return timeStore.sub(move);
  }, [map]);

  // waveform: only the visible part, redrawn on the next frame after scroll/zoom
  const drawWave = useCallback(() => {
    const c = canvas.current;
    if (!c) return;
    const w = Math.max(10, vw - HEAD), h = 46;
    if (c.width !== w) c.width = w;
    c.height = h;
    c.style.transform = `translateX(${scrollX.current}px)`;
    const g = c.getContext("2d")!;
    g.clearRect(0, 0, w, h);
    const peaks = p.peaks;
    if (!peaks) return;
    const m = mapRef.current;
    const kept = view.segments.filter((k) => k.kind === "src").map((k) => [k.source_from, k.source_from + k.duration]);
    g.fillStyle = "#3f8f62";
    for (let x = 0; x < w; x++) {
      const s0 = m.inv(scrollX.current + x), s1 = m.inv(scrollX.current + x + 1);
      const isKept = seq || kept.some(([a, b]) => a <= s0 && s0 <= b);
      let v = 0;
      const a = Math.floor(s0 * p.perSec), b = Math.max(a + 1, Math.floor(s1 * p.perSec));
      for (let i = a; i < b && i < peaks.length; i++) v = Math.max(v, peaks[i]);
      const hh = (v / 127) * (h / 2 - 2);
      g.fillStyle = isKept ? "#5fbf8a" : "rgba(229,72,77,.55)";
      g.fillRect(x, h / 2 - hh, 1, Math.max(1, hh * 2));
    }
  }, [p.peaks, p.perSec, vw, view.segments, seq]);
  useEffect(() => { drawWave(); }, [drawWave, map]);

  const raf = useRef(0);
  function onScroll(e: React.UIEvent<HTMLDivElement>) {
    scrollX.current = (e.target as HTMLDivElement).scrollLeft;
    cancelAnimationFrame(raf.current);
    raf.current = requestAnimationFrame(() => { updWin(); drawWave(); });
  }

  const xFromClient = (clientX: number) => {
    const el = scroller.current!;
    const r = el.getBoundingClientRect();
    return Math.max(0, Math.min(width, clientX - r.left + el.scrollLeft - HEAD));
  };
  function zoomTo(np: number, anchorClientX?: number) {
    const el = scroller.current!;
    const ax = anchorClientX ?? el.getBoundingClientRect().left + HEAD + (el.clientWidth - HEAD) / 2;
    const x = xFromClient(ax), off = ax - el.getBoundingClientRect().left - HEAD;
    const tt = x / pps;
    np = Math.max(0.5, Math.min(600, np));
    setPps(np);
    requestAnimationFrame(() => { el.scrollLeft = tt * np - off; });
  }
  function onWheel(e: React.WheelEvent) {
    if (e.ctrlKey || e.metaKey || e.altKey) { e.preventDefault(); zoomTo(pps * (e.deltaY < 0 ? 1.2 : 1 / 1.2), e.clientX); return; }
    if (Math.abs(e.deltaY) > Math.abs(e.deltaX)) scroller.current!.scrollLeft += e.deltaY;   // wheel scrolls the timeline sideways
  }
  useEffect(() => {
    const h = (e: KeyboardEvent) => {
      const tag = (e.target as HTMLElement)?.tagName;
      if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT") return;
      if (e.key === "=" || e.key === "+") zoomTo(pps * 1.4);
      else if (e.key === "-") zoomTo(pps / 1.4);
      else if (e.key === "\\") { const el = scroller.current!; setPps(Math.max(0.5, (el.clientWidth - HEAD - 20) / total)); el.scrollLeft = 0; }
    };
    window.addEventListener("keydown", h);
    return () => window.removeEventListener("keydown", h);
  });

  // ---------------- snapping (words, cut joins, playhead) and drag
  const snapX = (x: number) => {
    const tol = 7;
    let best = x, d = tol;
    const m = mapRef.current;
    const ph = m.x(timeStore.get());
    if (Math.abs(ph - x) < d) { d = Math.abs(ph - x); best = ph; }
    const s = m.inv(x);
    for (const w of view.words) {
      if (w.e < s - 3) continue;
      if (w.s > s + 3) break;
      for (const v of [w.s, w.e]) { const vx = m.x(v); if (Math.abs(vx - x) < d) { d = Math.abs(vx - x); best = vx; } }
    }
    return best;
  };
  function start(e: React.PointerEvent, track: TrackKey, it: Item, key?: string) {
    e.stopPropagation();
    if (p.tool === "razor" && (track === "clip")) return razor(e);
    p.onSelect({ track, id: it.id });
    const r = (e.currentTarget as HTMLElement).getBoundingClientRect();
    const off = e.clientX - r.left;
    const mode = key ? "pt" : track === "clip" ? "move" : off < 7 ? "l" : off > r.width - 7 ? "r" : "move";
    drag.current = { track, mode, x0: e.clientX, orig: { ...it }, key, moved: false };
    (e.currentTarget as HTMLElement).setPointerCapture?.(e.pointerId);
  }
  function move(e: React.PointerEvent) {
    const d = drag.current;
    if (!d || d.track === "clip") return;
    if (!d.moved && Math.abs(e.clientX - d.x0) < 3) return;
    d.moved = true;
    const m = mapRef.current, o = d.orig, dx = e.clientX - d.x0;
    const it: Item = { ...o, by: "user" };
    if (d.mode === "pt" || d.mode === "move") {
      const ns = m.inv(snapX(m.x(o.s) + dx));
      it.s = +ns.toFixed(3);
      if (d.mode === "move") it.e = +(ns + (o.e - o.s)).toFixed(3);
    } else if (d.mode === "l") it.s = +Math.min(m.inv(snapX(m.x(o.s) + dx)), o.e - 0.1).toFixed(3);
    else it.e = +Math.max(m.inv(snapX(m.x(o.e) + dx)), o.s + 0.1).toFixed(3);
    setGhost({ track: d.track, item: it });
  }
  function end() {
    const d = drag.current;
    drag.current = null;
    const g = ghost;
    setGhost(null);
    if (d && !d.moved && d.mode !== "pt" && d.track !== "clip") {   // a click on an item: jump there when the playhead is elsewhere
      const t = timeStore.get();
      if (t < d.orig.s || t > d.orig.e) p.onSeek(d.orig.s + 0.05);
    }
    if (!d || !d.moved || !g) return;
    const it = g.item;
    if (d.mode === "pt") {
      if (d.track === "outro") p.onPlan({ outro: { ...plan.outro, [d.key!]: it.s } }, true);
      else if (d.track === "plan") {
        if (d.key === "sample_pill") p.onPlan({ sample_pill: { ...plan.sample_pill, s: it.s } }, true);
        else p.onPlan({ [d.key!]: it.s } as any, true);
      } else if (d.track === "inserts") p.onItem("inserts", { ...it, at: it.s } as any, true);
      return;
    }
    p.onItem(d.track, it, true);
  }
  function razor(e: React.PointerEvent) {
    const s = mapRef.current.inv(snapX(xFromClient(e.clientX)));
    p.onSplit(+s.toFixed(3));
  }

  // stable handlers so memoised lanes do not re-render on every parent render
  const fns = useRef({ start, move, end });
  fns.current = { start, move, end };
  const sStart = useCallback((e: React.PointerEvent, t: TrackKey, it: Item) => fns.current.start(e, t, it), []);
  const sMove = useCallback((e: React.PointerEvent) => fns.current.move(e), []);
  const sEnd = useCallback(() => fns.current.end(), []);
  const itemsOf = (track: TrackKey, list: Item[]) => (ghost && ghost.track === track ? list.map((x) => (x.id === ghost.item.id ? ghost.item : x)) : list);
  const common = { map, win, sel: p.sel, start: sStart, move: sMove, end: sEnd };

  // ---------------- derived lanes
  const modes = useMemo(() => {
    const out: { s: number; e: number; m: string }[] = [];
    const pts = new Set<number>([plan.start, plan.end, plan.intro_end, plan.out_src || plan.end]);
    plan.talk.forEach((x) => { pts.add(x.s); pts.add(x.e); });
    (plan.mg_segs || []).forEach((x) => { pts.add(x.s); pts.add(x.e); });
    if (plan.vert) { pts.add(plan.vert.s); pts.add(plan.vert.e); }
    const arr = [...pts].filter((x) => x >= plan.start && x <= plan.end).sort((a, b) => a - b);
    for (let i = 0; i + 1 < arr.length; i++) {
      const s = arr[i], e = arr[i + 1], mid = (s + e) / 2;
      const m = (plan.mg_segs || []).some((g) => g.s <= mid && mid < g.e) && !(plan.out_src && mid >= plan.out_src) ? "mgfx" : mid < plan.intro_end ? "intro" : plan.out_src && mid >= plan.out_src ? "outro" : plan.vert && mid >= plan.vert.s && mid < plan.vert.e ? "vert" : plan.talk.some((x) => x.s <= mid && mid < x.e) ? "talk" : "main";
      if (out.length && out[out.length - 1].m === m) out[out.length - 1].e = e;
      else out.push({ s, e, m });
    }
    return out;
  }, [plan]);
  const cl = useMemo(() => clips(view.segments, plan.splits || []), [view.segments, plan.splits]);

  const ticks = useMemo(() => {
    const step = [1 / 30 * 5, 0.5, 1, 2, 5, 10, 15, 30, 60, 120, 300, 600].find((s) => s * pps >= 80) || 1200;
    const out: number[] = [];
    for (let t = Math.floor(win[0] / pps / step) * step; t * pps < win[1] && t <= total; t += step) if (t >= 0) out.push(t);
    return out;
  }, [pps, win, total]);

  const pt = (track: TrackKey, key: string, src: number, label: string, color: string) => (
    <div key={key} className={`tl-pt ${p.sel?.track === track && p.sel.id === key ? "sel" : ""}`}
      style={{ transform: `translateX(${map.x(ghost && ghost.track === track && ghost.item.id === key ? ghost.item.s : src)}px)`, borderColor: color }}
      title={label} onPointerDown={(e) => start(e, track, { id: key, s: src, e: src }, key)} onPointerMove={move} onPointerUp={end}>
      <span style={{ background: color }}>{label}</span>
    </div>
  );

  return (
    <div className={`mt-tl tool-${p.tool}`} dir="ltr">
      <div className="tl-scroll" ref={scroller} onScroll={onScroll} onWheel={onWheel}>
        <div className="tl-inner" style={{ width: width + HEAD + 40 }}>
          <div className="tl-heads">
            <div className="tl-head ruler-h">
              <div className="zoomer" dir="ltr">
                <button title="کوچک‌نمایی (-)" onClick={() => zoomTo(pps / 1.4)}>−</button>
                <button title="کل تایم‌لاین (\)" onClick={() => { const el = scroller.current!; setPps(Math.max(0.5, (el.clientWidth - HEAD - 20) / total)); el.scrollLeft = 0; }}>⤢</button>
                <button title="بزرگ‌نمایی (+)" onClick={() => zoomTo(pps * 1.4)}>+</button>
              </div>
            </div>
            {ROWS.filter((r) => !(seq && r.key === "cuts")).map((r) => <div key={r.key} className={`tl-head ${r.cls || ""}`} style={{ height: r.h }}>{r.label}</div>)}
          </div>
          <div className="tl-lanes" style={{ width }} onPointerDown={(e) => {
            const tgt = e.target as HTMLElement;
            if (tgt.classList.contains("tl-lane") || tgt === e.currentTarget) { p.onSelect(null); p.onSeek(map.inv(xFromClient(e.clientX))); }
          }}>
            <div className="tl-ruler" onPointerDown={(e) => {
              e.stopPropagation();
              const go = (cx: number) => p.onSeek(map.inv(xFromClient(cx)));
              go(e.clientX);
              const mv = (ev: PointerEvent) => go(ev.clientX);
              const up = () => { window.removeEventListener("pointermove", mv); window.removeEventListener("pointerup", up); };
              window.addEventListener("pointermove", mv);
              window.addEventListener("pointerup", up);
            }}>
              {ticks.map((t) => <span key={t} style={{ transform: `translateX(${t * pps}px)` }}>{tc(t)}</span>)}
            </div>
            {/* modes */}
            <div className="tl-lane" style={{ height: 22 }}>
              {modes.map((m, i) => {
                const x0 = map.x(m.s), x1 = map.x(m.e);
                return x1 - x0 > 1 && <div key={i} className="tl-mode" style={{ transform: `translateX(${x0}px)`, width: x1 - x0, background: MODE_COL[m.m] }}>{MODE_LABEL[m.m]}</div>;
              })}
              {pt("plan", "intro_end", plan.intro_end, "پایان اینترو", "#b48cff")}
              {plan.out_src > 0 && pt("plan", "out_src", plan.out_src, "شروع اوترو", "#5fd38d")}
            </div>
            <Lane {...common} h={24} track="mg_segs" items={itemsOf("mg_segs", plan.mg_segs || [])} label={(x) => `✦ موشن‌گرافیک · ${(x.scenes || []).length} صحنه`} color={() => "#b8860b"} />
            <Lane {...common} h={26} track="media" items={itemsOf("media", plan.media || [])} label={(x) => `🖼 ${x.label || x.note || "رسانه"}`} color={() => "#b3478f"}>
              <Lane {...common} h={26} track="broll" inner items={itemsOf("broll", plan.broll)} label={(x) => `▣ ${x.label || "بی‌رول"}`} color={() => "#c2453f"} />
              {plan.inserts.map((x) => pt("inserts", x.id, x.at, "▶ درج ویدیو", "#2f8fe0"))}
              {plan.sample_pill?.text && pt("plan", "sample_pill", plan.sample_pill.s, plan.sample_pill.text, "#e07a7a")}
            </Lane>
            <Lane {...common} h={26} track="chapters" items={itemsOf("chapters", plan.chapters)} label={(x) => x.text} color={() => "#5b4a8a"} half="top">
              <Lane {...common} h={26} track="cards" inner half="bottom" items={itemsOf("cards", plan.cards)} label={(x) => `${x.title} ${x.value}`} color={(x) => CARD_COLORS[x.color]} dark />
              <Lane {...common} h={26} track="tcards" inner half="bottom" items={itemsOf("tcards", plan.tcards)} label={(x) => `◧ ${x.value}`} color={(x) => CARD_COLORS[x.color]} dark />
            </Lane>
            <Lane {...common} h={24} track="zooms" items={itemsOf("zooms", plan.zooms)} label={(x) => `🔍 ×${(+x.z).toFixed(1)}${x.what ? " · " + x.what : ""}`} color={() => "#2f6fb5"} />
            <Lane {...common} h={22} track="talk" items={itemsOf("talk", plan.talk)} label={() => "صورت تمام‌صفحه"} color={() => "#2d6aa3"} />
            {/* V1 clips */}
            <div className="tl-lane v1" style={{ height: 46 }} onPointerDown={(e) => {
              if (p.tool === "razor") { e.stopPropagation(); razor(e); return; }
              if (!seq) {   // whole-recording view: the part between the nearest razor marks is the clip
                e.stopPropagation();
                const s = map.inv(xFromClient(e.clientX));
                const sp = [plan.start, ...(plan.splits || []), plan.end].sort((a, b) => a - b);
                const a = Math.max(...sp.filter((x) => x <= s)), b = Math.min(...sp.filter((x) => x > s));
                if (isFinite(a) && isFinite(b)) p.onSelect({ track: "clip", id: `c|${a.toFixed(3)}|${b.toFixed(3)}` });
                p.onSeek(s);
              }
            }}>
              {seq ? cl.map((c) => {
                const x0 = (c.kind === "mg" ? c.t : c.t) * pps, w = (c.b - c.a) * pps;
                if (x0 + w < win[0] || x0 > win[1]) return null;
                const on = p.sel?.track === "clip" && p.sel.id === c.id;
                return (
                  <div key={c.id} className={`tl-clip ${c.kind} ${on ? "sel" : ""}`} style={{ transform: `translateX(${x0}px)`, width: Math.max(2, w - 1) }}
                    onPointerDown={(e) => start(e, "clip", { id: c.id, s: c.a, e: c.b })} onPointerUp={end}>
                    {c.kind === "src" && w > 40 && <Thumbs path={view.screen.path} x0={Math.max(0, win[0] - x0)} x1={Math.min(w, win[1] - x0)} t={(x) => c.a + x / pps} />}
                    {w > 70 && <span className="nm">{c.kind === "mg" ? "▶ ویدیوی درج‌شده" : view.screen.path.split(/[\\/]/).pop()}</span>}
                  </div>
                );
              }) : (
                <>
                  <div className="tl-clip src" style={{ transform: "translateX(0px)", width: view.duration * pps }}>
                    <Thumbs path={view.screen.path} x0={win[0]} x1={Math.min(view.duration * pps, win[1])} t={(x) => x / pps} />
                    <span className="nm">{view.screen.path.split(/[\\/]/).pop()}</span>
                  </div>
                  {plan.cuts.filter((c) => c.enabled !== false).map((c) => (
                    <div key={c.id} className="tl-removed" style={{ transform: `translateX(${c.s * pps}px)`, width: Math.max(1, (c.e - c.s) * pps) }} />
                  ))}
                </>
              )}
              {!seq && p.sel?.track === "clip" && (() => {
                const [, a, b] = p.sel.id.split("|").map(Number);
                return <div className="tl-clipsel" style={{ transform: `translateX(${a * pps}px)`, width: (b - a) * pps }} />;
              })()}
              {(plan.splits || []).map((s, i) => <div key={i} className="tl-split" style={{ transform: `translateX(${map.x(s)}px)` }} />)}
            </div>
            <div className="tl-lane" style={{ height: 18 }}>
              {!view.face ? <span className="muted small">بدون دوربین</span> : (plan.sync_check || []).length ? (plan.sync_check || []).map((c, i) => {
                const user = (plan.sync_fix || []).find((f) => f.by === "user" && f.s <= c.s + 0.01 && c.e <= f.e + 0.01);
                const x0 = map.x(c.s), x1 = map.x(c.e);
                if (x1 < win[0] || x0 > win[1] || x1 - x0 < 1) return null;
                const id = `${c.s}`;
                const on = p.sel?.track === "sync" && p.sel.id === id;
                return <div key={i} className={`tl-syncseg ${user ? "user" : c.fixed ? "fixed" : c.ok ? "" : "low"} ${on ? "sel" : ""}`} style={{ transform: `translateX(${x0}px)`, width: Math.max(2, x1 - x0 - 1) }}
                  title={`سینک ${(user ? user.d : c.d).toFixed(3)}s · اطمینان ${Math.min(100, Math.round(c.corr * 100))}٪${c.fixed ? " · خودکار اصلاح شد" : ""}${user ? " · دستی" : ""}`}
                  onPointerDown={(e) => { e.stopPropagation(); p.onSelect({ track: "sync", id }); }}>{x1 - x0 > 70 ? `${(user ? user.d : c.d).toFixed(2)}s · ${Math.min(100, Math.round(c.corr * 100))}٪` : ""}</div>;
              }) : (plan.dsync.length ? plan.dsync : [[1e9, 0, 0, 0] as [number, number, number, number]]).map((d, i) => {
                const from = i ? plan.dsync[i - 1][0] : plan.start;
                return <span key={i} className="tl-sync" style={{ transform: `translateX(${map.x(from)}px)` }}>⇆ دوربین {dsync(plan, from + 0.01).toFixed(2)}s</span>;
              })}
            </div>
            <div className="tl-lane a1" style={{ height: 46 }} onPointerDown={(e) => { if (p.tool === "razor") { e.stopPropagation(); razor(e); } }}>
              <canvas ref={canvas} className="tl-wave" />
            </div>
            {!seq && (
              <Lane {...common} h={24} track="cuts" items={itemsOf("cuts", plan.cuts)} color={(x) => reasonOf(x.reason).color}
                label={(x) => `${reasonOf(x.reason).label}${x.by === "ai" ? " · AI" : ""}${x.text ? " · " + x.text : ""}`}>
                <Lane {...common} h={24} track="protect" inner thin items={itemsOf("protect", plan.protect)} label={() => "پخش نمونه"} color={() => "rgba(60,170,110,.6)"} />
              </Lane>
            )}
            <div className="tl-lane" style={{ height: 22 }}>
              {plan.out_src > 0 && (["like", "sub", "bell", "comment"] as const).map((k) =>
                pt("outro", k, (plan.outro as any)[k], { like: "👍", sub: "SUB", bell: "🔔", comment: "💬" }[k], "#5fd38d"))}
            </div>
            <Words view={view} map={map} win={win} seq={seq} wordSel={p.wordSel} onWordSel={p.onWordSel} onSeek={p.onSeek} />
            {seq && plan.cuts.filter((c) => c.enabled !== false).map((c) => {
              const x = map.x(c.s);
              return x >= win[0] && x <= win[1] ? <div key={c.id} className={`tl-join ${p.sel?.track === "cuts" && p.sel.id === c.id ? "sel" : ""}`} style={{ transform: `translateX(${x}px)`, borderColor: reasonOf(c.reason).color }}
                title={`حذف‌شده: ${reasonOf(c.reason).label}${c.text ? " · " + c.text : ""} (کلیک: تنظیمات و برگرداندن)`}
                onPointerDown={(e) => { e.stopPropagation(); p.onSelect({ track: "cuts", id: c.id }); }} /> : null;
            })}
            <div className="tl-playhead" ref={playhead}><i /></div>
          </div>
        </div>
      </div>
    </div>
  );
}

// ---------------- lanes (memoised: they only re-render when their own items, the zoom or the visible window change)
interface LaneP {
  map: Map; win: [number, number]; sel: Sel | null; h: number; track: TrackKey; items: Item[];
  label: (x: Item) => string; color: (x: Item) => string; dark?: boolean; thin?: boolean; inner?: boolean; half?: "top" | "bottom";
  start: (e: React.PointerEvent, track: TrackKey, it: Item) => void; move: (e: React.PointerEvent) => void; end: () => void;
  children?: React.ReactNode;
}
const Lane = memo(function Lane(p: LaneP) {
  const body = p.items.map((x) => {
    const x0 = p.map.x(x.s), x1 = p.map.x(x.e);
    if (x1 < p.win[0] || x0 > p.win[1] || x1 - x0 < 0.5) return null;
    const on = p.sel?.track === p.track && p.sel.id === x.id;
    return (
      <div key={x.id} className={`tl-item ${p.dark ? "dark" : ""} ${p.thin ? "thin" : ""} ${p.half || ""} ${on ? "sel" : ""} ${x.enabled === false ? "off" : ""}`}
        style={{ transform: `translateX(${x0}px)`, width: Math.max(3, x1 - x0), background: p.color(x) }} title={p.label(x)}
        onPointerDown={(e) => p.start(e, p.track, x)} onPointerMove={p.move} onPointerUp={p.end}>
        <span>{p.label(x)}</span>
      </div>
    );
  });
  if (p.inner) return <>{body}</>;
  return <div className="tl-lane" style={{ height: p.h }}>{body}{p.children}</div>;
}, (a, b) => a.items === b.items && a.map === b.map && a.win === b.win && a.sel === b.sel && !a.children && !b.children);

/** Thumbnails every 96 px between x0 and x1 (pixels inside the clip); t(x) gives the source second at x. */
const Thumbs = memo(function Thumbs({ path, x0, x1, t }: { path: string; x0: number; x1: number; t: (x: number) => number }) {
  const out = [];
  const step = 96;
  for (let x = Math.floor(x0 / step) * step; x < x1 && out.length < 40; x += step) {
    out.push(<img key={x} loading="lazy" style={{ transform: `translateX(${x}px)`, width: Math.min(step, x1 - x) }} src={thumbUrl(path, +Math.max(0, t(x + step / 2)).toFixed(1), 96)} />);
  }
  return <div className="thumbs">{out}</div>;
});

const Words = memo(function Words({ view, map, win, seq, wordSel, onWordSel, onSeek }: {
  view: MtView; map: Map; win: [number, number]; seq: boolean; wordSel: [number, number] | null;
  onWordSel: (r: [number, number] | null) => void; onSeek: (s: number) => void;
}) {
  const down = useRef<number | null>(null);
  const show = map.pps >= 30;
  return (
    <div className="tl-lane words" style={{ height: 26 }} onPointerUp={() => { down.current = null; }}>
      {!show && <span className="tl-hint" style={{ transform: `translateX(${win[0] + 8}px)` }}>برای دیدن کلمه‌ها تایم‌لاین را بزرگ کنید (+ یا Ctrl/Alt + چرخ موس)</span>}
      {show && view.words.map((w, i) => {
        if (seq && !w.k) return null;
        const x = map.x(w.s);
        if (x < win[0] || x > win[1]) return null;
        return (
          <span key={i} dir="auto" className={`tl-word ${w.k ? "" : "cut"} ${wordSel && i >= wordSel[0] && i <= wordSel[1] ? "sel" : ""}`}
            style={{ transform: `translateX(${x}px)`, maxWidth: Math.max(14, map.x(w.e) - x + 24) }}
            onPointerDown={(e) => { e.stopPropagation(); down.current = i; onWordSel([i, i]); onSeek(w.s); }}
            onPointerEnter={() => { if (down.current !== null) onWordSel([Math.min(down.current, i), Math.max(down.current, i)]); }}>
            {w.w}
          </span>
        );
      })}
    </div>
  );
});
