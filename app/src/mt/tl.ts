// Timeline data of the mohtips method (mirrors engine/vidyar_engine/mt/plan.py).
export type Item = { id: string; s: number; e: number; by?: string; [k: string]: any };
export interface Plan {
  asr_prompt: string; watermark: string; dsync: [number, number, number, number][];
  start: number; end: number; silence_keep: number;
  cuts: Item[]; protect: Item[]; mg_file: string; mg_dur: number; inserts: { id: string; at: number; by?: string }[];
  intro_end: number; talk: Item[]; out_src: number; vert: { s: number; e: number; crop: number[] } | null;
  title1: string; title2: string; sample_pill: { text: string; s: number };
  broll: Item[]; chapters: Item[]; zooms: Item[]; cards: Item[]; tcards: Item[]; media: Item[]; splits: number[];
  aoff: { screen: number; face: number }; sync_fix: Item[]; sync_check: { s: number; e: number; d: number; exp: number; corr: number; ok: boolean; fixed?: boolean }[];
  bg: BgSpec; export_h: number; mg_segs: Item[];
  directives: { text: string; action: string; done?: boolean; what?: string; unsure?: boolean; why?: string; s?: number; e?: number; file?: string }[];
  outro: { like: number; sub: number; bell: number; comment: number; comment_text: string };
  music_under: number; screen_rows: number; locked?: Record<string, boolean>;
}
export interface BgSpec { preset?: string; style: string; top: string; bottom: string; glow1: string; glow2: string; glow3: string }

/** CSS for the edit's background (mirrors gfx.background_spec). */
export function bgCss(b: BgSpec | undefined): string {
  if (!b) return "linear-gradient(#10051e,#1e0932)";
  const lin = `linear-gradient(${b.top}, ${b.bottom})`;
  if (b.style === "linear") return `radial-gradient(circle at 100% 0, ${b.glow1}40 0, transparent 60%), ${lin}`;
  if (b.style === "radial") return `radial-gradient(circle at 50% 45%, ${b.glow1}80 0, transparent 60%), radial-gradient(circle at 50% 100%, ${b.glow3}60 0, transparent 45%), ${lin}`;
  if (b.style === "mesh") return `radial-gradient(circle at 0 0, ${b.glow1}80 0, transparent 45%), radial-gradient(circle at 100% 0, ${b.glow2}70 0, transparent 45%), radial-gradient(circle at 100% 100%, ${b.glow3}70 0, transparent 45%), ${lin}`;
  return `radial-gradient(circle at 14% 15%, ${b.glow1}70 0, transparent 42%), radial-gradient(circle at 90% 90%, ${b.glow2}55 0, transparent 40%), radial-gradient(circle at 52% 52%, ${b.glow3}50 0, transparent 55%), ${lin}`;
}

export interface Seg { kind: "src" | "mg"; source_from: number; duration: number; timeline_at: number; src_at?: number }
export interface StepState { done: boolean; stale: boolean; at?: number; report?: any }
export interface MtView {
  plan: Plan; steps: Record<string, StepState>; segments: Seg[]; total: number; sil: [number, number][];
  words: { w: string; s: number; e: number; k: boolean }[]; duration: number;
  screen: { path: string; id: string }; face: { path: string; id: string } | null;
  sync_windows: [number, number, number][]; verbatim: Record<string, string>;
  pool: { id: string; path: string; kind: string; dur: number; note: string; label: string }[];
  proxies: { screen: string | null; face: string | null }; heights: number[]; screen_h: number; bg_presets: Record<string, BgSpec>;
}

/** Timecode like Premiere (mm:ss:ff at 30 fps). */
export const tc = (s: number) => {
  if (!isFinite(s) || s < 0) s = 0;
  const f = Math.floor((s % 1) * 30), x = Math.floor(s) % 60, m = Math.floor(s / 60) % 60, h = Math.floor(s / 3600);
  const p = (n: number) => (n < 10 ? "0" : "") + n;
  return (h ? h + ":" : "") + p(m) + ":" + p(x) + ":" + p(f);
};

