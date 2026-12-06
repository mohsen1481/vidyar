import { useEffect, useState } from "react";
import { FILTERS, get, pickFiles, post } from "../../api";
import { fmtTime, num, t } from "../../i18n";
import { useApp } from "../../store";
import { Badge, Btn, Caps, Card, Field, More, Sheet } from "../../ui";
import AiSettings from "../../components/AiSettings";
import type { Job } from "../../types";
import type { TabProps } from "../Editor";

const LANGS = [["en", "انگلیسی"], ["fa", "فارسی"], ["ar", "عربی"], ["tr", "ترکی"], ["de", "آلمانی"], ["fr", "فرانسوی"], ["es", "اسپانیایی"], ["ru", "روسی"]];
const KIND: Record<string, string> = {
  loudness: "بلندی صدا", peak: "پیک صدا", music_loud: "موسیقی بلند", click: "تیک در کات", clipped_word: "کلمه بریده",
  repeat: "تکرار باقی‌مانده", missing_words: "کلمه گم‌شده", ai_cut_word: "کلمه بریده (AI)", ai_click: "تیک (AI)",
  ai_unnatural: "کات غیرطبیعی (AI)", ai_repeat: "تکرار (AI)", ai_visual: "تصویر (AI)", ai: "هوش مصنوعی", black: "فریم سیاه",
};

