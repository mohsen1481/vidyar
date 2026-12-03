import { memo, useMemo } from "react";
import { post, reveal } from "../../api";
import { useActiveIndex } from "../../hooks";
import { fmtTime, num, t } from "../../i18n";
import { useApp } from "../../store";
import { Btn, Card, Field, More, Segmented, Select, Toggle } from "../../ui";
import type { Cue, Project } from "../../types";
import type { TabProps } from "../Editor";

const FONTS = [
  { value: "Vazirmatn|Black", label: "Vazirmatn Black" }, { value: "Vazirmatn|ExtraBold", label: "Vazirmatn ExtraBold" },
  { value: "Vazirmatn|Bold", label: "Vazirmatn Bold" }, { value: "Vazirmatn|Medium", label: "Vazirmatn Medium" },
  { value: "Lalezar|Regular", label: "Lalezar" },
];

export default function SubtitlesTab({ p, update, player, time, busy, flush }: TabProps) {
  const { ensureWhisper, toast } = useApp();
  const sub = p.subtitles;
  const st = sub.style || {};
  const cueRef = useActiveIndex(sub.cues, time);
  const seekCue = useMemo(() => (x: number) => player.current?.seek(x), [player]);
  const setSt = (patch: any) => update((q) => { q.subtitles.style = { ...q.subtitles.style, ...patch }; });

  async function generate() {
    if (!p.transcript && (await ensureWhisper()) === "cancel") return;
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

  if (!sub.cues.length) {
    return (
      <Card title={t("زیرنویس")} help={t("زیرنویس از متن ویدیو ساخته می‌شود و با کات‌ها هماهنگ می‌ماند. فارسی با Pillow و Raqm درست نوشته می‌شود (اتصال حروف و راست‌به‌چپ، کنار کلمات انگلیسی و عدد).")}>
        <p className="muted">{t("هنوز زیرنویسی ساخته نشده است.")}</p>
        <div className="row end"><Btn kind="primary" busy={busy} onClick={generate}>💬 {t("ساخت زیرنویس")}</Btn></div>
      </Card>
    );
  }

  return (
    <>
      <Card title={t("زیرنویس")} actions={<Toggle value={sub.enabled} onChange={(v) => update((q) => { q.subtitles.enabled = v; })} label={t("روی ویدیو")} />}>
        <div className="grid2">
          <Field label={t("فونت")}>
            <Select value={`${st.font}|${st.weight || "Black"}`} onChange={(v) => { const [f, w] = v.split("|"); setSt({ font: f, weight: w }); }} options={FONTS} />
          </Field>
          <Field label={t("اندازه")}><input type="range" min={30} max={110} value={st.size} onChange={(e) => setSt({ size: +e.target.value })} /></Field>
        </div>
        <Field label={t("جایگاه")}>
          <Segmented value={st.position || "bottom"} onChange={(v) => setSt({ position: v })} options={[{ value: "bottom", label: t("پایین") }, { value: "middle", label: t("وسط") }, { value: "top", label: t("بالا") }]} />
        </Field>
        <Toggle value={st.karaoke} onChange={(v) => setSt({ karaoke: v })} label={t("کلمه‌به‌کلمه (کلمه در حال گفتن رنگی شود)")} />
        <More title={t("رنگ‌ها و جزئیات")}>
          <div className="grid3">
            <Field label={t("رنگ متن")}><input type="color" value={st.color} onChange={(e) => setSt({ color: e.target.value })} /></Field>
            <Field label={t("رنگ کلمه فعال")}><input type="color" value={st.highlight} onChange={(e) => setSt({ highlight: e.target.value })} /></Field>
            <Field label={t("رنگ دور حروف")}><input type="color" value={st.outline_color} onChange={(e) => setSt({ outline_color: e.target.value })} /></Field>
            <Field label={t("ضخامت دور حروف")}><input type="number" min={0} max={10} value={st.outline} onChange={(e) => setSt({ outline: +e.target.value })} /></Field>
            <Field label={t("تعداد خط")}><input type="number" min={1} max={3} value={st.max_lines} onChange={(e) => setSt({ max_lines: +e.target.value })} /></Field>
            <Field label={t("فاصله از لبه")}><input type="number" min={0} max={400} value={st.margin_v} onChange={(e) => setSt({ margin_v: +e.target.value })} /></Field>
          </div>
          <Toggle value={!!st.shadow} onChange={(v) => setSt({ shadow: v ? 1 : 0 })} label={t("سایه")} />
          <Toggle value={st.box} onChange={(v) => setSt({ box: v })} label={t("کادر پشت زیرنویس")} />
          <Toggle value={sub.burn} onChange={(v) => update((q) => { q.subtitles.burn = v; })} label={t("روی تصویر چسبانده شود (اگر خاموش، فقط فایل SRT)")} />
          {Object.keys(sub.translations || {}).length > 0 && (
            <Field label={t("زبان زیرنویس روی ویدیو")}>
              <select value={sub.burn_language || sub.language} onChange={(e) => update((q) => { q.subtitles.burn_language = e.target.value; })}>
                <option value={sub.language}>{sub.language}</option>
                {Object.keys(sub.translations).map((l) => <option key={l} value={l}>{l}</option>)}
              </select>
            </Field>
          )}
        </More>
      </Card>

      <Card title={t("ویرایش متن زیرنویس")} help={t("هر خط را مستقیم ویرایش کنید. اصلاح خودکار و ترجمه در تب «هوش مصنوعی» است.")}
        actions={<div className="row gap"><Btn className="small" kind="ghost" onClick={() => exportFile("srt")}>SRT</Btn><Btn className="small" kind="ghost" onClick={() => exportFile("vtt")}>VTT</Btn><Btn className="small" kind="ghost" busy={busy} onClick={generate} title={t("ساخت دوباره")}>↻</Btn></div>}>
        <div ref={cueRef} className="cue-list">
          <CueList cues={sub.cues} update={update} seek={seekCue} />
        </div>
        <p className="muted small">{t("{n} خط", { n: num(sub.cues.length) })}{Object.keys(sub.translations || {}).map((l) => (
          <a key={l} className="small" onClick={() => exportFile("srt", l)}> · SRT ({l})</a>))}</p>
      </Card>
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
