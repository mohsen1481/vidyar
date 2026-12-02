import { useEffect, useState } from "react";
import { FILTERS, onFileDrop, pickFiles, post } from "../api";
import { t } from "../i18n";
import { useApp } from "../store";
import { Btn, Card, Help, Toggle } from "../ui";
import type { Job, Project } from "../types";

const VIDEO_RX = /\.(mp4|mov|mkv|webm|avi|m4v|flv|ts|mts|m2ts|wmv|3gp|mpg|mpeg)$/i;

export default function NewProject() {
  const { go, toast, ensureDeps, ensureWhisper, settings } = useApp();
  const [files, setFiles] = useState<{ path: string; role: string }[]>([]);
  const [assets, setAssets] = useState<string[]>([]);
  const [name, setName] = useState("");
  const [busy, setBusy] = useState(false);
  const [auto, setAuto] = useState(true);
  const [opts, setOpts] = useState({ subtitles: false, auto_zoom: false, script_detect: false, script_ai: false });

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

  async function addVideos() {
    const ps = await pickFiles(FILTERS.video, true);
    setFiles((f) => [...f, ...ps.map((path) => ({ path, role: "" }))].slice(0, 3));
  }

  async function create() {
    if (!files.length) return;
    if (!(await ensureDeps(["ffmpeg"]))) return;
    setBusy(true);
    try {
      const p = await post<Project>("/projects", { name, files, assets });
      if (auto) {
        const w = await ensureWhisper();
        if (w === "cancel") {
          go("editor", p.id);
          return;
        }
        await post<Job>(`/projects/${p.id}/auto`, opts);
        toast(t("ادیت خودکار شروع شد. پیشرفت کار پایین صفحه نمایش داده می‌شود."), "info");
      }
      go("editor", p.id);
    } catch (e: any) {
      toast(e.message, "err");
    } finally {
      setBusy(false);
    }
  }

  const name0 = (p: string) => p.split(/[\\/]/).pop();
  const two = files.length > 1;

  return (
    <div className="page narrow">
      <h1>{t("پروژه جدید")}</h1>
      <Card title={t("۱. ویدیوها")} help={t("یک ویدیو (مثلاً ضبط صفحه یا ویدیوی دوربین) یا دو ویدیو بدهید: ضبط صفحه + تصویر گوینده. ویدیار صدای دو فایل را خودکار سینک می‌کند و صدای بهتر را انتخاب می‌کند.")}>
        <div className="drop" onClick={addVideos}>
          <div className="drop-i">⬇</div>
          <b>{t("ویدیو(ها) را اینجا بکشید یا کلیک کنید")}</b>
          <small className="muted">MP4, MOV, MKV, WEBM, AVI … — {t("از ۴۰ ثانیه تا چند ساعت")}</small>
        </div>
        {files.map((f, i) => (
          <div key={f.path + i} className="file-row">
            <span className="file-n">🎞 {name0(f.path)}</span>
            {two && (
              <select value={f.role} onChange={(e) => setFiles(files.map((x, j) => (j === i ? { ...x, role: e.target.value } : x)))}>
                <option value="">{t("تشخیص خودکار")}</option>
                <option value="screen">{t("ضبط صفحه")}</option>
                <option value="face">{t("تصویر گوینده (دوربین)")}</option>
              </select>
            )}
            <button className="x" onClick={() => setFiles(files.filter((_, j) => j !== i))}>✕</button>
          </div>
        ))}
      </Card>

      <Card title={t("۲. فایل‌های کمکی (اختیاری)")} help={t("عکس، ویدیوی کوتاه (B-roll)، لوگو یا موسیقی که ممکن است در ادیت استفاده شوند. ادیت هوشمند می‌تواند خودش آن‌ها را در جای مناسب بگذارد.")}>
        <div className="row gap wrap">
          {assets.map((a, i) => (
            <span key={a + i} className="chip">
              {name0(a)} <button onClick={() => setAssets(assets.filter((_, j) => j !== i))}>✕</button>
            </span>
          ))}
          <Btn kind="ghost" onClick={async () => setAssets([...assets, ...(await pickFiles(FILTERS.media, true))])}>＋ {t("افزودن فایل")}</Btn>
        </div>
      </Card>

      <Card title={t("۳. شروع")}>
        <label className="field">
          <span className="field-l">{t("نام پروژه (اختیاری)")}</span>
          <input value={name} onChange={(e) => setName(e.target.value)} placeholder={files[0] ? name0(files[0].path) : ""} />
        </label>
        <Toggle value={auto} onChange={setAuto} label={t("بلافاصله ادیت خودکار انجام شود")} help={t("سینک، استخراج متن، کات سکوت‌ها، تکرارها و کلمات اضافه. بعداً همه کات‌ها را می‌بینید و می‌توانید تغییر دهید.")} />
        {auto && (
          <div className="indent">
            <Toggle value={opts.subtitles} onChange={(v) => setOpts({ ...opts, subtitles: v })} label={t("زیرنویس هم ساخته شود")} />
            <Toggle value={opts.auto_zoom} onChange={(v) => setOpts({ ...opts, auto_zoom: v })} label={t("زوم خودکار روی بخش‌های فعال صفحه")} help={t("مثل Screen Studio: جایی که تایپ یا کلیک می‌کنید زوم می‌شود.")} />
            {two && (
              <Toggle value={opts.script_detect} onChange={(v) => setOpts({ ...opts, script_detect: v, script_ai: v })} label={t("تشخیص بخش‌هایی که از روی متن (مثلاً ChatGPT) می‌خوانم")} help={t("در این بخش‌ها به‌جای صفحه، تصویر گوینده تمام‌صفحه نمایش داده می‌شود. به یک مدل هوش مصنوعی بینایی (لوکال یا API) نیاز دارد.")} />
            )}
          </div>
        )}
        <div className="row end gap">
          <Btn kind="ghost" onClick={() => go("home")}>{t("انصراف")}</Btn>
          <Btn kind="primary" busy={busy} disabled={!files.length} onClick={create}>
            {auto ? t("ساخت و ادیت خودکار") : t("ساخت پروژه")}
          </Btn>
        </div>
        {settings?.local_only && <p className="muted small">🔒 {t("حالت فقط لوکال فعال است")}</p>}
        <p className="muted small"><Help text={t("پردازش ویدیوهای طولانی (مثلاً ۱ ساعت) ممکن است چند دقیقه طول بکشد. می‌توانید برنامه را باز بگذارید و کارهای دیگر انجام دهید؛ اگر برنامه بسته شود، از همان مرحله ادامه می‌دهد.")} /> {t("ویدیوهای طولانی هم پشتیبانی می‌شوند.")}</p>
      </Card>
    </div>
  );
}
