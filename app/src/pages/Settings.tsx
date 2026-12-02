import { useEffect, useState } from "react";
import { FILTERS, del, get, openExternal, pickFiles, pickFolder, post, put } from "../api";
import { fmtSize, num, t } from "../i18n";
import { useApp } from "../store";
import { Badge, Btn, Card, Field, Select, Toggle } from "../ui";
import type { Job } from "../types";

const SECTIONS = [
  ["general", "عمومی"], ["models", "سخت‌افزار و مدل‌ها"], ["stt", "تبدیل گفتار به متن"], ["llm", "هوش مصنوعی (ادیت هوشمند)"],
  ["keys", "کلیدهای API"], ["brand", "کیت برند"], ["privacy", "حریم خصوصی و هزینه"], ["about", "درباره و به‌روزرسانی"],
];

export default function Settings() {
  const [sec, setSec] = useState("general");
  return (
    <div className="page settings">
      <h1>{t("تنظیمات")}</h1>
      <div className="set-wrap">
        <div className="set-nav">
          {SECTIONS.map(([id, l]) => <button key={id} className={`nav ${sec === id ? "active" : ""}`} onClick={() => setSec(id)}>{t(l)}</button>)}
        </div>
        <div className="set-body">
          {sec === "general" && <General />}
          {sec === "models" && <Models />}
          {sec === "stt" && <Stt />}
          {sec === "llm" && <Llm />}
          {sec === "keys" && <Keys />}
          {sec === "brand" && <Brand />}
          {sec === "privacy" && <Privacy />}
          {sec === "about" && <About />}
        </div>
      </div>
    </div>
  );
}

function General() {
  const { settings, setSettings } = useApp();
  const folder = async (k: string) => { const d = await pickFolder(); if (d) setSettings({ [k]: d }); };
  return (
    <>
      <Card title={t("حالت نمایش")}>
        <Select value={settings.ui_mode} onChange={(v) => setSettings({ ui_mode: v })} options={[
          { value: "simple", label: t("ساده (پیشنهادی)") }, { value: "pro", label: t("حرفه‌ای (همه تنظیمات)") },
        ]} />
      </Card>
      <Card title={t("پوشه‌ها")} help={t("مدل‌ها حجم زیادی دارند؛ اگر درایو C پر است، پوشه مدل‌ها را روی درایو دیگری بگذارید.")}>
        {[["models_dir", "پوشه مدل‌ها"], ["deps_dir", "پوشه ابزارها"], ["projects_dir", "پوشه پروژه‌ها"]].map(([k, l]) => (
          <Field key={k} label={t(l)}>
            <div className="row gap">
              <input value={settings[k] || ""} placeholder={t("پیش‌فرض")} onChange={(e) => setSettings({ [k]: e.target.value })} />
              <Btn className="small" onClick={() => folder(k)}>📁</Btn>
            </div>
          </Field>
        ))}
        <Field label={t("میرور HuggingFace (اختیاری)")} help={t("اگر دانلود مدل‌ها از HuggingFace کند است یا وصل نمی‌شود، آدرس یک میرور را وارد کنید (مثلاً https://hf-mirror.com).")}>
          <input dir="ltr" value={settings.hf_endpoint || ""} onChange={(e) => setSettings({ hf_endpoint: e.target.value })} placeholder="https://huggingface.co" />
        </Field>
      </Card>
    </>
  );
}

