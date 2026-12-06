import { useEffect, useState } from "react";
import { get, post } from "../../api";
import { fmtTime, num, t } from "../../i18n";
import { useApp } from "../../store";
import { Btn, More, Sheet } from "../../ui";
import type { TabProps } from "../Editor";

const ROLE: Record<string, string> = { screen: "ضبط صفحه", face: "تصویر گوینده", main: "ویدیوی اصلی", extra: "اضافه" };

/** Files, audio source, sync and history — kept out of the way in one small sheet. */
export default function ProjectSheet({ p, reload, busy, flush, onClose }: TabProps & { onClose: () => void }) {
  const { toast } = useApp();
  const [hist, setHist] = useState<any[]>([]);
  useEffect(() => { get(`/projects/${p.id}/history`).then(setHist); }, [p.id]);
  const two = p.sources.length > 1;

  async function setRole(id: string, role: string) {
    await flush();
    await post(`/projects/${p.id}/roles`, { sources: [{ id, role }] });
    reload();
  }
  async function setAudio(id: string) {
    await flush();
    await post(`/projects/${p.id}/roles`, { sources: [], audio_source: id, master: p.master });
    reload();
    toast(t("منبع صدا تغییر کرد. برای دقت کامل «کات دوباره» را بزنید."), "info");
  }

  return (
    <Sheet title={t("پروژه")} onClose={onClose}>
      <h4>{t("فایل‌ها و صدای اصلی")}</h4>
      {p.sources.map((s) => {
        const q = p.audio_quality?.[s.id];
        return (
          <div key={s.id} className="src">
            <div className="src-h">
              <b>{s.name}</b>
              <small className="muted">{fmtTime(s.probe.duration)} · <span dir="ltr">{s.probe.width}×{s.probe.height}</span></small>
            </div>
            <div className="row gap wrap">
              {two ? (
                <select className="w-auto" value={s.role} onChange={(e) => setRole(s.id, e.target.value)} disabled={busy}>
                  {Object.entries(ROLE).map(([k, v]) => <option key={k} value={k}>{t(v)}</option>)}
                </select>
              ) : <span className="tag">{t(ROLE[s.role] || s.role)}</span>}
              {s.probe.has_audio && (
                <label className="chk"><input type="radio" checked={p.audio_source === s.id} onChange={() => setAudio(s.id)} disabled={busy} /> {t("صدای اصلی")}</label>
              )}
              {q && <span className="tag">{t("کیفیت صدا")}: {num(q.score)}</span>}
            </div>
          </div>
        );
      })}
      {two && (
        <div className="sync-box">
          {p.sync ? <p className="small">{t("اختلاف زمانی دو فایل")}: <b>{num(p.sync.offset.toFixed(3))} {t("ثانیه")}</b>
            {p.sync.drift ? ` · ${t("دریفت")}: ${num((p.sync.drift * 3600).toFixed(2))} ${t("ثانیه در ساعت")}` : ""}
            {!p.sync.reliable && <span className="warn"> — {t("اطمینان پایین")}</span>}</p> : <p className="muted small">{t("هنوز سینک نشده است.")}</p>}
          {p.sync && (
            <p className="small muted">
              {p.sync.linear === false ? t("اختلاف در طول ویدیو ثابت نیست؛ سینک بخش‌به‌بخش اعمال شد ({n} نقطه)", { n: num((p.sync.vmap || []).length) }) : t("اختلاف در طول ویدیو یکنواخت است")}
              {p.sync.lipsync?.before?.ok && <> · {t("لب و صدا")}: {num(Math.round(Math.abs((p.sync.lipsync.after || p.sync.lipsync.before).lag) * 1000))}ms</>}
              {p.sync.lipsync?.fixed ? <> · {t("اصلاح شد")} {num(Math.round(p.sync.lipsync.fixed * 1000))}ms</> : null}
            </p>
          )}
          <div className="row gap">
            <Btn className="small" busy={busy} onClick={async () => { await flush(); post(`/projects/${p.id}/sync`).catch((e) => toast(e.message, "err")); }}>↻ {t("سینک دوباره")}</Btn>
            <Btn className="small" kind="ghost" busy={busy} onClick={async () => { await flush(); post(`/projects/${p.id}/lipsync`).catch((e) => toast(e.message, "err")); }}>👄 {t("بررسی لب و صدا")}</Btn>
          </div>
        </div>
      )}
      <More title={t("نسخه‌های قبلی (بازگشت)")}>
        {hist.length === 0 ? <p className="muted small">{t("نسخه‌ای ذخیره نشده است.")}</p> : (
          <div className="list">
            {hist.slice(0, 12).map((h) => (
              <div key={h.id} className="list-row">
                <span className="grow">{new Date(h.time * 1000).toLocaleString("fa-IR")}</span>
                <Btn className="small" kind="ghost" onClick={async () => { await post(`/projects/${p.id}/restore/${h.id}`); reload(); toast(t("بازگردانی شد"), "ok"); }}>{t("بازگردانی")}</Btn>
              </div>
            ))}
          </div>
        )}
      </More>
    </Sheet>
  );
}
