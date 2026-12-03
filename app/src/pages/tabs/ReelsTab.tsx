import { useEffect, useState } from "react";
import { get } from "../../api";
import { openPath, post, reveal } from "../../api";
import { fmtTime, num, t } from "../../i18n";
import { useApp } from "../../store";
import { Btn, Card, Field, More, Select, Toggle } from "../../ui";
import type { TabProps } from "../Editor";

export default function ReelsTab({ p, update, player, busy, flush }: TabProps) {
  const { toast } = useApp();
  const [aiOk, setAiOk] = useState(false);
  useEffect(() => { get("/ai/status").then((r) => setAiOk(!!r.ok)); }, []);
  const rs = p.reels.settings;
  const set = (k: string, v: any) => update((q) => { q.reels.settings[k] = v; });

  async function suggest() {
    await flush();
    post(`/projects/${p.id}/reels/suggest`, { count: rs.count || 3, use_ai: aiOk }).catch((e) => toast(e.message, "err"));
  }
  async function render(cid: string) {
    await flush();
    post(`/projects/${p.id}/reels/${cid}/render`).catch((e) => toast(e.message, "err"));
  }

  return (
    <>
      <Card title={t("تبدیل به ریلز / شورت (۹:۱۶)")} help={t("بهترین بخش‌های ویدیو که با هوک قوی شروع و با جمله کامل تمام می‌شوند پیدا می‌شوند. هر پیشنهاد را پیش‌نمایش کنید و بسازید. زیرنویس کلمه‌به‌کلمه داخل محدوده امن ریلز قرار می‌گیرد.")}>
        {!p.transcript && <p className="warn">{t("اول در تب «کات‌ها» ادیت خودکار را انجام دهید.")}</p>}
        <More title={t("تنظیمات")}>
        <div className="grid3">
          <Field label={t("تعداد پیشنهاد")}><input type="number" min={1} max={10} value={rs.count} onChange={(e) => set("count", +e.target.value)} /></Field>
          <Field label={t("حداکثر طول (ثانیه)")}><input type="number" min={15} max={180} value={rs.max_seconds} onChange={(e) => set("max_seconds", +e.target.value)} /></Field>
          <Field label={t("حداقل طول (ثانیه)")}><input type="number" min={5} max={120} value={rs.min_seconds} onChange={(e) => set("min_seconds", +e.target.value)} /></Field>
        </div>
        <Field label={t("چیدمان")}>
          <Select value={rs.layout} onChange={(v) => set("layout", v)} options={[
            { value: "split", label: t("دوبخشی: موضوع بالا، صفحه در قاب، گوینده پایین") },
            { value: "crop", label: t("برش ۹:۱۶ روی صورت گوینده") },
            { value: "blur", label: t("ویدیو وسط با پس‌زمینه محو") },
          ]} />
        </Field>
        <div className="grid2">
          <Field label={t("فونت زیرنویس")}>
            <Select value={`${rs.subtitle_font}|${rs.subtitle_weight || "Black"}`} onChange={(v) => { const [f, w] = v.split("|"); update((q) => { q.reels.settings.subtitle_font = f; q.reels.settings.subtitle_weight = w; }); }}
              options={[{ value: "Vazirmatn|Black", label: "Vazirmatn Black" }, { value: "Vazirmatn|ExtraBold", label: "Vazirmatn ExtraBold" }, { value: "Lalezar|Regular", label: "Lalezar" }]} />
          </Field>
          <Field label={t("اندازه زیرنویس")}><input type="number" value={rs.subtitle_size} onChange={(e) => set("subtitle_size", +e.target.value)} /></Field>
        </div>
        <Toggle value={rs.hook_first} onChange={(v) => set("hook_first", v)} label={t("جذاب‌ترین جمله اول نمایش داده شود (هوک)")} />
        </More>
        <p className="muted small">{aiOk ? t("بهترین بخش‌ها با هوش مصنوعیِ تنظیم‌شده انتخاب می‌شوند.") : t("هوش مصنوعی تنظیم نشده؛ انتخاب با روش ساده انجام می‌شود.")}</p>
        <div className="row end"><Btn kind="primary" busy={busy} disabled={!p.transcript} onClick={suggest}>✨ {t("پیدا کردن بهترین بخش‌ها")}</Btn></div>
      </Card>

      {p.reels.candidates.map((c, i) => (
        <Card key={c.id} className="reel-card" title={<>{num(i + 1)}. <input className="inline-input" value={c.title} onChange={(e) => update((q) => { q.reels.candidates[i].title = e.target.value; })} /></>}
          actions={<span className="score">★ {num(c.score)}</span>}>
          <p className="muted small">{fmtTime(c.duration)} · {c.reason}</p>
          <p className="reel-text" dir="auto">{c.text}</p>
          <div className="row gap wrap">
            <Btn className="small" onClick={() => player.current?.playRange(c.pieces[0].s, c.pieces[c.pieces.length - 1].e)}>▶ {t("پیش‌نمایش")}</Btn>
            <Btn className="small" kind="primary" busy={busy} onClick={() => render(c.id)}>🎬 {t("ساخت ریلز")}</Btn>
            {c.render && (
              <>
                <Btn className="small" onClick={() => openPath(c.render!.path)}>▶ {t("باز کردن")}</Btn>
                <Btn className="small" kind="ghost" onClick={() => reveal(c.render!.path)}>📁</Btn>
              </>
            )}
            <button className="x" onClick={() => update((q) => { q.reels.candidates.splice(i, 1); })}>✕</button>
          </div>
        </Card>
      ))}
    </>
  );
}
