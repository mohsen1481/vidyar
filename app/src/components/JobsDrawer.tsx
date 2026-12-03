import { openPath, post, reveal } from "../api";
import { t } from "../i18n";
import { useApp } from "../store";
import { Btn, Progress, Sheet } from "../ui";

const STATUS: Record<string, string> = { queued: "در صف", running: "در حال انجام", done: "تمام شد", error: "خطا", cancelled: "لغو شد" };

/** Background work (render, transcription, downloads…) — opened from the small indicator, not a separate page. */
export default function JobsDrawer({ onClose }: { onClose: () => void }) {
  const { jobs, go } = useApp();
  const list = Object.values(jobs).sort((a, b) => b.created - a.created).slice(0, 30);
  return (
    <Sheet title={t("کارهای در حال انجام")} onClose={onClose}>
      <p className="muted small">{t("کارهای سنگین یکی‌یکی در پس‌زمینه انجام می‌شوند؛ می‌توانید چند پروژه را پشت سر هم بسازید.")}</p>
      {list.length === 0 && <p className="muted">{t("کاری در جریان نیست.")}</p>}
      {list.map((j) => (
        <div key={j.id} className={`job-row ${j.status}`}>
          <div className="row between">
            <b>{j.title}</b>
            <span className={`badge ${j.status === "done" ? "ok" : j.status === "error" ? "no" : "slow"}`}>{t(STATUS[j.status])}</span>
          </div>
          {(j.status === "running" || j.status === "queued") && <Progress value={j.progress} label={j.message} />}
          {j.error && <p className="err small">{j.error}</p>}
          <div className="row gap">
            {(j.status === "running" || j.status === "queued") && <Btn className="small" kind="danger" onClick={() => post(`/jobs/${j.id}/cancel`)}>{t("لغو")}</Btn>}
            {j.result?.path && <Btn className="small" onClick={() => openPath(j.result.path)}>▶</Btn>}
            {j.result?.render?.path && <Btn className="small" onClick={() => openPath(j.result.render.path)}>▶</Btn>}
            {(j.result?.path || j.result?.render?.path) && <Btn className="small" kind="ghost" onClick={() => reveal(j.result.path || j.result.render.path)}>📁</Btn>}
            {j.project_id && <Btn className="small" kind="ghost" onClick={() => { go("editor", j.project_id); onClose(); }}>{t("پروژه")}</Btn>}
          </div>
        </div>
      ))}
    </Sheet>
  );
}