/** Kept clips of the sequence, split by razor marks: [{a, b (source), t (sequence)}]; MG inserts as kind "mg". */
export function clips(segs: Seg[], splits: number[]) {
  const out: { id: string; kind: "src" | "mg"; a: number; b: number; t: number }[] = [];
  const sp = [...(splits || [])].sort((x, y) => x - y);
  for (const k of segs) {
    if (k.kind === "mg") { out.push({ id: `mg|${k.src_at ?? 0}`, kind: "mg", a: 0, b: k.duration, t: k.timeline_at }); continue; }
    const a0 = k.source_from, b0 = a0 + k.duration;
    let a = a0;
    for (const x of sp) {
      if (x > a + 0.04 && x < b0 - 0.04) {
        out.push({ id: `c|${a.toFixed(3)}|${x.toFixed(3)}`, kind: "src", a, b: x, t: k.timeline_at + (a - a0) });
        a = x;
      }
    }
    out.push({ id: `c|${a.toFixed(3)}|${b0.toFixed(3)}`, kind: "src", a, b: b0, t: k.timeline_at + (a - a0) });
  }
  return out;
}

export const uid = () => Math.random().toString(16).slice(2, 10);

export function s2t(segs: Seg[], s: number): number {
  const src = segs.filter((k) => k.kind === "src");
  for (const k of src) {
    const a = k.source_from, b = a + k.duration;
    if (s < a) return k.timeline_at;
    if (s <= b) return k.timeline_at + (s - a);
  }
  const l = segs[segs.length - 1];
  return l ? l.timeline_at + l.duration : 0;
}

export function t2s(segs: Seg[], t: number): number {
  const src = segs.filter((k) => k.kind === "src");
  for (const k of src) if (t < k.timeline_at + k.duration) return k.source_from + Math.max(0, t - k.timeline_at);
  const k = src[src.length - 1];
  return k ? k.source_from + k.duration : 0;
}

/** Next kept source second at or after s (for skipping removed parts while playing). */
export function nextKept(segs: Seg[], s: number): number | null {
  for (const k of segs) {
    if (k.kind !== "src") continue;
    if (s < k.source_from - 0.01) return k.source_from;
    if (s < k.source_from + k.duration - 0.02) return null;
  }
  return -1;
}

export function dsync(plan: Plan, s: number): number {
  for (const f of plan.sync_fix || []) if (f.s <= s && s < f.e) return f.d;
  const ds = plan.dsync || [];
  if (!ds.length) return 0;
  for (const [until, base, ref, slope] of ds) if (s < until) return base + (s - ref) * slope;
  const u = ds[ds.length - 1];
  return u[1] + (s - u[2]) * u[3];
}

export function modeAt(plan: Plan, s: number): string {
  if ((plan.mg_segs || []).some((g) => g.s <= s && s < g.e) && !(plan.out_src && s >= plan.out_src)) return "mgfx";
  if (s < plan.intro_end) return "intro";
  if (plan.out_src && s >= plan.out_src) return "outro";
  if (plan.vert && s >= plan.vert.s && s < plan.vert.e) return "vert";
  if (plan.talk.some((x) => x.s <= s && s < x.e)) return "talk";
  return "main";
}

export const fmt = (s: number) => {
  if (!isFinite(s)) return "0:00";
  const m = Math.floor(s / 60), x = s - m * 60;
  return `${m}:${x < 10 ? "0" : ""}${x.toFixed(1)}`;
};

export const REASON: Record<string, { label: string; color: string }> = {
  retake: { label: "تکرار / جمله‌ی ناقص", color: "#e5484d" },
  false_start: { label: "شروع اشتباه", color: "#e5484d" },
  correction: { label: "اصلاح حرف", color: "#f76b15" },
  stutter: { label: "لکنت", color: "#d6409f" },
  filler: { label: "اِ / اوم", color: "#ffb224" },
  cough: { label: "سرفه / صدا", color: "#a18072" },
  aside: { label: "حرف با خود", color: "#8e4ec6" },
  wait: { label: "انتظار / تایپ", color: "#6e56cf" },
  insert: { label: "جایگزین با ویدیو", color: "#0090ff" },
  manual: { label: "دستی", color: "#30a46c" },
};
export const reasonOf = (r: string) => REASON[r] || { label: r, color: "#e5484d" };
export const CARD_COLORS: Record<string, string> = { YEL: "#ffd23f", RED: "#ff404c", GRN: "#3ddc97", PUR: "#965aff", WHT: "#ffffff" };
