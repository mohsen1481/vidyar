import { memo, useMemo, useState } from "react";
import { useActiveIndex } from "../../hooks";
import type { Cue, Project } from "../../types";
import { post, reveal } from "../../api";
import { fmtTime, num, t } from "../../i18n";
import { useApp } from "../../store";
import { Btn, Card, Field, Select, Toggle } from "../../ui";
import type { TabProps } from "../Editor";

const FONTS = ["Vazirmatn", "Lalezar", "Arial", "Tahoma", "Segoe UI"];
const LANGS = [
  ["en", "انگلیسی"], ["fa", "فارسی"], ["ar", "عربی"], ["tr", "ترکی"], ["de", "آلمانی"], ["fr", "فرانسوی"],
  ["es", "اسپانیایی"], ["ru", "روسی"], ["zh", "چینی"], ["hi", "هندی"], ["ur", "اردو"], ["ps", "پشتو"],
];

export default function SubtitlesTab({ p, update, player, time, busy, flush }: TabProps) {
  const { ensureWhisper, toast } = useApp();
  const [glossary, setGlossary] = useState("");
  const [target, setTarget] = useState("en");
  const sub = p.subtitles;
  const cueRef = useActiveIndex(sub.cues, time);
  const seekCue = useMemo(() => (x: number) => player.current?.seek(x), [player]);
  const st = sub.style || {};
  const setSt = (k: string, v: any) => update((q) => { q.subtitles.style = { ...q.subtitles.style, [k]: v }; });

  async function generate() {
    if (!p.transcript) {
      const w = await ensureWhisper();
      if (w === "cancel") return;
    }
    await flush();
    await post(`/projects/${p.id}/subtitles`, { style: st }).catch((e) => toast(e.message, "err"));
  }
  async function exportFile(fmt: string, lang?: string) {
    await flush();
    try {
      const r = await post(`/projects/${p.id}/subtitles/export`, { fmt, lang });
      toast(t("فایل ذخیره شد"), "ok");
      reveal(r.path);
    } catch (e: any) {
      toast(e.message, "err");
    }
  }

  return (
    <>
      <Card
        title={t("زیرنویس")}
        help={t("زیرنویس از روی متن استخراج‌شده ساخته می‌شود و با کات‌ها هماهنگ می‌ماند. فارسی، انگلیسی و زبان‌های دیگر پشتیبانی می‌شود. نوع موتور (لوکال یا API) را در تنظیمات انتخاب کنید.")}
        actions={<Btn kind="primary" busy={busy} onClick={generate}>{sub.cues.length ? "↻ " + t("ساخت دوباره") : "✨ " + t("ساخت زیرنویس")}</Btn>}
      >
        <Toggle value={sub.enabled} onChange={(v) => update((q) => { q.subtitles.enabled = v; })} label={t("زیرنویس فعال باشد")} />
        <Toggle value={sub.burn} onChange={(v) => update((q) => { q.subtitles.burn = v; })} label={t("روی ویدیو چسبانده شود (Burn-in)")} help={t("اگر خاموش باشد، فقط فایل جداگانه (SRT) برای آپلود در یوتیوب می‌سازید.")} />
        {Object.keys(sub.translations || {}).length > 0 && (
          <Field label={t("زبان زیرنویس روی ویدیو")}>
            <select value={sub.burn_language || sub.language} onChange={(e) => update((q) => { q.subtitles.burn_language = e.target.value; })}>
              <option value={sub.language}>{sub.language}</option>
              {Object.keys(sub.translations).map((l) => <option key={l} value={l}>{l}</option>)}
            </select>
          </Field>
        )}
      </Card>

      <Card title={t("ظاهر زیرنویس")}>
        <div className="grid3">
          <Field label={t("فونت")}>
            <Select value={st.font} onChange={(v) => setSt("font", v)} options={FONTS.map((f) => ({ value: f, label: f }))} />
          </Field>
          <Field label={t("اندازه")}>
            <input type="number" value={st.size} onChange={(e) => setSt("size", +e.target.value)} />
          </Field>
          <Field label={t("جایگاه")}>
            <Select value={st.position} onChange={(v) => setSt("position", v)} options={[{ value: "bottom", label: t("پایین") }, { value: "middle", label: t("وسط") }, { value: "top", label: t("بالا") }]} />
          </Field>
          <Field label={t("رنگ متن")}><input type="color" value={st.color} onChange={(e) => setSt("color", e.target.value)} /></Field>
          <Field label={t("رنگ کلمه فعال")}><input type="color" value={st.highlight} onChange={(e) => setSt("highlight", e.target.value)} /></Field>
          <Field label={t("رنگ حاشیه")}><input type="color" value={st.outline_color} onChange={(e) => setSt("outline_color", e.target.value)} /></Field>
          <Field label={t("ضخامت حاشیه")}><input type="number" min={0} max={10} value={st.outline} onChange={(e) => setSt("outline", +e.target.value)} /></Field>
          <Field label={t("حداکثر حروف در هر خط")}><input type="number" min={15} max={70} value={st.max_chars} onChange={(e) => setSt("max_chars", +e.target.value)} /></Field>
          <Field label={t("تعداد خط")}><input type="number" min={1} max={3} value={st.max_lines} onChange={(e) => setSt("max_lines", +e.target.value)} /></Field>
        </div>
        <Toggle value={st.karaoke} onChange={(v) => setSt("karaoke", v)} label={t("کلمه‌به‌کلمه (کلمه در حال گفتن رنگی می‌شود)")} />
        <Toggle value={st.box} onChange={(v) => setSt("box", v)} label={t("کادر پشت زیرنویس")} />
      </Card>

      {sub.cues.length > 0 && (
        <>
          <Card title={t("هوش مصنوعی")} help={t("اصلاح: غلط‌های تشخیص، نیم‌فاصله و علائم نگارشی درست می‌شود. ترجمه: یک نسخه زیرنویس به زبان دیگر ساخته می‌شود. از مدل انتخاب‌شده در تنظیمات (لوکال یا API) استفاده می‌شود.")}>
            <Field label={t("واژه‌نامه (اسم‌ها و اصطلاحات درست، با ویرگول)")}>
              <input value={glossary} onChange={(e) => setGlossary(e.target.value)} placeholder="ChatGPT, Midjourney, mohtips" />
            </Field>
            <div className="row gap wrap">
              <Btn busy={busy} onClick={async () => { await flush(); post(`/projects/${p.id}/subtitles/correct`, { glossary }).catch((e) => toast(e.message, "err")); }}>✍ {t("اصلاح متن زیرنویس")}</Btn>
              <select value={target} onChange={(e) => setTarget(e.target.value)}>
                {LANGS.map(([c, n]) => <option key={c} value={c}>{t(n)}</option>)}
              </select>
              <Btn busy={busy} onClick={async () => { await flush(); post(`/projects/${p.id}/subtitles/translate`, { target }).catch((e) => toast(e.message, "err")); }}>🌐 {t("ترجمه")}</Btn>
            </div>
          </Card>

          <Card title={t("فایل زیرنویس")}>
            <div className="row gap wrap">
              <Btn onClick={() => exportFile("srt")}>SRT</Btn>
              <Btn onClick={() => exportFile("vtt")}>VTT</Btn>
              <Btn onClick={() => exportFile("ass")}>ASS</Btn>
              {Object.keys(sub.translations || {}).map((l) => <Btn key={l} kind="ghost" onClick={() => exportFile("srt", l)}>SRT ({l})</Btn>)}
            </div>
          </Card>

          <Card title={t("ویرایش زیرنویس")} help={t("متن هر خط را مستقیم ویرایش کنید. روی زمان کلیک کنید تا ویدیو به آن نقطه برود.")}>
            <div ref={cueRef} className="cue-list">
              <CueList cues={sub.cues} update={update} seek={seekCue} />
            </div>
            <p className="muted small">{t("{n} خط زیرنویس", { n: num(sub.cues.length) })}</p>
          </Card>
        </>
      )}
    </>
  );
}

const CueList = memo(function CueList({ cues, update, seek }: { cues: Cue[]; update: (fn: (p: Project) => void) => void; seek: (t: number) => void }) {
  return (
    <>
      {cues.map((c, i) => (
        <div key={c.id} data-i={i} className="cue">
          <span className="cue-t" onClick={() => seek(c.s)}>{fmtTime(c.s, true)}</span>
          <input dir="auto" value={c.text} onChange={(e) => update((q) => { const x = q.subtitles.cues[i]; x.text = e.target.value; x.edited = true; })} />
          <button className="x" title={t("حذف خط")} onClick={() => update((q) => { q.subtitles.cues.splice(i, 1); })}>✕</button>
        </div>
      ))}
    </>
  );
});
