import { useEffect, useState } from "react";
import { FILTERS, get, onFileDrop, pickFiles, post } from "../api";
import { t } from "../i18n";
import { useApp } from "../store";
import { Btn, Card, Toggle } from "../ui";
import type { Project } from "../types";

const VIDEO_RX = /\.(mp4|mov|mkv|webm|avi|m4v|flv|ts|mts|m2ts|wmv|3gp|mpg|mpeg)$/i;
const AUDIO_RX = /\.(mp3|wav|m4a|aac|flac|ogg|opus)$/i;
const name0 = (p: string) => p.split(/[\\/]/).pop();

type Slot = "screen" | "face" | "mg" | "music";
const SLOTS: { k: Slot; label: string; hint: string; need?: boolean; audio?: boolean }[] = [
  { k: "screen", label: "اسکرین‌رکورد", hint: "صدای اصلی ویدیو از همین فایل است", need: true },
  { k: "face", label: "تصویر دوربین (صورت)", hint: "صدایش فقط برای سینک استفاده می‌شود", need: true },
  { k: "music", label: "موزیک پس‌زمینه", hint: "اختیاری؛ اگر نباشد موزیک کیت برند", audio: true },
  { k: "mg", label: "ویدیوی موشن‌گرافیک برای درج", hint: "اختیاری؛ تمام‌صفحه با صدای خودش پخش می‌شود" },
];

