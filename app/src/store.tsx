import React, { createContext, useCallback, useContext, useEffect, useRef, useState } from "react";
import { get, post, put, subscribeJobs } from "./api";
import { fmtSize, t } from "./i18n";
import type { Job } from "./types";

export type Page = "setup" | "home" | "new" | "editor" | "styles" | "queue" | "settings" | "help";

interface Toast {
  id: number;
  kind: "ok" | "err" | "info";
  text: string;
}

interface ModalSpec {
  title: string;
  body: React.ReactNode;
  actions: { label: string; kind?: "primary" | "danger" | "ghost"; value: string }[];
  resolve: (v: string) => void;
}

interface Ctx {
  page: Page;
  projectId: string | null;
  go: (p: Page, projectId?: string | null) => void;
  settings: any;
  setSettings: (patch: any) => Promise<void>;
  deps: any;
  refreshDeps: () => Promise<any>;
  jobs: Record<string, Job>;
  toast: (text: string, kind?: Toast["kind"]) => void;
  ask: (title: string, body: React.ReactNode, actions: ModalSpec["actions"]) => Promise<string>;
  waitJob: (job: Job) => Promise<Job>;
  ensureDeps: (ids: string[]) => Promise<boolean>;
  ensureWhisper: () => Promise<"ok" | "api" | "cancel">;
  onJobDone: (fn: (j: Job) => void) => () => void;
}

const AppCtx = createContext<Ctx>(null as any);
export const useApp = () => useContext(AppCtx);

