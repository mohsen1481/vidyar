import { useEffect, useState } from "react";
import { get, post } from "../../api";
import { fmtTime, num, t } from "../../i18n";
import { useApp } from "../../store";
import { Btn, Card, Field } from "../../ui";
import type { TabProps } from "../Editor";

const ROLE: Record<string, string> = { screen: "ضبط صفحه", face: "تصویر گوینده", main: "ویدیوی اصلی", extra: "اضافه" };

export default function SourcesTab({ p, reload, busy, flush }: TabProps) {
  const { toast } = useApp();
  const [hist, setHist] = useState<any[]>([]);
  useEffect(() => { get(`/projects/${p.id}/history`).then(setHist); }, [p.id, p.updated]);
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
    toast(t("منبع صدا تغییر کرد. برای دقت کامل، «کات دوباره» را بزنید."), "info");
  }

  return (
    <>
      <Card title={t("فایل‌های پروژه")} help={t("نقش هر فایل را مشخص کنید. صدای اصلی را از بهترین منبع انتخاب کنید؛ امتیاز کیفیت پس از سینک محاسبه می‌شود.")}>
        {p.sources.map((s) => {
          const q = p.audio_quality?.[s.id];
          return (
            <div key={s.id} className="src">
              <div className="src-h">
                <b>{s.name}</b>
                <small className="muted">{fmtTime(s.probe.duration)} · {s.probe.width}×{s.probe.height} · {num(Math.round(s.probe.fps || 0))}fps · {s.probe.vcodec}</small>
              </div>
              <div className="row gap wrap">
                {two ? (
                  <select value={s.role} onChange={(e) => setRole(s.id, e.target.value)} disabled={busy}>
                    {Object.entries(ROLE).map(([k, v]) => <option key={k} value={k}>{t(v)}</option>)}
                  </select>
                ) : <span className="tag">{t(ROLE[s.role] || s.role)}</span>}
                {s.probe.has_audio && (
                  <label className="chk">
                    <input type="radio" checked={p.audio_source === s.id} onChange={() => setAudio(s.id)} disabled={busy} /> {t("صدای اصلی")}
                  </label>
                )}
                {q && <span className="tag">{t("کیفیت صدا")}: {num(q.score)}/۱۰۰ · SNR {num(q.snr_db)}dB</span>}
                {s.proxy && <span className="tag">{t("پیش‌نمایش سبک ساخته شده")}</span>}
              </div>
            </div>
          );
        })}
        {two && (
          <div className="sync-box">
            {p.sync ? (
              <p>
                {t("اختلاف زمانی دو ویدیو")}: <b>{num(p.sync.offset.toFixed(3))} {t("ثانیه")}</b>
                {p.sync.drift ? ` · ${t("دریفت")}: ${num((p.sync.drift * 3600).toFixed(2))} ${t("ثانیه در ساعت")}` : ""}
                {!p.sync.reliable && <span className="warn"> — {t("اطمینان پایین؛ مطمئن شوید هر دو فایل صدای یک جلسه را دارند.")}</span>}
              </p>
            ) : <p className="muted">{t("هنوز سینک نشده است.")}</p>}
            <Btn className="small" busy={busy} onClick={async () => { await flush(); post(`/projects/${p.id}/sync`).catch((e) => toast(e.message, "err")); }}>↻ {t("سینک دوباره")}</Btn>
          </div>
        )}
      </Card>

      <Card title={t("نسخه‌های قبلی (بازگشت)")} help={t("بعد از هر مرحله مهم یک نسخه ذخیره می‌شود. اگر چیزی خراب شد، به نسخه قبلی برگردید.")}>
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
      </Card>
      <Card title={t("اطلاعات فنی")}>
        <Field label={t("موتور متن")}><span>{p.transcript?.engine || "—"} {p.transcript ? `· ${num(p.transcript.words.length)} ${t("کلمه")}` : ""}</span></Field>
      </Card>
    </>
  );
}
