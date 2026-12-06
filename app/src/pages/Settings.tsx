import { useEffect, useState } from "react";
import { del, get, openExternal, pickFolder, post } from "../api";
import { fmtSize, num, t } from "../i18n";
import { useApp } from "../store";
import { Badge, Btn, Card, Field, More } from "../ui";
import AiSettings from "../components/AiSettings";
import type { Job } from "../types";

const SECTIONS = [["ai", "🤖", "هوش مصنوعی"], ["tools", "🧰", "ابزارها و مدل‌ها"], ["general", "⚙️", "عمومی"]];

export default function Settings() {
  const [sec, setSec] = useState(localStorage.getItem("vidyar.settingsTab") || "ai");
  const pick = (s: string) => { setSec(s); localStorage.setItem("vidyar.settingsTab", s); };
  return (
    <div className="page narrow">
      <h1>{t("تنظیمات")}</h1>
      <div className="top-tabs">
        {SECTIONS.map(([id, ic, l]) => <button key={id} className={`tab ${sec === id ? "active" : ""}`} onClick={() => pick(id)}>{ic} {t(l)}</button>)}
      </div>
      {sec === "ai" && <AiSettings />}
      {sec === "tools" && <Tools />}
      {sec === "general" && <General />}
    </div>
  );
}

export function Tools() {
  const { deps, refreshDeps, waitJob, toast, jobs, setSettings } = useApp();
  const [busy, setBusy] = useState<string | null>(null);
  useEffect(() => { refreshDeps(); }, []);
  if (!deps) return <span className="spin" />;
  const hw = deps.hardware;
  const installing = Object.values(jobs).filter((j) => j.kind === "install" && j.status === "running");
  const ff = deps.tools.find((x: any) => x.id === "ffmpeg");
  const small = deps.whisper.find((m: any) => m.id === deps.recommended_whisper);
  const te = deps.text_engine;

  async function install(id: string) {
    setBusy(id);
    try {
      const j = await post<Job>(`/deps/${encodeURIComponent(id)}/install`);
      const r = await waitJob(j);
      if (r.status === "done" && r.result?.open_url) openExternal(r.result.open_url);
      if (r.status === "done" && r.result?.message) toast(r.result.message, "info");
      if (r.status === "error") toast(r.error || "", "err");
      await refreshDeps();
    } finally {
      setBusy(null);
    }
  }
  async function installRequired() {
    if (!ff.installed) await install("ffmpeg");
    if (!small.installed) {
      await install(small.id);
      await setSettings({ transcription: { local_model: small.id } });
    }
  }
  const remove = async (id: string) => { if (confirm(t("حذف شود؟"))) { await del(`/deps/${encodeURIComponent(id)}`); refreshDeps(); } };
  const row = (name: string, desc: string, ok: boolean, action?: React.ReactNode) => (
    <div className="model-row" key={name}>
      <div><b>{name}</b><p className="muted small">{desc}</p></div>
      {ok ? <span className="ok nowrap">✓ {t("آماده")}</span> : action}
    </div>
  );

  return (
    <>
      <Card title={t("ابزارهای اصلی")} help={t("این‌ها همان ابزارهایی هستند که ادیت با آن‌ها انجام می‌شود. موارد لازم فقط با اجازه شما و داخل برنامه دانلود می‌شوند.")}
        actions={!deps.ready && <Btn kind="primary" busy={!!busy} onClick={installRequired}>{t("نصب موارد لازم")}</Btn>}>
        {installing.map((j) => <p key={j.id} className="note small">{j.title}: {j.message}</p>)}
        {row("FFmpeg / FFprobe", t("برش، استخراج و پردازش صدا، میکس، فیلترهای صوتی و خروجی H.264/AAC") + ` · ${fmtSize(ff?.size_mb || 140)}`, ff?.installed,
          <Btn className="small" kind="primary" busy={busy === "ffmpeg"} onClick={() => install("ffmpeg")}>{t("دانلود و نصب")}</Btn>)}
        {row(`faster-whisper · ${small?.name || ""}`, t("پیاده کردن گفتار با زمان دقیق هر کلمه، برای پیدا کردن تپق‌ها و جای دقیق کات (مدل مناسب سیستم شما)") + ` · ${fmtSize(small?.size_mb || 484)}`, small?.installed,
          <Btn className="small" kind="primary" busy={busy === small?.id} onClick={() => install(small.id)}>{t("دانلود")}</Btn>)}
        {row("Pillow + Raqm", t("نوشتن درست متن فارسی (اتصال حروف و راست‌به‌چپ)، قاب‌ها و سایه‌ها") + (te.raqm ? ` · FriBiDi ${te.fribidi}` : ""), te.raqm,
          <span className="warn small">{t("در دسترس نیست؛ زیرنویس با موتور جایگزین ساخته می‌شود. برنامه را دوباره نصب کنید.")}</span>)}
        {row("Python · NumPy · OpenCV", t("سینک صدا، تحلیل سکوت، دنبال کردن صورت، زوم، کراپ و انیمیشن‌ها (داخل برنامه)"), true)}
        {row("Vazirmatn · Lalezar", t("فونت‌ها (Black، ExtraBold، Bold، Medium) داخل برنامه"), true)}
      </Card>

      <Card title={t("سیستم شما")} actions={<Btn className="small" kind="ghost" onClick={async () => { await get("/hardware?refresh=true"); refreshDeps(); }}>↻</Btn>}>
        <div className="hw-grid">
          <div><span className="muted">CPU</span><b>{hw.cpu}</b><small>{num(hw.threads)} {t("رشته")}</small></div>
          <div><span className="muted">RAM</span><b>{num(hw.ram_gb)} GB</b></div>
          <div><span className="muted">GPU</span><b>{hw.gpus[0]?.name || "—"}</b><small>{hw.vram_gb ? `${num(hw.vram_gb)} GB` : ""}</small></div>
          <div><span className="muted">{t("سطح")}</span><b>{t({ strong: "قوی", medium: "متوسط", weak: "ضعیف" }[hw.tier as string] || hw.tier)}</b></div>
        </div>
        {hw.tier === "weak" && <p className="warn small">{t("برای سرعت بیشتر، در «هوش مصنوعی» متن‌نویسی را روی سرویس آنلاین بگذارید.")}</p>}
      </Card>

      <More title={t("موارد اختیاری (شتاب کارت گرافیک، مدل دقیق‌تر، دانلود از یوتیوب، Ollama)")}>
        {deps.tools.filter((x: any) => x.id !== "ffmpeg").map((x: any) => (
          <div key={x.id} className="model-row">
            <div><b>{x.name}</b><p className="muted small">{x.desc} · {fmtSize(x.size_mb)}</p></div>
            {x.installed ? <div className="row gap"><span className="ok">✓</span>{x.id !== "ollama" && <Btn className="small" kind="ghost" onClick={() => remove(x.id)}>🗑</Btn>}</div>
              : <Btn className="small" busy={busy === x.id} onClick={() => install(x.id)}>{x.install_type === "page" ? t("صفحه دانلود") : t("دانلود")}</Btn>}
          </div>
        ))}
        {deps.whisper.filter((m: any) => m.id !== small.id).map((m: any) => (
          <div key={m.id} className="model-row">
            <div><b>{m.name}</b> {m.accurate && <Badge status="ok">{t("دقیق‌تر برای سیستم شما")}</Badge>} <Badge status={m.rating.status}>{m.rating.note}</Badge>
              <p className="muted small">{m.desc} · {fmtSize(m.size_mb)}</p></div>
            {m.installed ? <Btn className="small" kind="ghost" onClick={() => remove(m.id)}>🗑</Btn>
              : <Btn className="small" busy={busy === m.id} onClick={() => install(m.id)}>{t("دانلود")}</Btn>}
          </div>
        ))}
        {deps.ollama.status.running && deps.ollama.models.map((m: any) => (
          <div key={m.id} className="model-row">
            <div><b>Ollama · {m.name}</b> {m.vision && <Badge status="ok">{t("تصویر")}</Badge>} <Badge status={m.rating.status}>{m.rating.note}</Badge>
              <p className="muted small">{m.desc} · {fmtSize(m.size_mb)}</p></div>
            {m.installed ? <span className="ok">✓</span> : <Btn className="small" busy={busy === "ollama:" + m.id} onClick={() => install("ollama:" + m.id)}>{t("دانلود")}</Btn>}
          </div>
        ))}
      </More>
    </>
  );
}

