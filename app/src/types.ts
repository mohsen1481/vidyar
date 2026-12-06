export interface Job {
  id: string;
  kind: string;
  title: string;
  project_id: string | null;
  status: "queued" | "running" | "done" | "error" | "cancelled";
  progress: number;
  message: string;
  result: any;
  error: string | null;
  created: number;
}

export interface Probe {
  duration: number;
  width?: number;
  height?: number;
  fps?: number;
  has_video: boolean;
  has_audio: boolean;
  vcodec?: string;
  size?: number;
}

export interface Source {
  id: string;
  path: string;
  name: string;
  role: "screen" | "face" | "main" | "extra" | "";
  probe: Probe;
  proxy: string | null;
  face?: { found: boolean; cx: number; cy: number };
}

export interface Removal {
  id: string;
  s: number;
  e: number;
  reason: "silence" | "filler" | "retake" | "stutter" | "deadair" | "manual" | "script";
  enabled: boolean;
  text?: string;
}

export interface Word {
  w: string;
  s: number;
  e: number;
  p?: number;
}

export interface Cue {
  id: string;
  s: number;
  e: number;
  text: string;
  words: { w: string; s: number; e: number }[];
  edited?: boolean;
}

export interface Range {
  id: string;
  s: number;
  e: number;
  auto?: boolean;
  ai?: boolean;
}

export interface Zoom extends Range {
  x: number;
  y: number;
  z: number;
  enabled?: boolean;
}

export interface Overlay extends Range {
  type: "text" | "lower_third" | "image" | "video" | "callout" | "keyword" | "clip";
  icon?: string;
  source_s?: number;
  label?: string;
  director?: boolean;
  text?: string;
  style?: string;
  asset?: string;
  x?: number;
  y?: number;
  w?: number;
  size?: number;
  color?: string;
  fullscreen?: boolean;
  enabled?: boolean;
}

export interface ReelCandidate {
  id: string;
  title: string;
  score: number;
  reason: string;
  pieces: { s: number; e: number }[];
  duration: number;
  text: string;
  render?: { path: string; duration: number };
}

export interface Project {
  id: string;
  name: string;
  created: number;
  updated: number;
  sources: Source[];
  assets: { id: string; path: string; name: string; kind: string }[];
  master: string;
  sync: { offset: number; drift: number; confidence: number; reliable: boolean; linear?: boolean; vmap?: number[][]; lipsync?: any; av_fix?: number } | null;
  audio_source: string;
  audio_quality: Record<string, { score: number; snr_db: number; bandwidth_hz: number }>;
  transcript: { language: string; words: Word[]; engine: string } | null;
  cuts: { settings: any; removals: Removal[]; done: boolean; stats?: any; ai_review?: any };
  layout: { mode: string; pip: any; face_ranges: Range[]; screen_ranges: Range[] };
  zooms: Zoom[];
  overlays: Overlay[];
  subtitles: { enabled: boolean; burn: boolean; cues: Cue[]; language: string; style: any; translations: Record<string, Cue[]>; burn_language?: string };
  music: { enabled?: boolean; asset: string };
  qc: any;
  notes: string;
  recipe: string;
  screen: { style: string; radius: number; margin: number; taskbar: any; taskbar_auto: any };
  motion: { id: string; s: number; e: number; enabled?: boolean; why?: string; scenes: { type: string; data: any; ms: number; me: number }[] }[];
  director: any;
  sfx: string;
  audio: any;
  brand: any;
  export: any;
  reels: { candidates: ReelCandidate[]; settings: any; topic: string };
  style_template: any;
  youtube: any;
  renders: any[];
  steps: Record<string, any>;
  [k: string]: any;
}