function Models() {
  const { deps, refreshDeps, waitJob, toast, jobs, setSettings, settings } = useApp();
  const [busy, setBusy] = useState<string | null>(null);
  useEffect(() => { refreshDeps(); }, []);
  if (!deps) return <span className="spin" />;
  const hw = deps.hardware;
  const installing = Object.values(jobs).filter((j) => j.kind === "install" && j.status === "running");

  async function install(id: string, label: string, size: number) {
    if (!confirm(t("دانلود {name} ({size})؟", { name: label, size: fmtSize(size) }))) return;
    setBusy(id);
    try {
      const j = await post<Job>(`/deps/${encodeURIComponent(id)}/install`);
      const r = await waitJob(j);
      if (r.status === "done" && r.result?.open_url) openExternal(r.result.open_url);
      if (r.status === "done" && r.result?.message) toast(r.result.message, "info");
      await refreshDeps();
    } finally {
      setBusy(null);
    }
  }
  async function remove(id: string) {
    if (!confirm(t("حذف شود؟"))) return;
    await del(`/deps/${encodeURIComponent(id)}`);
    refreshDeps();
  }

  return (
    <>
      <Card title={t("سیستم شما")} actions={<Btn className="small" kind="ghost" onClick={async () => { await get("/hardware?refresh=true"); refreshDeps(); }}>↻</Btn>}>
        <div className="hw-grid">
          <div><span className="muted">CPU</span><b>{hw.cpu}</b><small>{num(hw.threads)} {t("رشته")}</small></div>
          <div><span className="muted">RAM</span><b>{num(hw.ram_gb)} GB</b></div>
          <div><span className="muted">GPU</span><b>{hw.gpus[0]?.name || "—"}</b><small>{hw.vram_gb ? `${num(hw.vram_gb)} GB` : ""}</small></div>
          <div><span className="muted">{t("سطح")}</span><b>{t({ strong: "قوی", medium: "متوسط", weak: "ضعیف" }[hw.tier as string] || hw.tier)}</b></div>
        </div>
      </Card>
      {installing.map((j) => <p key={j.id} className="note">{j.title}: {j.message}</p>)}
      <Card title={t("ابزارها")}>
        {deps.tools.map((x: any) => (
          <div key={x.id} className="model-row">
            <div>
              <b>{x.name}</b> {x.required && <Badge status="slow">{t("ضروری")}</Badge>}
              <p className="muted small">{x.desc} · {fmtSize(x.size_mb)} · {t("مجوز")}: {x.license}</p>
            </div>
            {x.installed ? (
              <div className="row gap"><span className="ok">✓ {t("نصب است")}</span>{x.id !== "ollama" && <Btn className="small" kind="ghost" onClick={() => remove(x.id)}>🗑</Btn>}</div>
            ) : <Btn className="small" kind="primary" busy={busy === x.id} onClick={() => install(x.id, x.name, x.size_mb)}>{x.install_type === "page" ? t("صفحه دانلود") : t("دانلود و نصب")}</Btn>}
          </div>
        ))}
      </Card>
      <Card title={t("مدل‌های تبدیل گفتار به متن (Whisper)")} help={t("هرچه مدل بزرگ‌تر باشد دقیق‌تر است ولی سخت‌افزار قوی‌تری می‌خواهد. علامت سبز یعنی روی سیستم شما خوب اجرا می‌شود.")}>
        {deps.whisper.map((m: any) => (
          <div key={m.id} className="model-row">
            <div>
              <b>{m.name}</b> {m.recommended && <Badge status="ok">{t("پیشنهادی")}</Badge>} <Badge status={m.rating.status}>{m.rating.note}</Badge>
              <p className="muted small">{m.desc} · {fmtSize(m.size_mb)} · {t("دقت")} {"★".repeat(m.quality)} · {t("سرعت")} {"⚡".repeat(m.speed)}</p>
            </div>
            <div className="row gap">
              {m.installed ? (
                <>
                  <Btn className="small" kind={settings.transcription.local_model === m.id ? "primary" : "ghost"} onClick={() => setSettings({ transcription: { local_model: m.id, engine: "local" } })}>
                    {settings.transcription.local_model === m.id ? "✓ " + t("فعال") : t("استفاده")}
                  </Btn>
                  <Btn className="small" kind="ghost" onClick={() => remove(m.id)}>🗑</Btn>
                </>
              ) : <Btn className="small" busy={busy === m.id} onClick={() => install(m.id, m.name, m.size_mb)}>{t("دانلود")}</Btn>}
            </div>
          </div>
        ))}
      </Card>
      <Card title={t("مدل‌های هوش مصنوعی لوکال (Ollama)")} help={t("برای ادیت هوشمند، اصلاح و ترجمه زیرنویس، انتخاب بخش‌های ریلز. مدل‌های «بینایی» تصویر ویدیو را هم می‌بینند.")}>
        <p className="small">
          Ollama: {deps.ollama.status.running ? <span className="ok">✓ {t("در حال اجرا")}</span> : <span className="warn">{t("اجرا نیست")}</span>}
          {" · "}LM Studio: {deps.lmstudio.running ? <span className="ok">✓ {t("در حال اجرا")} ({num(deps.lmstudio.models.length)} {t("مدل")})</span> : <span className="muted">{t("اجرا نیست")}</span>}
        </p>
        {deps.ollama.models.map((m: any) => (
          <div key={m.id} className="model-row">
            <div>
              <b>{m.name}</b> {m.vision && <Badge status="ok">{t("بینایی")}</Badge>} <Badge status={m.rating.status}>{m.rating.note}</Badge>
              <p className="muted small">{m.desc} · {fmtSize(m.size_mb)}</p>
            </div>
            {m.installed ? <span className="ok">✓</span> : (
              <Btn className="small" disabled={!deps.ollama.status.running} busy={busy === "ollama:" + m.id} onClick={() => install("ollama:" + m.id, m.name, m.size_mb)}>{t("دانلود")}</Btn>
            )}
          </div>
        ))}
      </Card>
    </>
  );
}