/** All AI features in one tab, using the AI configured once (status bar on top). */
export default function AiTab({ p, busy, flush, reload, openExport }: TabProps) {
  const { toast, waitJob, onJobDone, ensureDeps } = useApp();
  const [st, setSt] = useState<any>(null);
  const [setup, setSetup] = useState(false);
  const [notes, setNotes] = useState(p.notes || "");
  const d = p.director;
  const [glossary, setGlossary] = useState("");
  const [target, setTarget] = useState("en");
  const [url, setUrl] = useState("");
  const [styles, setStyles] = useState<any[]>([]);
  const loadSt = () => get("/ai/status").then(setSt);
  useEffect(() => { loadSt(); get("/styles").then(setStyles); return onJobDone((j) => j.kind === "style" && get("/styles").then(setStyles)); }, []);

  const ready = st?.ok;
  const run = async (path: string, body: any = {}) => {
    await flush();
    try {
      const j = await post<Job>(path, body);
      return await waitJob(j);
    } catch (e: any) {
      toast(e.message, "err");
      return null;
    }
  };
  const qc = p.qc;
  const lastRender = [...(p.renders || [])].reverse().find((r: any) => !r.preview);

  return (
    <>
      <div className={`ai-bar ${ready ? "ok" : ""}`}>
        {ready ? (<><Badge status="ok">{t("آماده")}</Badge><b>{st.name}</b><span className="muted small" dir="ltr">{st.model}</span><Caps caps={st.caps} /></>)
          : <span>{t("هوش مصنوعی هنوز تنظیم نشده؛ بخش‌هایی که به آن نیاز ندارند کار می‌کنند.")}</span>}
        <div className="grow" />
        <Btn className="small" kind={ready ? "ghost" : "primary"} onClick={() => setSetup(true)}>⚙ {t("تنظیم")}</Btn>
      </div>

      <Card className="hero" title={"🎬 " + t("کارگردان هوشمند (ادیت طبق سبک)")} help={t("هوش مصنوعی طبق «سبک تدوین» و توضیحات این ویدیو تصمیم می‌گیرد: اینترو (نمونه‌های جذاب از ادامه ویدیو یا موشن گرافیک)، بخش‌هایی که موشن گرافیک تمام‌صفحه می‌شوند، زوم‌های هدفمند، نکته‌های برجسته و شروع اوترو. همه در تب «صحنه» قابل تغییرند.")}>
        <textarea rows={3} dir="auto" value={notes} onChange={(e) => setNotes(e.target.value)} placeholder={t("توضیحات مخصوص این ویدیو؛ مثلاً از جمله «…» تا آخر خواندن، موشن گرافیک تمام‌صفحه؛ در اینترو مثال‌های … را نشان بده.")} />
        <div className="row end gap">
          {!ready && <span className="muted small grow">{t("بدون هوش مصنوعی، ادیت با قانون‌های ساده انجام می‌شود.")}</span>}
          <Btn kind="primary" busy={busy} disabled={!p.transcript} onClick={async () => {
            const r = await run(`/projects/${p.id}/director`, { notes, use_ai: true });
            if (r?.status === "done") toast(t("طرح ادیت اعمال شد"), "ok");
          }}>✨ {t("اجرا")}</Btn>
        </div>
        {d && (
          <div className="dir-sum">
            <span className="tag">{d.engine === "rules" ? t("بدون هوش مصنوعی") : d.engine.split(":").slice(1).join(" · ")}</span>
            <span>{t("موشن گرافیک")}: <b>{num(d.motion)}</b></span>
            <span>{t("زوم")}: <b>{num(d.zooms)}</b></span>
            <span>{t("نکته")}: <b>{num(d.keywords)}</b></span>
            <span>{t("نمونه در اینترو")}: <b>{num(d.clips)}</b></span>
            {d.anchors?.length > 0 && <span className="ok">✓ {t("{n} جمله از توضیحات شما پیدا شد", { n: num(d.anchors.length) })}</span>}
            {d.cost > 0 && <span className="muted">${d.cost}</span>}
            {d.report?.length > 0 && <span className="warn small">{d.report.join(" · ")}</span>}
          </div>
        )}
      </Card>

      <Card title={t("بازبینی و خروجی تمیز")} help={t("قبل از خروجی نهایی، چند دور: پیش‌نمایش سبک ساخته می‌شود، Whisper و هوش مصنوعی به همه کات‌ها گوش می‌دهند، جای زوم‌ها روی تصویر بررسی می‌شود و هماهنگی لب و صدا سنجیده می‌شود؛ هر مشکل واقعاً اصلاح و دوباره ساخته می‌شود تا تمیز شود.")}
        actions={<>
          <Btn className="small" kind="primary" busy={busy} disabled={!p.cuts.done} onClick={() => run(`/projects/${p.id}/finalize`, {})}>🎬 {t("بازبینی و خروجی")}</Btn>
          <Btn className="small" kind="ghost" busy={busy} disabled={!lastRender} onClick={() => run(`/projects/${p.id}/qc`, { use_ai: true })}>{t("فقط بررسی")}</Btn>
        </>}>
        {!lastRender && <p className="muted small">{t("بعد از ساخت خروجی نهایی، گزارش اینجا نمایش داده می‌شود.")} <a onClick={openExport}>{t("ساخت خروجی")}</a></p>}
        {qc && (
          <>
            <div className="qc-head">
              <span className={`qc-score ${qc.score >= 90 ? "ok" : qc.score >= 70 ? "slow" : "no"}`}>{num(qc.score)}</span>
              <div>
                <div>{t("بلندی")}: <b dir="ltr">{qc.loudness?.I ?? "—"} LUFS</b> · {t("پیک")}: <b dir="ltr">{qc.loudness?.TP ?? "—"} dB</b> · {t("کات‌ها")}: {num(qc.joins)}</div>
                <div className="muted small">{qc.ai?.length ? t("با هوش مصنوعی") + `: ${qc.ai.join("، ")}` : t("بدون هوش مصنوعی (Whisper + تحلیل سیگنال)")}
                  {qc.rounds ? ` · ${t("{n} مورد خودکار اصلاح شد", { n: num(qc.fixed?.length || 0) })}` : ""}</div>
              </div>
            </div>
            {qc.review?.length > 0 && (
              <div className="rounds">
                {qc.review.map((r: any) => (
                  <span key={r.round} className="tag">{t("دور {n}", { n: num(r.round) })}: {t("{a} مشکل، {b} اصلاح", { a: num(r.found + r.edges), b: num(r.fixed + r.edges) })}</span>
                ))}
                {qc.lipsync?.before?.ok && <span className="tag">{t("لب و صدا")}: {num(Math.round(Math.abs((qc.lipsync.after || qc.lipsync.before).lag) * 1000))}ms{qc.lipsync.fixed ? " ✓" : ""}</span>}
              </div>
            )}
            {qc.checklist && (
              <div className="checklist">
                {qc.checklist.map((c: any) => (
                  <div key={c.n} className={`ck ${c.status}`} title={c.note}>
                    <span>{c.status === "ok" ? "✓" : c.status === "na" ? "–" : "!"}</span>{t(c.label)}
                  </div>
                ))}
              </div>
            )}
            {qc.issues.length === 0 ? <p className="ok">✓ {t("مشکلی پیدا نشد.")}</p> : (
              <div className="list">
                {qc.issues.map((i: any) => (
                  <div key={i.id} className={`list-row qc-${i.severity}`}>
                    <span className="cut-time">{fmtTime(i.t)}</span>
                    <span className="tag">{t(KIND[i.kind] || i.kind)}</span>
                    <span className="grow wrap-text">{i.msg}</span>
                  </div>
                ))}
              </div>
            )}
            {qc.issues.length > 0 && <div className="row end"><Btn kind="primary" busy={busy} onClick={() => run(`/projects/${p.id}/qc/fix`)}>{t("بازبینی دوباره")}</Btn></div>}
          </>
        )}
      </Card>

      <Card title={t("زیرنویس با هوش مصنوعی")}>
        <Field label={t("واژه‌نامه (اسم‌ها و اصطلاحات درست، با ویرگول)")}><input value={glossary} onChange={(e) => setGlossary(e.target.value)} placeholder="ChatGPT, Midjourney" /></Field>
        <div className="row gap wrap">
          <Btn className="small" busy={busy} disabled={!ready || !p.subtitles.cues.length} onClick={() => run(`/projects/${p.id}/subtitles/correct`, { glossary })}>✍ {t("اصلاح غلط‌ها و نیم‌فاصله")}</Btn>
          <select className="w-auto" value={target} onChange={(e) => setTarget(e.target.value)}>{LANGS.map(([c, n]) => <option key={c} value={c}>{t(n)}</option>)}</select>
          <Btn className="small" busy={busy} disabled={!ready || !p.subtitles.cues.length} onClick={() => run(`/projects/${p.id}/subtitles/translate`, { target })}>🌐 {t("ترجمه")}</Btn>
        </div>
        {!p.subtitles.cues.length && <p className="muted small">{t("اول در تب «زیرنویس» زیرنویس بسازید.")}</p>}
      </Card>

      <More title={t("بیشتر: خواندن از روی متن، سبک ویدیوی نمونه، فصل‌های یوتیوب")}>
        <Card title={t("گوینده هنگام خواندن از روی متن")} help={t("هوش مصنوعی صفحه‌هایی را که از رویشان می‌خوانید (مثل ChatGPT) پیدا می‌کند و در آن لحظه‌ها گوینده را تمام‌صفحه نشان می‌دهد.")}>
          <Btn className="small" busy={busy} disabled={!ready || !st?.caps?.vision} onClick={() => run(`/projects/${p.id}/script-detect`, { use_ai: true })}>🤖 {t("تشخیص خودکار")}</Btn>
          {ready && !st?.caps?.vision && <span className="muted small"> {t("مدل فعلی تصویر را نمی‌فهمد.")}</span>}
        </Card>
        <Card title={t("سبک ادیت از ویدیوی نمونه")} help={t("ریتم کات، زوم، زیرنویس و موسیقی یک ویدیوی یوتیوب/آپارات یا فایل تحلیل و به قالب تبدیل می‌شود.")}>
          <div className="row gap">
            <input dir="ltr" value={url} onChange={(e) => setUrl(e.target.value)} placeholder="https://youtube.com/…  |  https://aparat.com/…" />
            <Btn className="small" busy={busy} disabled={!url} onClick={async () => { if (await ensureDeps(["ffmpeg", "yt-dlp"])) { const r = await run("/styles/analyze", { source: url }); if (r?.status === "done") setUrl(""); } }}>{t("تحلیل")}</Btn>
            <Btn className="small" kind="ghost" onClick={async () => { const f = await pickFiles(FILTERS.video, false); if (f[0]) run("/styles/analyze", { source: f[0] }); }}>📁</Btn>
          </div>
          <div className="row gap wrap">
            {styles.map((s) => (
              <Btn key={s.id} className="small" kind={p.style_template?.id === s.id ? "primary" : undefined} title={s.description}
                onClick={async () => { await flush(); await post(`/projects/${p.id}/style/${s.id}/apply`); reload(); toast(t("قالب اعمال شد"), "ok"); }}>{s.name}</Btn>
            ))}
          </div>
        </Card>
        <Card title={t("فصل‌ها، عنوان و توضیحات یوتیوب")}>
          <Btn className="small" busy={busy} disabled={!p.transcript} onClick={() => run(`/projects/${p.id}/youtube`, { use_ai: !!ready })}>{t("ساخت")}</Btn>
          {p.youtube && (
            <div className="yt">
              <pre dir="auto" onClick={() => navigator.clipboard.writeText(p.youtube.chapters_text)}>{p.youtube.chapters_text}</pre>
              {p.youtube.titles?.map((x: string) => <div key={x} className="yt-line" onClick={() => navigator.clipboard.writeText(x)}>{x}</div>)}
              {p.youtube.description && <pre dir="auto">{p.youtube.description}</pre>}
            </div>
          )}
        </Card>
      </More>

      {setup && <Sheet title={t("تنظیم هوش مصنوعی")} wide onClose={() => { setSetup(false); loadSt(); }}><AiSettings /></Sheet>}
    </>
  );
}