export default function NewProject() {
  const { go, toast, ensureDeps, ensureWhisper } = useApp();
  const [f, setF] = useState<Record<Slot, string>>({ screen: "", face: "", mg: "", music: "" });
  const [name, setName] = useState("");
  const [busy, setBusy] = useState(false);
  const [auto, setAuto] = useState(true);
  const [notes, setNotes] = useState("");
  const [media, setMedia] = useState<{ path: string; note: string }[]>([]);
  const [styleRef, setStyleRef] = useState("");
  const [ai, setAi] = useState<any>(null);
  useEffect(() => { get("/ai/status").then(setAi).catch(() => {}); }, []);

  // dropped files fill the empty slots: videos -> screen, face, then the MG video; audio -> music
  function place(paths: string[]) {
    setF((cur) => {
      const n = { ...cur };
      const imgs = paths.filter((x) => /\.(png|jpe?g|webp|gif|bmp)$/i.test(x));
      if (imgs.length) setMedia((m) => [...m, ...imgs.filter((x) => !m.some((y) => y.path === x)).map((path) => ({ path, note: "" }))]);
      for (const p of paths) {
        if (AUDIO_RX.test(p)) { if (!n.music) n.music = p; continue; }
        if (!VIDEO_RX.test(p)) continue;
        const slot = (["screen", "face", "mg"] as Slot[]).find((k) => !n[k]);
        if (slot) n[slot] = p;
      }
      return n;
    });
  }
  useEffect(() => {
    let un: (() => void) | undefined;
    onFileDrop(place).then((u) => (un = u));
    return () => un?.();
  }, []);

  async function create() {
    if (!f.screen || !f.face || !(await ensureDeps(["ffmpeg"]))) return;
    setBusy(true);
    try {
      const assets = [f.music, f.mg].filter(Boolean);
      const p = await post<Project>("/projects", { name, files: [{ path: f.screen, role: "screen" }, { path: f.face, role: "face" }], assets, notes, recipe: "mohtips", media, style_ref: styleRef.trim() });
      if (auto && (await ensureWhisper()) !== "cancel") {
        await post(`/projects/${p.id}/mt/step/sync`, {});
        await post(`/projects/${p.id}/mt/step/cut`, {});
      }
      go("editor", p.id);
    } catch (e: any) {
      toast(e.message, "err");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="page narrow">
      <h1>{t("پروژه جدید")}</h1>
      <Card>
        <div className="drop" onClick={async () => place(await pickFiles(FILTERS.media, true))}>
          <div className="drop-i">⬇</div>
          <b>{t("فایل‌ها را اینجا بکشید یا کلیک کنید")}</b>
          <small className="muted">{t("اسکرین‌رکورد + فایل دوربین (و اگر دارید: موزیک و ویدیوی موشن‌گرافیک)")}</small>
        </div>
        {SLOTS.map((s) => (
          <div key={s.k} className="file-row">
            <span className="file-n">{s.audio ? "🎵" : "🎞"} <b>{t(s.label)}</b>{s.need && <span className="warn"> *</span>}</span>
            <span className="muted small grow" dir="ltr">{f[s.k] ? name0(f[s.k]) : t(s.hint)}</span>
            <Btn className="small" kind="ghost" onClick={async () => { const p = await pickFiles(s.audio ? FILTERS.audio : FILTERS.video, false); if (p[0]) setF({ ...f, [s.k]: p[0] }); }}>{t("انتخاب")}</Btn>
            {f[s.k] && <button className="x" onClick={() => setF({ ...f, [s.k]: "" })}>✕</button>}
          </div>
        ))}
        {f.screen && f.face && (
          <button className="btn small ghost" onClick={() => setF({ ...f, screen: f.face, face: f.screen })}>⇄ {t("جابه‌جا کردن اسکرین و دوربین")}</button>
        )}
        <div className="media-in">
          <div className="row">
            <b>{t("عکس‌ها و ویدیوهایی که باید روی تصویر نمایش داده شوند (اختیاری)")}</b>
            <div className="grow" />
            <Btn className="small" kind="ghost" onClick={async () => {
              const ps = await pickFiles([{ name: "Image/Video", extensions: [...FILTERS.image[0].extensions, ...FILTERS.video[0].extensions] }], true);
              setMedia((m) => [...m, ...ps.filter((x) => !m.some((y) => y.path === x)).map((path) => ({ path, note: "" }))]);
            }}>＋ {t("افزودن")}</Btn>
          </div>
          <small className="muted">{t("برای هر فایل بنویسید چه چیزی را نشان می‌دهد؛ هوش مصنوعی آن را همان لحظه‌ای که درباره‌اش صحبت می‌کنید روی ویدیو می‌گذارد.")}</small>
          {media.map((m, i) => (
            <div key={m.path} className="file-row">
              <span className="file-n">{/\.(png|jpe?g|webp|gif|bmp)$/i.test(m.path) ? "🖼" : "🎞"} {name0(m.path)}</span>
              <input dir="auto" className="grow" value={m.note} placeholder={t("مثلاً: نتیجه‌ی ساخت بازی ماشین‌سواری")} onChange={(e) => setMedia(media.map((x, j) => (j === i ? { ...x, note: e.target.value } : x)))} />
              <button className="x" onClick={() => setMedia(media.filter((_, j) => j !== i))}>✕</button>
            </div>
          ))}
        </div>
        <label className="field">
          <span className="field-l">{t("توضیحات مخصوص این ویدیو (اختیاری)")}</span>
          <textarea rows={3} dir="auto" value={notes} onChange={(e) => setNotes(e.target.value)}
            placeholder={t("مثلاً: موضوع Qwen4 است. اول ویدیو که درباره‌ی این هوش مصنوعی حرف می‌زنم، ویدیویی که دادم را نشان بده. یا: اول ویدیو با حرف‌هایم موشن‌گرافیک تمام‌صفحه بساز.")} />
        </label>
        <div className="row gap">
          <input dir="ltr" className="grow" value={styleRef} onChange={(e) => setStyleRef(e.target.value)} placeholder={t("ویدیو یا لینک نمونه‌ی سبک موشن‌گرافیک (اختیاری)")} />
          <Btn className="small" kind="ghost" onClick={async () => { const f = await pickFiles(FILTERS.video, false); if (f[0]) setStyleRef(f[0]); }}>{t("فایل")}</Btn>
        </div>
        <input value={name} onChange={(e) => setName(e.target.value)} placeholder={t("نام پروژه (اختیاری)")} />
        <p className="muted small">
          {ai?.ok ? <>{t("هوش مصنوعی")}: <b>{ai.name}</b>{ai.caps?.audio ? "" : <span className="warn"> — {t("برای «کات حرفه‌ای» مدلی لازم است که صدا بشنود (مثل Gemini)")}</span>}</>
            : <span className="warn">{t("هوش مصنوعی وصل نیست؛ مراحل با روش‌های خودکار محلی انجام می‌شوند")}</span>}
        </p>
        <Toggle value={auto} onChange={setAuto} label={t("بعد از ساخت، سینک و کات خودکار شروع شود")} />
        <div className="row end gap">
          <Btn kind="ghost" onClick={() => go("home")}>{t("انصراف")}</Btn>
          <Btn kind="primary" busy={busy} disabled={!f.screen || !f.face} onClick={create}>{t("ساخت پروژه")}</Btn>
        </div>
      </Card>
    </div>
  );
}