function Stt() {
  const { settings, setSettings, deps } = useApp();
  const [prov, setProv] = useState<any>(null);
  useEffect(() => { get("/llm/providers").then(setProv); }, []);
  const s = settings.transcription;
  const set = (patch: any) => setSettings({ transcription: patch });
  const weak = deps?.hardware?.tier === "weak";
  return (
    <Card title={t("تبدیل گفتار به متن")} help={t("برای کات دقیق کلمه‌ای و زیرنویس. لوکال: رایگان و خصوصی، روی سیستم شما. API: سریع و دقیق، نیاز به کلید و اینترنت.")}>
      <Field label={t("موتور")}>
        <Select value={s.engine} onChange={(v) => set({ engine: v })} options={[{ value: "local", label: t("لوکال (روی سیستم من)") }, { value: "api", label: t("API (سرویس آنلاین)") }]} />
      </Field>
      {weak && s.engine === "local" && <p className="warn">{t("سیستم شما ضعیف است؛ پیشنهاد می‌شود از API استفاده کنید (Groq ارزان و سریع است).")}</p>}
      {s.engine === "local" ? (
        <>
          <Field label={t("مدل")}>
            <select value={s.local_model} onChange={(e) => set({ local_model: e.target.value })}>
              <option value="">{t("خودکار (پیشنهادی برای سیستم)")}</option>
              {deps?.whisper.map((m: any) => <option key={m.id} value={m.id}>{m.name} {m.installed ? "✓" : `(${t("دانلود نشده")})`}</option>)}
            </select>
          </Field>
          <Field label={t("پردازنده")}>
            <Select value={s.device} onChange={(v) => set({ device: v })} options={[{ value: "auto", label: t("خودکار") }, { value: "cuda", label: "GPU (CUDA)" }, { value: "cpu", label: "CPU" }]} />
          </Field>
        </>
      ) : prov && (
        <>
          <Field label={t("سرویس")}>
            <select value={s.api_provider} onChange={(e) => set({ api_provider: e.target.value, api_model: "" })}>
              {Object.entries(prov.stt).map(([k, v]: any) => <option key={k} value={k}>{v.name}</option>)}
            </select>
          </Field>
          <Field label={t("مدل")}>
            <select value={s.api_model} onChange={(e) => set({ api_model: e.target.value })}>
              <option value="">{t("پیش‌فرض")}</option>
              {prov.stt[s.api_provider]?.models.map((m: string) => <option key={m} value={m}>{m}</option>)}
            </select>
          </Field>
          <p className="muted small">{t("کلید API این سرویس را در بخش «کلیدهای API» وارد کنید.")}</p>
        </>
      )}
      <Field label={t("زبان گفتار")}>
        <Select value={s.language} onChange={(v) => set({ language: v })} options={[
          { value: "fa", label: "فارسی" }, { value: "en", label: "English" }, { value: "auto", label: t("تشخیص خودکار") },
          { value: "ar", label: "العربية" }, { value: "tr", label: "Türkçe" }, { value: "de", label: "Deutsch" }, { value: "fr", label: "Français" }, { value: "es", label: "Español" }, { value: "ru", label: "Русский" },
        ]} />
      </Field>
      <Field label={t("واژه‌های خاص (با ویرگول)")} help={t("اسم‌ها و اصطلاحاتی که زیاد می‌گویید تا مدل درست بنویسد، مثلاً ChatGPT, Midjourney, mohtips")}>
        <input value={s.vocabulary} onChange={(e) => set({ vocabulary: e.target.value })} />
      </Field>
    </Card>
  );
}

