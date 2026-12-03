import { useCallback, useEffect, useRef, useState } from "react";
import { loadProject, post, saveProject } from "../api";
import { fmtTime, num, t } from "../i18n";
import { useApp, useProjectJobs } from "../store";
import { Btn, Empty, Progress } from "../ui";
import type { Project } from "../types";
import Player, { PlayerHandle } from "../components/Player";
import Timeline from "../components/Timeline";
import CutsTab from "./tabs/CutsTab";
import SubtitlesTab from "./tabs/SubtitlesTab";
import SceneTab from "./tabs/SceneTab";
import AiTab from "./tabs/AiTab";
import ReelsTab from "./tabs/ReelsTab";
import ExportSheet from "./tabs/ExportSheet";
import ProjectSheet from "./tabs/ProjectSheet";

export interface TabProps {
  p: Project;
  update: (fn: (p: Project) => void, snapshot?: boolean) => void;
  reload: () => Promise<void>;
  flush: () => Promise<void>;
  player: React.RefObject<PlayerHandle>;
  time: number;
  busy: boolean;
  openExport: () => void;
}

const TABS = [
  { id: "cuts", icon: "✂️", label: "کات" },
  { id: "subs", icon: "💬", label: "زیرنویس" },
  { id: "scene", icon: "🎬", label: "صحنه" },
  { id: "ai", icon: "✨", label: "هوش مصنوعی" },
  { id: "reels", icon: "📱", label: "ریلز" },
];

export default function Editor() {
  const { projectId, go, onJobDone, toast } = useApp();
  const [p, setP] = useState<Project | null>(null);
  const [tab, setTab] = useState(localStorage.getItem("vidyar.tab") || "cuts");
  const [sheet, setSheet] = useState<"" | "export" | "project">("");
  const [time, setTime] = useState(0);
  const player = useRef<PlayerHandle>(null);
  const dirty = useRef<Project | null>(null);
  const timer = useRef<number | null>(null);
  const running = useProjectJobs(projectId);
  const busy = running.length > 0;

  const flush = useCallback(async () => {
    if (timer.current) window.clearTimeout(timer.current);
    timer.current = null;
    const d = dirty.current;
    dirty.current = null;
    if (d) await saveProject(d).catch((e) => toast(e.message, "err"));
  }, [toast]);

  const reload = useCallback(async () => {
    if (!projectId) return;
    await flush();
    setP(await loadProject(projectId));
  }, [projectId, flush]);

  useEffect(() => {
    if (!projectId) return;
    setP(null);
    loadProject(projectId).then(setP).catch(() => go("home", null));
  }, [projectId]);
  useEffect(() => onJobDone((j) => { if (j.project_id === projectId) reload(); }), [projectId, reload, onJobDone]);
  useEffect(() => () => { flush(); }, [flush]);

  const update = useCallback((fn: (p: Project) => void, snapshot = false) => {
    setP((prev) => {
      if (!prev) return prev;
      const next: Project = structuredClone(prev);
      fn(next);
      dirty.current = next;
      if (timer.current) window.clearTimeout(timer.current);
      timer.current = window.setTimeout(() => {
        const d = dirty.current;
        dirty.current = null;
        if (d) saveProject(d, snapshot).catch((e) => toast(e.message, "err"));
      }, 700);
      return next;
    });
  }, [toast]);

  if (!projectId) return <div className="page"><Empty title={t("پروژه‌ای باز نیست")} /></div>;
  if (!p) return <div className="page"><span className="spin big" /></div>;

  const stats = p.cuts.stats;
  const props: TabProps = { p, update, reload, flush, player, time, busy, openExport: () => setSheet("export") };
  const pick = (id: string) => { setTab(id); localStorage.setItem("vidyar.tab", id); };
  return (
    <div className="editor">
      <div className="ed-left">
        <div className="ed-head">
          <input className="title-input" value={p.name} onChange={(e) => update((q) => { q.name = e.target.value; })} />
          {stats && (
            <span className="muted small nowrap">
              {fmtTime(stats.original)} → <b>{fmtTime(stats.final)}</b> ({t("{n}٪ کوتاه‌تر", { n: num(Math.round((1 - stats.final / stats.original) * 100)) })})
            </span>
          )}
          <div className="grow" />
          <Btn className="small" kind="ghost" title={t("فایل‌ها، صدا و نسخه‌های قبلی")} onClick={() => setSheet("project")}>⋯ {t("پروژه")}</Btn>
          <Btn className="small" busy={busy} disabled={!p.cuts.done} onClick={async () => { await flush(); post(`/projects/${p.id}/render`, { preview: true }).catch((e) => toast(e.message, "err")); }}>⚡ {t("پیش‌نمایش")}</Btn>
          <Btn kind="primary" disabled={!p.cuts.done} onClick={() => setSheet("export")}>🎬 {t("خروجی نهایی")}</Btn>
        </div>
        <Player ref={player} p={p} onTime={setTime} />
        <Timeline p={p} time={time} onSeek={(s) => player.current?.seek(s)} update={update} />
        {busy && (
          <div className="ed-busy">
            {running.map((j) => (
              <div key={j.id}><b>{j.title}</b><Progress value={j.progress} label={j.message} /></div>
            ))}
          </div>
        )}
      </div>
      <div className="ed-right">
        <div className="tabs">
          {TABS.map((x) => (
            <button key={x.id} className={`tab ${tab === x.id ? "active" : ""}`} onClick={() => pick(x.id)}>
              <span className="tab-i">{x.icon}</span>{t(x.label)}
            </button>
          ))}
        </div>
        <div className={`tab-body ${busy ? "locked" : ""}`}>
          {tab === "cuts" && <CutsTab {...props} />}
          {tab === "subs" && <SubtitlesTab {...props} />}
          {tab === "scene" && <SceneTab {...props} />}
          {tab === "ai" && <AiTab {...props} />}
          {tab === "reels" && <ReelsTab {...props} />}
        </div>
      </div>
      {sheet === "export" && <ExportSheet {...props} onClose={() => setSheet("")} />}
      {sheet === "project" && <ProjectSheet {...props} onClose={() => setSheet("")} />}
    </div>
  );
}
