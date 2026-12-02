import { useEffect, useState } from "react";
import { FILTERS, del, get, pickFiles, post } from "../api";
import { fmtTime, num, t } from "../i18n";
import { useApp } from "../store";
import { Btn, Card, Empty, Field, Toggle } from "../ui";
import type { Job } from "../types";

export default function Styles() {
  const { toast, ensureDeps, waitJob, onJobDone } = useApp();
  const [list, setList] = useState<any[]>([]);
  const [url, setUrl] = useState("");
  const [name, setName] = useState("");
  const [useAi, setUseAi] = useState(true);
  const [busy, setBusy] = useState(false);
  const load = () => get("/styles").then(setList);
  useEffect(() => { load(); return onJobDone((j) => j.kind === "style" && load()); }, []);

  async function analyze(source: string) {
    const isUrl = /^https?:\/\//.test(source);
    if (!(await ensureDeps(isUrl ? ["ffmpeg", "yt-dlp"] : ["ffmpeg"]))) return;
    setBusy(true);
    try {
      const j = await post<Job>("/styles/analyze", { source, name, use_ai: useAi });
      const r = await waitJob(j);
      if (r.status === "done") { toast(t("قالب سبک ساخته شد"), "ok"); setUrl(""); setName(""); }
    } catch (e: any) {
      toast(e.message, "err");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="page narrow">
      <h1>{t("سبک ادیت از ویدیوی نمونه")}</h1>
      <Card title={t("ویدیوی نمونه بدهید")} help={t("ویدیار ریتم کات‌ها، حرکت تصویر، وجود زیرنویس، موسیقی و رنگ‌ها را اندازه می‌گیرد و (با هوش مصنوعی) سبک را توصیف می‌کند. نتیجه یک قالب است که روی پروژه‌ها اعمال می‌شود. توجه: ریتم و ساختار تقلید می‌شود، نه کپی دقیق افکت‌ها.")}>
        <Field label={t("لینک یوتیوب، آپارات یا هر سایت دیگر")}>
          <input dir="ltr" value={url} onChange={(e) => setUrl(e.target.value)} placeholder="https://www.youtube.com/watch?v=…  /  https://www.aparat.com/v/…" />
        </Field>
        <Field label={t("نام قالب (اختیاری)")}><input value={name} onChange={(e) => setName(e.target.value)} /></Field>
        <Toggle value={useAi} onChange={setUseAi} label={t("تحلیل با هوش مصنوعی بینایی (دقیق‌تر)")} />
        <div className="row gap end">
          <Btn busy={busy} onClick={async () => { const f = await pickFiles(FILTERS.video, false); if (f[0]) analyze(f[0]); }}>📁 {t("انتخاب فایل از سیستم")}</Btn>
          <Btn kind="primary" busy={busy} disabled={!url} onClick={() => analyze(url)}>🔍 {t("تحلیل لینک")}</Btn>
        </div>
      </Card>

      {list.length === 0 ? <Empty icon="🎨" title={t("هنوز قالبی نساخته‌اید")} /> : list.map((s) => (
        <Card key={s.id} title={s.name} actions={<button className="x" onClick={async () => { await del(`/styles/${s.id}`); load(); }}>🗑</button>}>
          {s.description && <p>{s.description}</p>}
          <div className="metrics">
            <span>{t("طول")}: {fmtTime(s.metrics.duration)}</span>
            <span>{t("میانگین طول هر شات")}: {num(s.metrics.avg_shot_s)}s</span>
            <span>{t("کات در دقیقه")}: {num(s.metrics.cuts_per_min)}</span>
            <span>{t("ریتم")}: {t({ fast: "سریع", normal: "معمولی", calm: "آرام" }[s.params.pace as string] || s.params.pace)}</span>
            <span>{t("زیرنویس")}: {s.params.subtitles ? t("دارد") : t("ندارد")}</span>
            <span>{t("موسیقی")}: {s.params.music ? t("دارد") : t("ندارد")}</span>
            <span>{t("زوم در دقیقه")}: {num(s.params.zoom_per_min)}</span>
          </div>
          <div className="palette">{(s.metrics.palette || []).map((c: string) => <i key={c} style={{ background: c }} title={c} />)}</div>
          <p className="muted small">{t("برای استفاده: در ویرایشگر › ادیت هوشمند › قالب سبک ادیت")}</p>
        </Card>
      ))}
    </div>
  );
}
