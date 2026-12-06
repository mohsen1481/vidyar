import { openPath, pickFolder, post, reveal } from "../../api";
import { fmtTime, num, t } from "../../i18n";
import { useApp } from "../../store";
import { Btn, Field, More, Segmented, Sheet, Toggle } from "../../ui";
import type { TabProps } from "../Editor";

export default function ExportSheet({ p, update, busy, flush, onClose }: TabProps & { onClose: () => void }) {
  const { toast, settings, setSettings } = useApp();
  const ex = p.export;
  const set = (k: string, v: any) => update((q) => { q.export[k] = v; });
  const qc = settings.qc;

  async function start() {
    await flush();
    try {
      if (qc.enabled) await post(`/projects/${p.id}/finalize`, {});
      else await post(`/projects/${p.id}/render`, { preview: false });
      toast(t("ساخت خروجی شروع شد؛ پیشرفت پایین صفحه نمایش داده می‌شود."), "info");
      onClose();
    } catch (e: any) {
      toast(e.message, "err");
    }
  }
  async function nle(fmt: string) {
    await flush();
    try {
      const r = await post(`/projects/${p.id}/export-nle`, { fmt });
      reveal(r.path);
    } catch (e: any) {
      toast(e.message, "err");
    }
  }
  const renders = [...(p.renders || [])].filter((r: any) => !r.preview).reverse().slice(0, 4);

  return (
    <Sheet title={t("خروجی نهایی")} onClose={onClose}>
      <Field label={t("کیفیت")}>
        <Segmented value={String(ex.resolution || 1080)} onChange={(v) => set("resolution", +v)} options={[
          { value: "720", label: "720p" }, { value: "1080", label: "1080p" }, { value: "1440", label: "2K" }, { value: "2160", label: "4K" },
        ]} />
      </Field>
      <Field label={t("پوشه خروجی")}>
        <div className="row gap">
          <input value={ex.output_dir || settings.export.output_dir || ""} placeholder={t("کنار فایل اصلی")} onChange={(e) => set("output_dir", e.target.value)} />
          <Btn className="small" onClick={async () => { const d = await pickFolder(); if (d) set("output_dir", d); }}>📁</Btn>
        </div>
      </Field>
      <Toggle value={qc.enabled} onChange={(v) => setSettings({ qc: { enabled: v } })} label={t("قبل از خروجی، بازبینی کامل (کات‌ها، زوم‌ها، لب و صدا) و اصلاح خودکار")} />
      {qc.enabled && <p className="muted small">{t("چند پیش‌نمایش سبک ساخته و بررسی می‌شود؛ خروجی کمی دیرتر آماده می‌شود ولی تمیز است.")}</p>}
      <p className="muted small">{t("صدا: حذف بم اضافه، حذف نویز، یکدست‌سازی، بلندی استاندارد یوتیوب (‎-14 LUFS) و جلوگیری از دیستورشن.")}</p>
      <div className="row end gap">
        <Btn kind="ghost" onClick={onClose}>{t("انصراف")}</Btn>
        <Btn kind="primary" busy={busy} onClick={start}>🎬 {t("ساخت خروجی")}</Btn>
      </div>

      {renders.length > 0 && (
        <>
          <h4>{t("خروجی‌های قبلی")}</h4>
          <div className="list">
            {renders.map((r: any) => (
              <div key={r.path + r.time} className="list-row">
                <span className="grow">{r.path.split(/[\\/]/).pop()}</span>
                <small className="muted nowrap">{fmtTime(r.duration)} · {num(r.height)}p</small>
                <Btn className="small" onClick={() => openPath(r.path)}>▶</Btn>
                <Btn className="small" kind="ghost" onClick={() => reveal(r.path)}>📁</Btn>
              </div>
            ))}
          </div>
          {p.qc && <p className="small">{t("آخرین بررسی کیفیت")}: <b>{num(p.qc.score)}/۱۰۰</b> — {t("جزئیات در تب «هوش مصنوعی»")}</p>}
        </>
      )}

      <More title={t("بیشتر: فریم‌ریت، انکودر، Premiere / DaVinci / Final Cut")}>
        <div className="grid2">
          <Field label={t("فریم‌ریت")}>
            <select value={String(ex.fps || 0)} onChange={(e) => set("fps", +e.target.value)}>
              {[["0", t("مثل فایل اصلی")], ["24", "24"], ["25", "25"], ["30", "30"], ["60", "60"]].map(([v, l]) => <option key={v} value={v}>{l}</option>)}
            </select>
          </Field>
          <Field label={t("انکودر")}>
            <select value={ex.encoder || "auto"} onChange={(e) => set("encoder", e.target.value)}>
              {[["auto", t("خودکار")], ["nvenc", "NVIDIA NVENC"], ["qsv", "Intel QSV"], ["amf", "AMD AMF"], ["videotoolbox", "Apple"], ["x264", "CPU (x264)"]].map(([v, l]) => <option key={v} value={v}>{l}</option>)}
            </select>
          </Field>
        </div>
        <p className="muted small">{t("تایم‌لاین کات‌شده را در برنامه تدوین خودتان باز کنید:")}</p>
        <div className="row gap wrap">
          <Btn className="small" onClick={() => nle("xml")}>Premiere / DaVinci (XML)</Btn>
          <Btn className="small" onClick={() => nle("fcpxml")}>Final Cut</Btn>
          <Btn className="small" kind="ghost" onClick={() => nle("edl")}>EDL</Btn>
        </div>
      </More>
    </Sheet>
  );
}
