import { openPath, pickFolder, post, reveal } from "../../api";
import { fmtTime, t } from "../../i18n";
import { useApp } from "../../store";
import { Btn, Card, Field, Select, Toggle } from "../../ui";
import type { TabProps } from "../Editor";

export default function ExportTab({ p, update, busy, flush }: TabProps) {
  const { toast, settings, go } = useApp();
  const ex = p.export;
  const set = (k: string, v: any) => update((q) => { q.export[k] = v; });
  const brand = settings?.brand || {};

  async function render(preview: boolean) {
    await flush();
    post(`/projects/${p.id}/render`, { preview }).catch((e) => toast(e.message, "err"));
  }
  async function nle(fmt: string) {
    await flush();
    try {
      const r = await post(`/projects/${p.id}/export-nle`, { fmt });
      toast(t("فایل پروژه ذخیره شد"), "ok");
      reveal(r.path);
    } catch (e: any) {
      toast(e.message, "err");
    }
  }

  return (
    <>
      <Card title={t("خروجی ویدیو")} help={t("پیش‌نمایش سریع یک نسخه کم‌کیفیت می‌سازد تا قبل از خروجی نهایی نتیجه را ببینید. خروجی نهایی با کارت گرافیک (اگر باشد) سریع‌تر ساخته می‌شود.")}>
        <div className="grid3">
          <Field label={t("کیفیت")}>
            <Select value={String(ex.resolution)} onChange={(v) => set("resolution", +v)} options={[
              { value: "720", label: "720p" }, { value: "1080", label: "1080p" }, { value: "1440", label: "1440p (2K)" }, { value: "2160", label: "2160p (4K)" },
            ]} />
          </Field>
          <Field label={t("فریم‌ریت")}>
            <Select value={String(ex.fps || 0)} onChange={(v) => set("fps", +v)} options={[
              { value: "0", label: t("مثل فایل اصلی") }, { value: "24", label: "24" }, { value: "25", label: "25" }, { value: "30", label: "30" }, { value: "60", label: "60" },
            ]} />
          </Field>
          <Field label={t("انکودر")}>
            <Select value={ex.encoder} onChange={(v) => set("encoder", v)} options={[
              { value: "auto", label: t("خودکار (بهترین موجود)") }, { value: "nvenc", label: "NVIDIA NVENC" }, { value: "qsv", label: "Intel QuickSync" },
              { value: "amf", label: "AMD AMF" }, { value: "videotoolbox", label: "Apple VideoToolbox" }, { value: "x264", label: "CPU (x264)" },
            ]} />
          </Field>
        </div>
        <Field label={t("پوشه خروجی")}>
          <div className="row gap">
            <input value={ex.output_dir || ""} placeholder={t("کنار فایل اصلی")} onChange={(e) => set("output_dir", e.target.value)} />
            <Btn className="small" onClick={async () => { const d = await pickFolder(); if (d) set("output_dir", d); }}>📁</Btn>
          </div>
        </Field>
      </Card>

      <Card title={t("صدا")}>
        <Field label={t("حذف نویز")} help={t("«هوشمند» از DeepFilterNet استفاده می‌کند (اگر نصب باشد) و در غیر این صورت فیلتر FFmpeg.")}>
          <Select value={p.audio.denoise} onChange={(v) => update((q) => { q.audio.denoise = v; })} options={[
            { value: "auto", label: t("هوشمند (پیشنهادی)") }, { value: "ffmpeg", label: t("فیلتر ساده") }, { value: "deepfilter", label: "DeepFilterNet" }, { value: "off", label: t("خاموش") },
          ]} />
        </Field>
        <Toggle value={p.audio.loudnorm} onChange={(v) => update((q) => { q.audio.loudnorm = v; })} label={t("یکسان‌سازی بلندی صدا (استاندارد یوتیوب ‎-14 LUFS)")} />
      </Card>

      <Card title={t("برند")} help={t("اینترو، اوترو و لوگو را یک بار در «تنظیمات › کیت برند» تعریف کنید.")}>
        <Toggle value={p.brand.use_intro} onChange={(v) => update((q) => { q.brand.use_intro = v; })} label={`${t("اینترو")} ${brand.intro ? "" : "(" + t("تعریف نشده") + ")"}`} />
        <Toggle value={p.brand.use_outro} onChange={(v) => update((q) => { q.brand.use_outro = v; })} label={`${t("اوترو (لایک و سابسکرایب)")} ${brand.outro ? "" : "(" + t("تعریف نشده") + ")"}`} />
        <Toggle value={p.brand.watermark} onChange={(v) => update((q) => { q.brand.watermark = v; })} label={`${t("لوگو روی ویدیو")} ${brand.logo ? "" : "(" + t("تعریف نشده") + ")"}`} />
        {(!brand.intro || !brand.outro || !brand.logo) && <Btn kind="ghost" className="small" onClick={() => go("settings")}>{t("رفتن به کیت برند")}</Btn>}
      </Card>

      <Card title={t("ساخت خروجی")}>
        <div className="row gap wrap">
          <Btn busy={busy} onClick={() => render(true)}>⚡ {t("پیش‌نمایش سریع")}</Btn>
          <Btn kind="primary" busy={busy} onClick={() => render(false)}>🎬 {t("خروجی نهایی")}</Btn>
        </div>
        {p.renders?.length > 0 && (
          <div className="list">
            {[...p.renders].reverse().slice(0, 6).map((r: any) => (
              <div key={r.path + r.time} className="list-row">
                <span className="grow">{r.path.split(/[\\/]/).pop()}</span>
                <small className="muted">{fmtTime(r.duration)} · {r.width}×{r.height} · {r.encoder}</small>
                <Btn className="small" onClick={() => openPath(r.path)}>▶</Btn>
                <Btn className="small" kind="ghost" onClick={() => reveal(r.path)}>📁</Btn>
              </div>
            ))}
          </div>
        )}
      </Card>

      <Card title={t("ادامه در برنامه‌های دیگر")} help={t("تایم‌لاین کات‌شده را با فایل‌های اصلی باز کنید و دستی ادامه دهید. Premiere و DaVinci فایل XML را می‌خوانند؛ Final Cut فایل FCPXML را.")}>
        <div className="row gap wrap">
          <Btn onClick={() => nle("xml")}>Premiere / DaVinci (XML)</Btn>
          <Btn onClick={() => nle("fcpxml")}>Final Cut (FCPXML)</Btn>
          <Btn kind="ghost" onClick={() => nle("edl")}>EDL</Btn>
        </div>
      </Card>
    </>
  );
}
