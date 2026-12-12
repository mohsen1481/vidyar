// Multi-track timeline (Premiere-like) in screen-recording seconds. Every item can be selected, moved and trimmed.
import { useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { thumbUrl } from "../api";
import { CARD_COLORS, Item, MtView, Plan, dsync, fmt, reasonOf } from "./tl";

export type TrackKey = "cuts" | "protect" | "zooms" | "chapters" | "cards" | "tcards" | "talk" | "broll" | "inserts" | "outro" | "plan";
export interface Sel { track: TrackKey; id: string }

interface Props {
  view: MtView;
  plan: Plan;
  time: number;
  onSeek: (s: number) => void;
  sel: Sel | null;
  onSelect: (s: Sel | null) => void;
  onItem: (track: TrackKey, item: Item, commit: boolean) => void;
  onPlan: (patch: Partial<Plan>, commit: boolean) => void;
  peaks: number[] | null;
  perSec: number;
  wordSel: [number, number] | null;
  onWordSel: (r: [number, number] | null) => void;
}

const ROWS: { key: string; label: string; h: number }[] = [
  { key: "modes", label: "حالت‌ها", h: 26 },
  { key: "screen", label: "اسکرین", h: 40 },
  { key: "face", label: "دوربین", h: 26 },
  { key: "audio", label: "صدا", h: 54 },
  { key: "cuts", label: "کات‌ها", h: 30 },
  { key: "zooms", label: "زوم", h: 26 },
  { key: "chapters", label: "فصل‌ها", h: 26 },
  { key: "cards", label: "کارت‌ها", h: 26 },
  { key: "talk", label: "توضیح (صورت)", h: 26 },
  { key: "broll", label: "اینترو / درج", h: 26 },
  { key: "outro", label: "اوترو", h: 26 },
  { key: "words", label: "متن", h: 30 },
];
const MODE_COL: Record<string, string> = { intro: "#8e4ec6", main: "#2b2340", talk: "#0d74ce", vert: "#ad5700", outro: "#30a46c" };
const MODE_LABEL: Record<string, string> = { intro: "اینترو", main: "اسکرین", talk: "توضیح", vert: "عمودی", outro: "اوترو" };

type Drag = { track: TrackKey; id: string; mode: "move" | "l" | "r" | "pt"; x0: number; orig: Item; key?: string } | null;

export default function Timeline(p: Props) {
  const { view, plan } = p;
  const dur = Math.max(1, view.duration);
  const scroller = useRef<HTMLDivElement>(null);
  const canvas = useRef<HTMLCanvasElement>(null);
  const [pps, setPps] = useState(() => +(localStorage.getItem("vidyar.pps") || 12));
  const [scroll, setScroll] = useState(0);
  const [vw, setVw] = useState(800);
  const drag = useRef<Drag>(null);
  const [, force] = useState(0);
  const width = dur * pps;

  useLayoutEffect(() => {
    const el = scroller.current;
    if (!el) return;
    const ro = new ResizeObserver(() => setVw(el.clientWidth));
    ro.observe(el);
    setVw(el.clientWidth);
    return () => ro.disconnect();
  }, []);
  useEffect(() => localStorage.setItem("vidyar.pps", String(pps)), [pps]);

  // keep the playhead visible while playing
  useEffect(() => {
    const el = scroller.current;
    if (!el || drag.current) return;
    const x = p.time * pps;
    if (x < el.scrollLeft + 40 || x > el.scrollLeft + el.clientWidth - 40) el.scrollLeft = Math.max(0, x - el.clientWidth * 0.3);
  }, [p.time, pps]);

  const xToT = (clientX: number) => {
    const el = scroller.current!;
    const r = el.getBoundingClientRect();
    return Math.max(0, Math.min(dur, (clientX - r.left + el.scrollLeft - 110) / pps));
  };

  function onWheel(e: React.WheelEvent) {
    if (!(e.ctrlKey || e.metaKey)) return;
    e.preventDefault();
    const t = xToT(e.clientX);
    const np = Math.max(1, Math.min(400, pps * (e.deltaY < 0 ? 1.25 : 0.8)));
    setPps(np);
    requestAnimationFrame(() => {
      const el = scroller.current!;
      const r = el.getBoundingClientRect();
      el.scrollLeft = t * np - (e.clientX - r.left - 110);
    });
  }

  // ---------------- waveform (only the visible part is drawn)
  useEffect(() => {
    const c = canvas.current;
    if (!c) return;
    const w = Math.max(10, vw - 110), h = 54;
    c.width = w;
    c.height = h;
    const g = c.getContext("2d")!;
    g.clearRect(0, 0, w, h);
    const peaks = p.peaks;
    const kept = view.segments.filter((k) => k.kind === "src").map((k) => [k.source_from, k.source_from + k.duration]);
    let ki = 0;
    for (let x = 0; x < w; x++) {
      const t = (scroll + x) / pps;
      while (ki < kept.length && kept[ki][1] < t) ki++;
      const isKept = ki < kept.length && kept[ki][0] <= t && t <= kept[ki][1];
      let v = 0;
      if (peaks) {
        const a = Math.floor(t * p.perSec), b = Math.max(a + 1, Math.floor((t + 1 / pps) * p.perSec));
        for (let i = a; i < b && i < peaks.length; i++) v = Math.max(v, peaks[i]);
      }
      const hh = (v / 127) * (h / 2 - 2);
      g.fillStyle = isKept ? "#7c66dc" : "rgba(229,72,77,0.55)";
      g.fillRect(x, h / 2 - hh, 1, Math.max(1, hh * 2));
    }
  }, [p.peaks, scroll, pps, vw, view.segments]);

  // ---------------- drag
  function startDrag(e: React.PointerEvent, track: TrackKey, it: Item, key?: string) {
    e.stopPropagation();
    p.onSelect({ track, id: it.id });
    const tgt = e.currentTarget as HTMLElement;
    const r = tgt.getBoundingClientRect();
    const off = e.clientX - r.left;
    const mode = key ? "pt" : off < 6 ? "l" : off > r.width - 6 ? "r" : "move";
    drag.current = { track, id: it.id, mode, x0: e.clientX, orig: { ...it }, key };
    (e.target as HTMLElement).setPointerCapture?.(e.pointerId);
  }
  function snap(t: number) {
    const tol = 6 / pps;
    let best = t, d = tol;
    for (const w of view.words) {
      for (const x of [w.s, w.e]) if (Math.abs(x - t) < d) { d = Math.abs(x - t); best = x; }
      if (w.s > t + 1) break;
    }
    if (Math.abs(p.time - t) < d) best = p.time;
    return +best.toFixed(3);
  }
  function moveDrag(e: React.PointerEvent, commit: boolean) {
    const d = drag.current;
    if (!d) return;
    const dt = (e.clientX - d.x0) / pps;
    const o = d.orig;
    let it: Item = { ...o };
    if (d.mode === "pt") {
      if (d.track === "outro") {
        p.onPlan({ outro: { ...plan.outro, [d.key!]: snap(o.s + dt) } }, commit);
      } else if (d.track === "plan") {
        p.onPlan({ [d.key!]: snap(o.s + dt) } as any, commit);
      } else if (d.track === "inserts") {
        p.onItem("inserts", { ...o, at: snap(o.s + dt) }, commit);
      }
      if (commit) drag.current = null;
      force((x) => x + 1);
      return;
    }
    if (d.mode === "move") { it.s = snap(o.s + dt); it.e = +(it.s + (o.e - o.s)).toFixed(3); }
    if (d.mode === "l") it.s = Math.min(snap(o.s + dt), o.e - 0.1);
    if (d.mode === "r") it.e = Math.max(snap(o.e + dt), o.s + 0.1);
    if (Math.abs(e.clientX - d.x0) < 2 && commit) { drag.current = null; return; }
    it.by = "user";
    p.onItem(d.track, it, commit);
    if (commit) drag.current = null;
  }

  // ---------------- word range selection (for "cut these words")
  const wordDown = useRef<number | null>(null);

  const visible = (s: number, e: number) => e * pps >= scroll - 50 && s * pps <= scroll + vw + 50;
  const box = (s: number, e: number) => ({ left: s * pps, width: Math.max(2, (e - s) * pps) });

  const modes = useMemo(() => {
    const out: { s: number; e: number; m: string }[] = [];
    const pts = new Set<number>([plan.start, plan.end, plan.intro_end, plan.out_src || plan.end]);
    plan.talk.forEach((x) => { pts.add(x.s); pts.add(x.e); });
    if (plan.vert) { pts.add(plan.vert.s); pts.add(plan.vert.e); }
    const arr = [...pts].filter((x) => x >= plan.start && x <= plan.end).sort((a, b) => a - b);
    for (let i = 0; i + 1 < arr.length; i++) {
      const s = arr[i], e = arr[i + 1], mid = (s + e) / 2;
      const m = mid < plan.intro_end ? "intro" : plan.out_src && mid >= plan.out_src ? "outro" : plan.vert && mid >= plan.vert.s && mid < plan.vert.e ? "vert" : plan.talk.some((x) => x.s <= mid && mid < x.e) ? "talk" : "main";
      if (out.length && out[out.length - 1].m === m) out[out.length - 1].e = e;
      else out.push({ s, e, m });
    }
    return out;
  }, [plan]);

  const isSel = (track: TrackKey, id: string) => p.sel?.track === track && p.sel.id === id;
  const ticks = useMemo(() => {
    const step = [0.5, 1, 2, 5, 10, 15, 30, 60, 120, 300].find((s) => s * pps >= 70) || 600;
    const out: number[] = [];
    for (let t = Math.floor(scroll / pps / step) * step; t * pps < scroll + vw && t <= dur; t += step) if (t >= 0) out.push(t);
    return out;
  }, [pps, scroll, vw, dur]);

  const thumbs = useMemo(() => {
    const step = 72 / pps;
    const out: number[] = [];
    for (let t = Math.floor(scroll / pps / step) * step; t * pps < scroll + vw && t < dur; t += step) if (t >= 0) out.push(+t.toFixed(2));
    return out.slice(0, 40);
  }, [pps, scroll, vw, dur]);

  const generic = (track: TrackKey, items: Item[], label: (x: Item) => string, color: (x: Item) => string, cls = "") =>
    items.filter((x) => visible(x.s, x.e)).map((x) => (
      <div key={x.id} className={`tl-item ${cls} ${isSel(track, x.id) ? "sel" : ""} ${x.enabled === false ? "off" : ""}`}
        style={{ ...box(x.s, x.e), background: color(x) }} title={label(x)}
        onPointerDown={(e) => startDrag(e, track, x)} onPointerMove={(e) => moveDrag(e, false)} onPointerUp={(e) => moveDrag(e, true)}>
        <span>{label(x)}</span>
      </div>
    ));

  const marker = (track: TrackKey, key: string, t: number, label: string, color: string) => (
    <div key={key} className={`tl-pt ${isSel(track, key) ? "sel" : ""}`} style={{ left: t * pps, borderColor: color }} title={`${label} ${fmt(t)}`}
      onPointerDown={(e) => startDrag(e, track, { id: key, s: t, e: t }, key)} onPointerMove={(e) => moveDrag(e, false)} onPointerUp={(e) => moveDrag(e, true)}>
      <span style={{ background: color }}>{label}</span>
    </div>
  );

  return (
    <div className="mt-tl" dir="ltr">
      <div className="tl-tools">
        <button onClick={() => setPps(Math.max(1, pps * 0.7))}>－</button>
        <input type="range" min={1} max={400} value={pps} onChange={(e) => setPps(+e.target.value)} />
        <button onClick={() => setPps(Math.min(400, pps * 1.4))}>＋</button>
        <button onClick={() => { const el = scroller.current!; setPps(Math.max(1, (el.clientWidth - 130) / dur)); el.scrollLeft = 0; }}>⤢</button>
        <span className="muted small">Ctrl + چرخ موس = زوم تایم‌لاین · کشیدن لبه‌ها = کوتاه/بلند · Delete = حذف</span>
      </div>
      <div className="tl-scroll" ref={scroller} onScroll={(e) => setScroll((e.target as HTMLDivElement).scrollLeft)} onWheel={onWheel}>
        <div className="tl-inner" style={{ width: width + 120 }}>
          <div className="tl-heads">
            <div className="tl-head ruler-h" />
            {ROWS.map((r) => <div key={r.key} className="tl-head" style={{ height: r.h }}>{r.label}</div>)}
          </div>
          <div className="tl-lanes" style={{ width }} onPointerDown={(e) => { if (e.target === e.currentTarget || (e.target as HTMLElement).classList.contains("tl-lane")) { p.onSelect(null); p.onSeek(xToT(e.clientX)); } }}>
            <div className="tl-ruler" onPointerDown={(e) => { e.stopPropagation(); p.onSeek(xToT(e.clientX)); }}>
              {ticks.map((t) => <span key={t} style={{ left: t * pps }}>{fmt(t).replace(/\.0$/, "")}</span>)}
            </div>
            {/* modes */}
            <div className="tl-lane" style={{ height: 26 }}>
              {modes.filter((m) => visible(m.s, m.e)).map((m, i) => (
                <div key={i} className="tl-mode" style={{ ...box(m.s, m.e), background: MODE_COL[m.m] }}>{MODE_LABEL[m.m]}</div>
              ))}
              {marker("plan", "intro_end", plan.intro_end, "پایان اینترو", "#c084fc")}
              {plan.out_src > 0 && marker("plan", "out_src", plan.out_src, "شروع اوترو", "#4ade80")}
            </div>
            {/* screen */}
            <div className="tl-lane screen" style={{ height: 40 }}>
              {thumbs.map((t) => <img key={t} src={thumbUrl(view.screen.path, t, 96)} style={{ left: t * pps, width: 72 }} loading="lazy" />)}
            </div>
            {/* face */}
            <div className="tl-lane" style={{ height: 26 }}>
              {view.face ? (
                <div className="tl-mode" style={{ left: 0, width: dur * pps, background: "#1f3b57" }}>
                  {(plan.dsync.length ? plan.dsync : [[1e9, 0, 0, 0]]).map((d, i) => {
                    const from = i ? plan.dsync[i - 1][0] : 0;
                    return <span key={i} className="tl-sync" style={{ left: from * pps }}>⇆ {dsync(plan, from + 0.01).toFixed(2)}s</span>;
                  })}
                </div>
              ) : <span className="muted small">بدون دوربین</span>}
            </div>
            {/* audio */}
            <div className="tl-lane" style={{ height: 54 }}>
              <canvas ref={canvas} style={{ position: "absolute", left: scroll, top: 0 }} />
            </div>
            {/* cuts + protected playback */}
            <div className="tl-lane" style={{ height: 30 }}>
              {generic("protect", plan.protect, () => "پخش نمونه (بدون کات)", () => "rgba(48,164,108,.55)", "thin")}
              {generic("cuts", plan.cuts, (x) => `${reasonOf(x.reason).label}${x.by === "ai" ? " · AI" : ""}${x.text ? " · " + x.text : ""}`, (x) => reasonOf(x.reason).color)}
            </div>
            <div className="tl-lane" style={{ height: 26 }}>
              {generic("zooms", plan.zooms, (x) => `🔍 ×${(+x.z).toFixed(1)}`, () => "#0d74ce")}
            </div>
            <div className="tl-lane" style={{ height: 26 }}>
              {generic("chapters", plan.chapters, (x) => x.text, () => "#3a2d63")}
            </div>
            <div className="tl-lane" style={{ height: 26 }}>
              {generic("cards", plan.cards, (x) => `${x.title} ${x.value}`, (x) => CARD_COLORS[x.color] + "cc", "dark")}
              {generic("tcards", plan.tcards, (x) => `◧ ${x.title} ${x.value}`, (x) => CARD_COLORS[x.color] + "99", "dark")}
            </div>
            <div className="tl-lane" style={{ height: 26 }}>
              {generic("talk", plan.talk, () => "صورت تمام‌صفحه", () => "#0d74ce")}
            </div>
            <div className="tl-lane" style={{ height: 26 }}>
              {generic("broll", plan.broll, (x) => `▣ ${x.label || x.kind}`, () => "#e5484d")}
              {plan.inserts.map((x) => marker("inserts", x.id, x.at, "▶ ویدیو", "#0090ff"))}
              {plan.sample_pill?.text && marker("plan", "sample_pill", plan.sample_pill.s, plan.sample_pill.text, "#ff8b8b")}
            </div>
            <div className="tl-lane" style={{ height: 26 }}>
              {plan.out_src > 0 && (["like", "sub", "bell", "comment"] as const).map((k) =>
                marker("outro", k, (plan.outro as any)[k], { like: "👍", sub: "SUB", bell: "🔔", comment: "💬" }[k], "#4ade80"))}
            </div>
            {/* transcript */}
            <div className="tl-lane words" style={{ height: 30 }} onPointerUp={() => { wordDown.current = null; }}>
              {pps < 40 && <span className="tl-hint" style={{ left: scroll + 8 }}>برای دیدن و انتخاب کلمه‌ها، تایم‌لاین را زوم کنید (Ctrl + چرخ موس)</span>}
              {pps >= 40 && view.words.map((w, i) => visible(w.s, w.e) && (
                <span key={i} dir="auto" className={`tl-word ${w.k ? "" : "cut"} ${p.wordSel && i >= p.wordSel[0] && i <= p.wordSel[1] ? "sel" : ""}`}
                  style={{ left: w.s * pps, maxWidth: Math.max(14, (w.e - w.s) * pps + 30) }}
                  onPointerDown={(e) => { e.stopPropagation(); wordDown.current = i; p.onWordSel([i, i]); p.onSeek(w.s); }}
                  onPointerEnter={() => { if (wordDown.current !== null) p.onWordSel([Math.min(wordDown.current, i), Math.max(wordDown.current, i)]); }}>
                  {w.w}
                </span>
              ))}
            </div>
            <div className="tl-playhead" style={{ left: p.time * pps }} />
          </div>
        </div>
      </div>
    </div>
  );
}