export function AppProvider({ children }: { children: React.ReactNode }) {
  const [page, setPage] = useState<Page>("home");
  const [projectId, setProjectId] = useState<string | null>(localStorage.getItem("vidyar.lastProject"));
  const [settings, setSettingsState] = useState<any>(null);
  const [deps, setDeps] = useState<any>(null);
  const [jobs, setJobs] = useState<Record<string, Job>>({});
  const [toasts, setToasts] = useState<Toast[]>([]);
  const [modal, setModal] = useState<ModalSpec | null>(null);
  const waiters = useRef<Record<string, ((j: Job) => void)[]>>({});
  const doneListeners = useRef<Set<(j: Job) => void>>(new Set());

  const toast = useCallback((text: string, kind: Toast["kind"] = "info") => {
    const id = Date.now() + Math.random();
    setToasts((ts) => [...ts, { id, kind, text }]);
    setTimeout(() => setToasts((ts) => ts.filter((x) => x.id !== id)), kind === "err" ? 9000 : 4500);
  }, []);

  const go = useCallback((p: Page, pid?: string | null) => {
    if (pid !== undefined) {
      setProjectId(pid);
      if (pid) localStorage.setItem("vidyar.lastProject", pid);
    }
    setPage(p);
  }, []);

  const refreshDeps = useCallback(async () => {
    const d = await get("/deps");
    setDeps(d);
    return d;
  }, []);

  const setSettings = useCallback(async (patch: any) => {
    const s = await put("/settings", patch);
    setSettingsState(s);
  }, []);

  useEffect(() => {
    get("/settings").then((s) => {
      setSettingsState(s);
      if (!s.first_run_done) setPage("setup");
    });
    refreshDeps().catch(() => {});
    get<Job[]>("/jobs").then((list) => setJobs(Object.fromEntries(list.map((j) => [j.id, j]))));
    return subscribeJobs((j) => {
      setJobs((prev) => ({ ...prev, [j.id]: j }));
      if (["done", "error", "cancelled"].includes(j.status)) {
        (waiters.current[j.id] || []).forEach((fn) => fn(j));
        delete waiters.current[j.id];
        doneListeners.current.forEach((fn) => fn(j));
      }
    });
  }, [refreshDeps]);

  const ask = useCallback(
    (title: string, body: React.ReactNode, actions: ModalSpec["actions"]) =>
      new Promise<string>((resolve) => setModal({ title, body, actions, resolve })),
    [],
  );

  const waitJob = useCallback((job: Job) => {
    if (["done", "error", "cancelled"].includes(job.status)) return Promise.resolve(job);
    return new Promise<Job>((resolve) => {
      (waiters.current[job.id] ||= []).push(resolve);
      // in case the event was missed
      setTimeout(async () => {
        const j = await get<Job>(`/jobs/${job.id}`).catch(() => null);
        if (j && ["done", "error", "cancelled"].includes(j.status)) {
          (waiters.current[job.id] || []).forEach((fn) => fn(j));
          delete waiters.current[job.id];
        }
      }, 1500);
    });
  }, []);

  const installWithConsent = useCallback(
    async (id: string, name: string, sizeMb: number, why: string) => {
      const v = await ask(
        t("نیاز به دانلود"),
        <div>
          <p>{why}</p>
          <p>
            <b>{name}</b> {t("روی سیستم شما نصب نیست.")}
          </p>
          <p className="muted">
            {t("حجم تقریبی")}: {fmtSize(sizeMb)} — {t("دانلود فقط با اجازه شما و داخل خود برنامه انجام می‌شود.")}
          </p>
        </div>,
        [
          { label: t("دانلود و نصب"), kind: "primary", value: "yes" },
          { label: t("فعلاً نه"), kind: "ghost", value: "no" },
        ],
      );
      if (v !== "yes") return false;
      const job = await post<Job>(`/deps/${id}/install`);
      toast(t("دانلود {name} شروع شد", { name }), "info");
      const res = await waitJob(job);
      await refreshDeps();
      if (res.status !== "done") {
        toast(res.error || t("نصب انجام نشد"), "err");
        return false;
      }
      if (res.result?.message) toast(res.result.message, "info");
      toast(t("{name} نصب شد", { name }), "ok");
      return true;
    },
    [ask, refreshDeps, toast, waitJob],
  );

  const ensureDeps = useCallback(
    async (ids: string[]) => {
      const d = deps || (await refreshDeps());
      for (const id of ids) {
        const tool = d.tools.find((x: any) => x.id === id);
        if (!tool || tool.installed) continue;
        const ok = await installWithConsent(id, tool.name, tool.size_mb, tool.desc);
        if (!ok) return false;
      }
      return true;
    },
    [deps, refreshDeps, installWithConsent],
  );

  const ensureWhisper = useCallback(async (): Promise<"ok" | "api" | "cancel"> => {
    const s = settings || (await get("/settings"));
    if (s.transcription.engine === "api") return "api";
    const d = await refreshDeps();
    const id = s.transcription.local_model || d.recommended_whisper;
    const m = d.whisper.find((x: any) => x.id === id);
    if (m?.installed) return "ok";
    const weak = d.hardware.tier === "weak";
    const v = await ask(
      t("مدل تبدیل گفتار به متن"),
      <div>
        <p>{t("برای کات دقیق و زیرنویس، متن ویدیو با یک مدل هوش مصنوعی استخراج می‌شود.")}</p>
        <p>
          {t("مدل پیشنهادی برای سیستم شما")}: <b>{m?.name}</b> ({fmtSize(m?.size_mb || 0)})
        </p>
        <p className={`badge ${m?.rating?.status}`}>{m?.rating?.note}</p>
        {weak && <p className="warn">{t("سیستم شما برای مدل‌های لوکال ضعیف است؛ استفاده از API (مثلاً Groq یا OpenAI) سریع‌تر و دقیق‌تر است.")}</p>}
      </div>,
      [
        { label: t("دانلود مدل"), kind: weak ? "ghost" : "primary", value: "download" },
        { label: t("استفاده از API"), kind: weak ? "primary" : "ghost", value: "api" },
        { label: t("لغو"), kind: "ghost", value: "cancel" },
      ],
    );
    if (v === "download") {
      const job = await post<Job>(`/deps/${id}/install`);
      toast(t("دانلود مدل شروع شد؛ می‌توانید کار را ادامه دهید."), "info");
      const r = await waitJob(job);
      await refreshDeps();
      if (r.status !== "done") {
        toast(r.error || t("دانلود ناموفق بود"), "err");
        return "cancel";
      }
      if (!s.transcription.local_model) await setSettings({ transcription: { local_model: id } });
      return "ok";
    }
    if (v === "api") {
      go("settings");
      toast(t("سرویس و کلید API را در بخش «تبدیل گفتار به متن» وارد کنید."), "info");
      return "cancel";
    }
    return "cancel";
  }, [settings, refreshDeps, ask, waitJob, toast, setSettings, go]);

  const onJobDone = useCallback((fn: (j: Job) => void) => {
    doneListeners.current.add(fn);
    return () => { doneListeners.current.delete(fn); };
  }, []);

  useEffect(() => {
    return onJobDone((j) => {
      if (j.status === "done" && ["render", "reels_render", "auto", "install", "style"].includes(j.kind)) toast(`${j.title}: ${t("تمام شد")}`, "ok");
      if (j.status === "error") toast(`${j.title}: ${j.error}`, "err");
    });
  }, [onJobDone, toast]);

  const value: Ctx = {
    page, projectId, go, settings, setSettings, deps, refreshDeps, jobs, toast, ask, waitJob, ensureDeps, ensureWhisper, onJobDone,
  };

  return (
    <AppCtx.Provider value={value}>
      {children}
      <div className="toasts">
        {toasts.map((x) => (
          <div key={x.id} className={`toast ${x.kind}`} onClick={() => setToasts((ts) => ts.filter((y) => y.id !== x.id))}>
            {x.text}
          </div>
        ))}
      </div>
      {modal && (
        <div className="modal-bg">
          <div className="modal">
            <h3>{modal.title}</h3>
            <div className="modal-body">{modal.body}</div>
            <div className="modal-actions">
              {modal.actions.map((a) => (
                <button
                  key={a.value}
                  className={`btn ${a.kind || ""}`}
                  onClick={() => {
                    modal.resolve(a.value);
                    setModal(null);
                  }}
                >
                  {a.label}
                </button>
              ))}
            </div>
          </div>
        </div>
      )}
    </AppCtx.Provider>
  );
}

export function useProjectJobs(projectId: string | null) {
  const { jobs } = useApp();
  return Object.values(jobs).filter((j) => j.project_id === projectId && (j.status === "running" || j.status === "queued"));
}