function Llm() {
  const { settings, setSettings, toast } = useApp();
  const [prov, setProv] = useState<any>(null);
  const [models, setModels] = useState<string[]>([]);
  const [testing, setTesting] = useState(false);
  const s = settings.llm;
  useEffect(() => { get("/llm/providers").then(setProv); }, []);
  useEffect(() => { get(`/llm/models?provider=${s.provider}`).then((r) => setModels(r.models)).catch(() => setModels([])); }, [s.provider]);
  const set = (patch: any) => setSettings({ llm: patch });
  if (!prov) return <span className="spin" />;
  const meta = prov.llm[s.provider];
  return (
    <Card title={t("مدل هوش مصنوعی")} help={t("برای ادیت هوشمند، اصلاح و ترجمه زیرنویس، انتخاب ریلز و تحلیل سبک. لوکال (Ollama / LM Studio) رایگان و خصوصی است؛ API (GPT، Claude، Gemini …) قوی‌تر است.")}>
      <Field label={t("سرویس")}>
        <select value={s.provider} onChange={(e) => set({ provider: e.target.value, model: "", vision_model: "" })}>
          {Object.entries(prov.llm).map(([k, v]: any) => <option key={k} value={k}>{v.name}</option>)}
        </select>
      </Field>
      {s.provider === "custom" && (
        <Field label={t("آدرس سرویس (سازگار با OpenAI)")}><input dir="ltr" value={s.base_url} onChange={(e) => set({ base_url: e.target.value })} placeholder="https://…/v1" /></Field>
      )}
      {s.provider === "ollama" && !prov.ollama.running && <p className="warn">{t("Ollama اجرا نیست. از «سخت‌افزار و مدل‌ها» نصبش کنید یا برنامه‌اش را باز کنید.")}</p>}
      {s.provider === "lmstudio" && !prov.lmstudio.running && <p className="warn">{t("LM Studio اجرا نیست. در LM Studio سرور محلی (Local Server) را روشن کنید.")}</p>}
      <Field label={t("مدل")}>
        <input list="llm-models" dir="ltr" value={s.model} onChange={(e) => set({ model: e.target.value })} placeholder={meta?.suggested?.[0] || ""} />
        <datalist id="llm-models">{[...new Set([...(meta?.suggested || []), ...models])].map((m) => <option key={m} value={m} />)}</datalist>
      </Field>
      <Field label={t("مدل بینایی (اختیاری)")} help={t("مدلی که تصویر را می‌فهمد؛ اگر خالی باشد همان مدل بالا استفاده می‌شود.")}>
        <input list="llm-models" dir="ltr" value={s.vision_model} onChange={(e) => set({ vision_model: e.target.value })} />
      </Field>
      <Field label={t("خلاقیت")}><input type="range" min={0} max={1} step={0.05} value={s.temperature} onChange={(e) => set({ temperature: +e.target.value })} /></Field>
      <Btn busy={testing} onClick={async () => {
        setTesting(true);
        try { const r = await post("/llm/test", { provider: s.provider, model: s.model }); toast(`✓ ${r.model}: ${r.reply}`, "ok"); }
        catch (e: any) { toast(e.message, "err"); } finally { setTesting(false); }
      }}>{t("تست اتصال")}</Btn>
    </Card>
  );
}

const KEY_LABELS: Record<string, string> = {
  openai: "OpenAI", anthropic: "Anthropic (Claude)", gemini: "Google Gemini", openrouter: "OpenRouter", groq: "Groq",
  custom_llm: "سرویس سفارشی", elevenlabs: "ElevenLabs", deepgram: "Deepgram", assemblyai: "AssemblyAI", huggingface: "HuggingFace",
};
const KEY_URLS: Record<string, string> = {
  openai: "https://platform.openai.com/api-keys", anthropic: "https://console.anthropic.com/settings/keys", gemini: "https://aistudio.google.com/apikey",
  openrouter: "https://openrouter.ai/keys", groq: "https://console.groq.com/keys", elevenlabs: "https://elevenlabs.io/app/settings/api-keys",
  deepgram: "https://console.deepgram.com", assemblyai: "https://www.assemblyai.com/dashboard", huggingface: "https://huggingface.co/settings/tokens",
};