function General() {
  const { settings, setSettings, go } = useApp();
  const [info, setInfo] = useState<any>(null);
  const [logs, setLogs] = useState("");
  useEffect(() => { get("/app/info").then(setInfo); }, []);
  const folder = async (k: string) => { const d = await pickFolder(); if (d) setSettings({ [k]: d }); };
  return (
    <>
      <Card title={t("پوشه‌ها")} help={t("مدل‌ها حجم زیادی دارند؛ اگر درایو C پر است، پوشه مدل‌ها را جای دیگری بگذارید.")}>
        {[["export_dir", "پوشه خروجی ویدیوها"], ["models_dir", "پوشه مدل‌ها"], ["projects_dir", "پوشه پروژه‌ها"]].map(([k, l]) => {
          const val = k === "export_dir" ? settings.export.output_dir : settings[k];
          const setV = (v: string) => (k === "export_dir" ? setSettings({ export: { output_dir: v } }) : setSettings({ [k]: v }));
          return (
            <Field key={k} label={t(l)}>
              <div className="row gap">
                <input value={val || ""} placeholder={k === "export_dir" ? t("کنار فایل اصلی") : t("پیش‌فرض")} onChange={(e) => setV(e.target.value)} />
                <Btn className="small" onClick={async () => { const d = await pickFolder(); if (d) setV(d); }}>📁</Btn>
              </div>
            </Field>
          );
        })}
        <More title={t("بیشتر")}>
          <Field label={t("پوشه ابزارها")}><div className="row gap"><input value={settings.deps_dir || ""} onChange={(e) => setSettings({ deps_dir: e.target.value })} /><Btn className="small" onClick={() => folder("deps_dir")}>📁</Btn></div></Field>
          <Field label={t("میرور HuggingFace (اگر دانلود مدل وصل نمی‌شود)")}><input dir="ltr" value={settings.hf_endpoint || ""} onChange={(e) => setSettings({ hf_endpoint: e.target.value })} placeholder="https://huggingface.co" /></Field>
        </More>
      </Card>
      {info && (
        <Card title={t("درباره ویدیار")}>
          <p>{t("نسخه")} {info.version} · {t("رایگان و متن‌باز")}</p>
          <p className="muted small">FFmpeg: {info.ffmpeg?.version || t("نصب نیست")} · <span dir="ltr">{info.data_dir}</span></p>
          <div className="row gap wrap">
            <Btn className="small" kind="ghost" onClick={() => openExternal(`https://github.com/${info.repo}`)}>GitHub</Btn>
            <Btn className="small" kind="ghost" onClick={async () => setLogs(await get("/logs"))}>{t("گزارش خطاها")}</Btn>
            <Btn className="small" kind="ghost" onClick={async () => { await setSettings({ first_run_done: false }); go("setup"); }}>{t("راه‌اندازی دوباره")}</Btn>
          </div>
          {logs && <pre className="logs" dir="ltr">{logs}</pre>}
        </Card>
      )}
    </>
  );
}
