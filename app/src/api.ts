// Engine client: works inside Tauri (engine spawned by the shell) and in a plain browser (dev engine on :8765).
import type { Job, Project } from "./types";

export const isTauri = typeof window !== "undefined" && "__TAURI_INTERNALS__" in window;

let base = "http://127.0.0.1:8765";
let token = "dev";
let ready: Promise<void> | null = null;

async function resolveEngine(): Promise<void> {
  if (isTauri) {
    const { invoke } = await import("@tauri-apps/api/core");
    for (let i = 0; i < 120; i++) {
      const info = await invoke<{ port: number; token: string; error?: string | null }>("engine_info");
      if (info.error) throw new Error(info.error);
      base = `http://127.0.0.1:${info.port}`;
      token = info.token;
      try {
        const r = await fetch(`${base}/health`);
        if (r.ok) return;
      } catch {
        /* engine still starting */
      }
      await new Promise((r) => setTimeout(r, 500));
    }
    throw new Error("موتور پردازش اجرا نشد");
  } else {
    const q = new URLSearchParams(location.search);
    if (q.get("engine")) base = q.get("engine")!;
    if (q.get("token")) token = q.get("token")!;
    for (let i = 0; i < 60; i++) {
      try {
        const r = await fetch(`${base}/health`);
        if (r.ok) return;
      } catch {
        /* retry */
      }
      await new Promise((r) => setTimeout(r, 500));
    }
    throw new Error("موتور پردازش در دسترس نیست (python engine/run_engine.py)");
  }
}

export function engineReady() {
  if (!ready) ready = resolveEngine();
  return ready;
}

export class ApiError extends Error {
  user: boolean;
  constructor(msg: string, user = false) {
    super(msg);
    this.user = user;
  }
}

export async function api<T = any>(path: string, opts: { method?: string; body?: any } = {}): Promise<T> {
  await engineReady();
  const r = await fetch(base + path, {
    method: opts.method || (opts.body !== undefined ? "POST" : "GET"),
    headers: { "Content-Type": "application/json", "X-Token": token },
    body: opts.body !== undefined ? JSON.stringify(opts.body) : undefined,
  });
  const text = await r.text();
  let data: any = null;
  try {
    data = text ? JSON.parse(text) : null;
  } catch {
    data = text;
  }
  if (!r.ok) throw new ApiError((data && data.error) || `HTTP ${r.status}`, !!(data && data.user));
  return data as T;
}

export const get = <T = any>(p: string) => api<T>(p);
export const post = <T = any>(p: string, body: any = {}) => api<T>(p, { method: "POST", body });
export const put = <T = any>(p: string, body: any) => api<T>(p, { method: "PUT", body });
export const del = <T = any>(p: string) => api<T>(p, { method: "DELETE" });

export function mediaUrl(path: string) {
  return `${base}/media?path=${encodeURIComponent(path)}&token=${encodeURIComponent(token)}`;
}
export function engineUrl(path: string) {
  return `${base}${path}${path.includes("?") ? "&" : "?"}token=${encodeURIComponent(token)}`;
}
export function thumbUrl(path: string, t = 0, w = 320) {
  return `${base}/thumb?path=${encodeURIComponent(path)}&t=${t}&w=${w}&token=${encodeURIComponent(token)}`;
}

export function subscribeJobs(cb: (j: Job) => void): () => void {
  let es: EventSource | null = null;
  let closed = false;
  engineReady().then(() => {
    if (closed) return;
    es = new EventSource(`${base}/events?token=${encodeURIComponent(token)}`);
    es.onmessage = (ev) => {
      try {
        cb(JSON.parse(ev.data));
      } catch {
        /* ignore */
      }
    };
  });
  return () => {
    closed = true;
    es?.close();
  };
}

// ---------------------------------------------------------------- native dialogs

const VIDEO = ["mp4", "mov", "mkv", "webm", "avi", "m4v", "flv", "ts", "mts", "m2ts", "wmv", "3gp", "mpg", "mpeg"];
const AUDIO = ["mp3", "wav", "m4a", "aac", "flac", "ogg", "opus"];
const IMAGE = ["png", "jpg", "jpeg", "webp", "gif", "bmp"];
export const FILTERS = {
  video: [{ name: "Video", extensions: VIDEO }],
  media: [{ name: "Media", extensions: [...VIDEO, ...AUDIO, ...IMAGE] }],
  image: [{ name: "Image", extensions: IMAGE }],
  audio: [{ name: "Audio", extensions: AUDIO }],
};

export async function pickFiles(filters = FILTERS.video, multiple = true): Promise<string[]> {
  if (isTauri) {
    const { open } = await import("@tauri-apps/plugin-dialog");
    const r = await open({ multiple, filters, directory: false });
    if (!r) return [];
    return (Array.isArray(r) ? r : [r]).map(String);
  }
  const v = window.prompt("مسیر کامل فایل(ها) را وارد کنید (با ; جدا کنید):");
  return v ? v.split(";").map((s) => s.trim()).filter(Boolean) : [];
}

export async function pickFolder(): Promise<string | null> {
  if (isTauri) {
    const { open } = await import("@tauri-apps/plugin-dialog");
    const r = await open({ directory: true, multiple: false });
    return r ? String(r) : null;
  }
  return window.prompt("مسیر پوشه را وارد کنید:");
}

export async function openExternal(url: string) {
  if (isTauri) {
    const { openUrl } = await import("@tauri-apps/plugin-opener");
    await openUrl(url);
  } else window.open(url, "_blank");
}

export async function onFileDrop(cb: (paths: string[]) => void): Promise<() => void> {
  if (!isTauri) return () => {};
  const { getCurrentWebview } = await import("@tauri-apps/api/webview");
  const un = await getCurrentWebview().onDragDropEvent((e) => {
    if (e.payload.type === "drop") cb(e.payload.paths);
  });
  return un;
}

export const reveal = (path: string) => post("/fs/reveal", { path });
export const openPath = (path: string) => post("/fs/open", { path });

export const loadProject = (id: string) => get<Project>(`/projects/${id}`);
export const saveProject = (p: Project, snapshot = false) => put<Project>(`/projects/${p.id}`, { ...p, _snapshot: snapshot });
