import { useEffect, useState } from "react";
import { FILTERS, get, onFileDrop, pickFiles, post } from "../api";
import { t } from "../i18n";
import { useApp } from "../store";
import { Btn, Card, More, Toggle } from "../ui";
import type { Job, Project } from "../types";

const VIDEO_RX = /\.(mp4|mov|mkv|webm|avi|m4v|flv|ts|mts|m2ts|wmv|3gp|mpg|mpeg)$/i;
const name0 = (p: string) => p.split(/[\\/]/).pop();

export default function NewProject() {
  const { go, toast, ensureDeps, ensureWhisper } = useApp();
  const [files, setFiles] = useState<{ path: string; role: string }[]>([]);
  const [assets, setAssets] = useState<string[]>([]);
  const [name, setName] = useState("");
  const [busy, setBusy] = useState(false);
  const [opts, setOpts] = useState({ auto: true, subtitles: false, script_detect: true, render: false });
  const [notes, setNotes] = useState("");
  const [recipes, setRecipes] = useState<any[]>([]);
  const [recipe, setRecipe] = useState("mohtips");
  const [ai, setAi] = useState<any>(null);
  useEffect(() => { get("/recipes").then(setRecipes); get("/ai/status").then(setAi); }, []);

  useEffect(() => {
    let un: (() => void) | undefined;
    onFileDrop((paths) => {
      const vids = paths.filter((p) => VIDEO_RX.test(p));
      const rest = paths.filter((p) => !VIDEO_RX.test(p));
      if (vids.length) setFiles((f) => [...f, ...vids.map((path) => ({ path, role: "" }))].slice(0, 3));
      if (rest.length) setAssets((a) => [...a, ...rest]);
    }).then((u) => (un = u));
    return () => un?.();
  }, []);

  async function create() {
    if (!files.length || !(await ensureDeps(["ffmpeg"]))) return;
    setBusy(true);
    try {
      const p = await post<Project>("/projects", { name, files, assets, notes, recipe });
      if (opts.auto && (await ensureWhisper()) !== "cancel") {
        await post<Job>(`/projects/${p.id}/auto`, { ...opts, director: true, notes, script_detect: opts.script_detect && files.length > 1 });
      }
      go("editor", p.id);
    } catch (e: any) {
      toast(e.message, "err");
    } finally {
      setBusy(false);
    }
  }
  const two = files.length > 1;

  return (
    <div className="page narrow">
      <h1>{t("پروژه جدید")}</h1>
      <Card>
        <div className="drop" onClick={async () => { const ps = await pickFiles(FILTERS.video, true); setFiles((f) => [...f, ...ps.map((path) => ({ path, role: "" }))].slice(0, 3)); }}>
          <div className="drop-i">⬇</div>
          <b>{t("ویدیو را اینجا بکشید یا کلیک کنید")}</b>
          <small className="muted">{t("یک ویدیو، یا دو ویدیو: ضبط صفحه + تصویر گوینده (صدایشان خودکار سینک می‌شود)")}</small>
        </div>
        {files.map((f, i) => (
          <div key={f.path + i} className="file-row">
            <span className="file-n">🎞 {name0(f.path)}</span>
            {two && (
              <select value={f.role} onChange={(e) => setFiles(files.map((x, j) => (j === i ? { ...x, role: e.target.value } : x)))}>
                <option value="">{t("تشخیص خودکار")}</option>
                <option value="screen">{t("ضبط صفحه")}</option>
                <option value="face">{t("تصویر گوینده")}</option>
              </select>
            )}
            <button className="x" onClick={() => setFiles(files.filter((_, j) => j !== i))}>✕</button>
          </div>
        ))}
        <label className="field">
          <span className="field-l">{t("توضیحات مخصوص این ویدیو (اختیاری)")}</span>
          <textarea rows={3} dir="auto" value={notes} onChange={(e) => setNotes(e.target.value)} placeholder={t("مثلاً: از جمله «از نظر فنی، یکی از مهم‌ترین تغییرات Qwen4 …» تا آخر بخشی که از روی متن می‌خوانم، موشن گرافیک تمام‌صفحه بساز. در اینترو، مثال‌های ساخت بازی و سیاه‌چاله را که بعداً نشان می‌دهم بیاور.")} />
        </label>
        <p className="muted small">
          {t("ادیت طبق سبک")} <b>{recipes.find((r) => r.id === recipe)?.name || "mohtips"}</b>
          {" · "}{ai?.ok ? <>{t("هوش مصنوعی")}: <b>{ai.name}</b></> : <span className="warn">{t("هوش مصنوعی وصل نیست؛ ادیت ساده‌تر و بدون موشن گرافیک هوشمند انجام می‌شود")}</span>}
        </p>
        <More title={t("گزینه‌ها: نام، سبک، فایل‌های کمکی، کارهای خودکار")}>
          {recipes.length > 1 && (
            <select value={recipe} onChange={(e) => setRecipe(e.target.value)}>{recipes.map((r) => <option key={r.id} value={r.id}>{r.name}</option>)}</select>
          )}
          <input value={name} onChange={(e) => setName(e.target.value)} placeholder={t("نام پروژه (اختیاری)")} />
          <div className="row gap wrap" style={{ marginTop: 8 }}>
            {assets.map((a, i) => <span key={a + i} className="chip">{name0(a)} <button onClick={() => setAssets(assets.filter((_, j) => j !== i))}>✕</button></span>)}
            <Btn className="small" kind="ghost" onClick={async () => setAssets([...assets, ...(await pickFiles(FILTERS.media, true))])}>＋ {t("عکس، ویدیو یا موزیک کمکی")}</Btn>
          </div>
          <Toggle value={opts.auto} onChange={(v) => setOpts({ ...opts, auto: v })} label={t("بلافاصله ادیت خودکار شود")} />
          {opts.auto && (
            <div className="indent">
              <Toggle value={opts.subtitles} onChange={(v) => setOpts({ ...opts, subtitles: v })} label={t("زیرنویس")} />
              {two && <Toggle value={opts.script_detect} onChange={(v) => setOpts({ ...opts, script_detect: v })} label={t("گوینده تمام‌صفحه هنگام خواندن از روی متن")} />}
              <Toggle value={opts.render} onChange={(v) => setOpts({ ...opts, render: v })} label={t("در پایان خروجی بساز و کیفیت را بررسی کن")} />
            </div>
          )}
        </More>
        <div className="row end gap">
          <Btn kind="ghost" onClick={() => go("home")}>{t("انصراف")}</Btn>
          <Btn kind="primary" busy={busy} disabled={!files.length} onClick={create}>{opts.auto ? "✨ " + t("شروع ادیت خودکار") : t("ساخت پروژه")}</Btn>
        </div>
      </Card>
    </div>
  );
}