function Keys() {
  const [st, setSt] = useState<any>(null);
  const [vals, setVals] = useState<Record<string, string>>({});
  const { toast } = useApp();
  useEffect(() => { get("/secrets").then(setSt); }, []);
  if (!st) return <span className="spin" />;
  return (
    <Card title={t("کلیدهای API")} help={t("کلیدها در محل امن سیستم‌عامل (Windows Credential Manager / macOS Keychain) ذخیره می‌شوند و هیچ‌جا ارسال نمی‌شوند جز همان سرویس.")}>
      <p className="muted small">{t("محل ذخیره")}: {st.backend === "keychain" ? t("محل امن سیستم‌عامل") : t("فایل محلی")}</p>
      {Object.entries(st.keys).map(([k, v]: any) => (
        <div key={k} className="key-row">
          <span className="key-n">{t(KEY_LABELS[k] || k)}</span>
          <input type="password" dir="ltr" placeholder={v.set ? v.hint : t("وارد نشده")} value={vals[k] || ""} onChange={(e) => setVals({ ...vals, [k]: e.target.value })} />
          <Btn className="small" kind="primary" disabled={!vals[k]} onClick={async () => { setSt(await put(`/secrets/${k}`, { value: vals[k] })); setVals({ ...vals, [k]: "" }); toast(t("ذخیره شد"), "ok"); }}>{t("ذخیره")}</Btn>
          {v.set && <Btn className="small" kind="ghost" onClick={async () => setSt(await del(`/secrets/${k}`))}>🗑</Btn>}
          {KEY_URLS[k] && <a className="small" onClick={() => openExternal(KEY_URLS[k])}>{t("گرفتن کلید")}</a>}
        </div>
      ))}
    </Card>
  );
}

function Brand() {
  const { settings, setSettings } = useApp();
  const b = settings.brand;
  const set = (patch: any) => setSettings({ brand: patch });
  const file = async (k: string, filters: any) => { const f = await pickFiles(filters, false); if (f[0]) set({ [k]: f[0] }); };
  const name0 = (p: string) => (p ? p.split(/[\\/]/).pop() : t("انتخاب نشده"));
  return (
    <>
      <Card title={t("کیت برند")} help={t("یک بار تنظیم کنید؛ در همه پروژه‌ها و ریلزها استفاده می‌شود.")}>
        <Field label={t("نام کانال / برند")}><input value={b.name} onChange={(e) => set({ name: e.target.value })} /></Field>
        <div className="grid2">
          <Field label={t("لوگو")}><div className="row gap"><span className="grow">{name0(b.logo)}</span><Btn className="small" onClick={() => file("logo", FILTERS.image)}>📁</Btn></div></Field>
          <Field label={t("جای لوگو")}>
            <Select value={b.logo_position} onChange={(v) => set({ logo_position: v })} options={[
              { value: "top-right", label: t("بالا راست") }, { value: "top-left", label: t("بالا چپ") }, { value: "bottom-right", label: t("پایین راست") }, { value: "bottom-left", label: t("پایین چپ") },
            ]} />
          </Field>
          <Field label={t("ویدیوی اینترو")}><div className="row gap"><span className="grow">{name0(b.intro)}</span><Btn className="small" onClick={() => file("intro", FILTERS.video)}>📁</Btn></div></Field>
          <Field label={t("ویدیوی اوترو (لایک/سابسکرایب)")}><div className="row gap"><span className="grow">{name0(b.outro)}</span><Btn className="small" onClick={() => file("outro", FILTERS.video)}>📁</Btn></div></Field>
        </div>
        <Toggle value={b.use_intro} onChange={(v) => set({ use_intro: v })} label={t("اینترو به‌صورت پیش‌فرض در پروژه‌های جدید")} />
        <Toggle value={b.use_outro} onChange={(v) => set({ use_outro: v })} label={t("اوترو به‌صورت پیش‌فرض در پروژه‌های جدید")} />
        <Toggle value={b.watermark} onChange={(v) => set({ watermark: v })} label={t("لوگو به‌صورت پیش‌فرض روی ویدیو")} />
      </Card>
      <Card title={t("رنگ‌ها و فونت‌ها")}>
        <div className="grid2">
          {[["bg", "پس‌زمینه"], ["primary", "رنگ اصلی"], ["accent", "رنگ تأکید"], ["text", "متن"]].map(([k, l]) => (
            <Field key={k} label={t(l)}><input type="color" value={b.colors[k]} onChange={(e) => set({ colors: { [k]: e.target.value } })} /></Field>
          ))}
          <Field label={t("فونت تیترها")}><Select value={b.title_font} onChange={(v) => set({ title_font: v })} options={["Lalezar", "Vazirmatn"].map((f) => ({ value: f, label: f }))} /></Field>
          <Field label={t("فونت متن")}><Select value={b.body_font} onChange={(v) => set({ body_font: v })} options={["Vazirmatn", "Lalezar"].map((f) => ({ value: f, label: f }))} /></Field>
        </div>
      </Card>
    </>
  );
}

