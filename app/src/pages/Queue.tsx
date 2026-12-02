import { openPath, post, reveal } from "../api";
import { t } from "../i18n";
import { useApp } from "../store";
import { Btn, Card, Empty, Progress } from "../ui";

const STATUS: Record<string, string> = { queued: "در صف", running: "در حال انجام", done: "تمام شد", error: "خطا", cancelled: "لغو شد" };

export default function Queue() {
  const { jobs, go } = useApp();
  const list = Object.values(jobs).sort((a, b) => b.created - a.created);
  return (
    <div className="page narrow">
      <h1>{t("صف کارها")}</h1>
      <p className="muted">{t("کارهای سنگین (رندر، استخراج متن) یکی‌یکی در پس‌زمینه انجام می‌شوند تا سیستم کند نشود. می‌توانید چند پروژه را پشت سر هم در صف بگذارید.")}</p>
      {list.length === 0 && <Empty icon="📋" title={t("صف خالی است")} />}
      {list.map((j) => (
        <Card key={j.id} className={`job ${j.status}`}>
          <div className="row between">
            <b>{j.title}</b>
            <span className={`badge ${j.status === "done" ? "ok" : j.status === "error" ? "no" : "slow"}`}>{t(STATUS[j.status])}</span>
          </div>
          {(j.status === "running" || j.status === "queued") && <Progress value={j.progress} label={j.message} />}
          {j.error && <p className="err">{j.error}</p>}
          <div className="row gap">
            {(j.status === "running" || j.status === "queued") && <Btn className="small" kind="danger" onClick={() => post(`/jobs/${j.id}/cancel`)}>{t("لغو")}</Btn>}
            {j.result?.path && <Btn className="small" onClick={() => openPath(j.result.path)}>▶ {t("باز کردن")}</Btn>}
            {j.result?.path && <Btn className="small" kind="ghost" onClick={() => reveal(j.result.path)}>📁 {t("نمایش در پوشه")}</Btn>}
            {j.project_id && <Btn className="small" kind="ghost" onClick={() => go("editor", j.project_id)}>{t("رفتن به پروژه")}</Btn>}
          </div>
        </Card>
      ))}
    </div>
  );
}