function Privacy() {
  const { settings, setSettings } = useApp();
  const pr = settings.pricing;
  return (
    <>
      <Card title={t("حالت فقط لوکال")} help={t("وقتی روشن باشد، هیچ داده‌ای به سرویس‌های آنلاین فرستاده نمی‌شود؛ فقط مدل‌های روی سیستم شما استفاده می‌شوند.")}>
        <Toggle value={settings.local_only} onChange={(v) => setSettings({ local_only: v })} label={t("فقط از مدل‌های لوکال استفاده شود")} />
      </Card>
      <Card title={t("قیمت‌های تقریبی (دلار)")} help={t("برای نمایش هزینه تقریبی قبل از استفاده از API. اگر قیمت سرویسی تغییر کرد، اینجا اصلاح کنید.")}>
        <h4>{t("تبدیل گفتار به متن (هر دقیقه)")}</h4>
        <div className="grid3">
          {Object.entries(pr.transcription_per_min).map(([k, v]: any) => (
            <Field key={k} label={k}><input type="number" step={0.0001} value={v} onChange={(e) => setSettings({ pricing: { transcription_per_min: { [k]: +e.target.value } } })} /></Field>
          ))}
        </div>
        <h4>{t("مدل‌های زبانی (هر میلیون توکن ورودی / خروجی)")}</h4>
        <div className="grid3">
          {Object.keys(pr.llm_per_mtok_in).map((k) => (
            <Field key={k} label={k}>
              <div className="row gap">
                <input type="number" step={0.01} value={pr.llm_per_mtok_in[k]} onChange={(e) => setSettings({ pricing: { llm_per_mtok_in: { [k]: +e.target.value } } })} />
                <input type="number" step={0.01} value={pr.llm_per_mtok_out[k]} onChange={(e) => setSettings({ pricing: { llm_per_mtok_out: { [k]: +e.target.value } } })} />
              </div>
            </Field>
          ))}
        </div>
      </Card>
    </>
  );
}

function About() {
  const [info, setInfo] = useState<any>(null);
  const [upd, setUpd] = useState<any>(null);
  const [logs, setLogs] = useState("");
  useEffect(() => { get("/app/info").then(setInfo); }, []);
  if (!info) return <span className="spin" />;
  return (
    <Card title={t("درباره ویدیار")}>
      <p>{t("نسخه")} {info.version} · {info.platform}</p>
      <p className="muted small">{t("پوشه داده‌ها")}: <span dir="ltr">{info.data_dir}</span></p>
      <p className="muted small">FFmpeg: {info.ffmpeg?.version || t("نصب نیست")}</p>
      <p className="muted small">{t("نسخه")}: {info.features.edition === "community" ? t("رایگان و متن‌باز") : info.features.edition}</p>
      <div className="row gap wrap">
        <Btn onClick={async () => setUpd(await get("/update/check"))}>{t("بررسی به‌روزرسانی")}</Btn>
        <Btn kind="ghost" onClick={() => openExternal(`https://github.com/${info.repo}`)}>GitHub</Btn>
        <Btn kind="ghost" onClick={async () => setLogs(await get("/logs"))}>{t("نمایش گزارش خطاها")}</Btn>
      </div>
      {upd && (upd.available ? <p className="note">{t("نسخه جدید")}: {upd.latest} <a onClick={() => openExternal(upd.url)}>{t("دانلود")}</a></p> : <p className="ok">{t("آخرین نسخه را دارید.")}</p>)}
      {logs && <pre className="logs" dir="ltr">{logs}</pre>}
      <p className="muted small">{t("فونت‌ها: وزیرمتن و لاله‌زار (مجوز OFL). مدل‌ها: Whisper (MIT)، Silero VAD (MIT)، YuNet (MIT).")}</p>
    </Card>
  );
}
