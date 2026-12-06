import { useEffect, useState } from "react";
import { del, get, openExternal, post, put } from "../api";
import { t } from "../i18n";
import { useApp } from "../store";
import { Badge, Btn, Caps, Card, Field, More, Segmented, Select, Toggle } from "../ui";

/** The ONE place where AI is configured. Every AI feature of the app (smart edit, subtitle fixing and
 *  translation, reels picking, script detection, reference-style analysis, quality check) uses it. */
export default function AiSettings() {
  const { settings, setSettings, toast, deps } = useApp();
  const [prov, setProv] = useState<any>(null);
  const [keys, setKeys] = useState<any>(null);
  const [models, setModels] = useState<string[]>([]);
  const [key, setKey] = useState("");
  const [sttKeyVal, setSttKeyVal] = useState("");
  const [status, setStatus] = useState<any>(null);
  const [testing, setTesting] = useState(false);
  const s = settings.llm;
  const tr = settings.transcription;

  const refresh = () => {
    get("/secrets").then(setKeys);
    get("/ai/status").then(setStatus);
  };
  useEffect(() => {
    get("/llm/providers").then(setProv);
    refresh();
  }, []);
  useEffect(() => {
    get(`/llm/models?provider=${s.provider}`).then((r) => setModels(r.models)).catch(() => setModels([]));
    get("/ai/status").then(setStatus);
  }, [s.provider, s.model, keys]);
  if (!prov || !keys) return <span className="spin" />;

  const meta = prov.llm[s.provider] || {};
  const local = !meta.online;
  const kind = local ? "local" : "online";
  const providers = Object.entries(prov.llm).filter(([, v]: any) => (kind === "local" ? !v.online : v.online));
  const keyName = meta.key;
  const hasKey = keyName && keys.keys[keyName]?.set;
  const set = (patch: any) => setSettings({ llm: patch });

  async function saveKey(name: string, value: string) {
    setKeys(await put(`/secrets/${name}`, { value }));
    setKey("");
    setSttKeyVal("");
    toast(t("کلید ذخیره شد"), "ok");
  }

  const sttProv = prov.stt[tr.api_provider];
  const sttKey = sttProv?.key;

  return (
    <>
      <Card title={t("هوش مصنوعی")} help={t("فقط یک بار اینجا تنظیم کنید. همه بخش‌های هوشمند (ادیت هوشمند، اصلاح و ترجمه زیرنویس، انتخاب ریلز، تشخیص خواندن متن، تحلیل ویدیوی نمونه و بررسی کیفیت خروجی) از همین استفاده می‌کنند.")}>
        <Segmented value={kind} onChange={(v) => set({ provider: v === "local" ? "ollama" : "gemini", model: "" })}
          options={[{ value: "online", label: t("آنلاین (با کلید API)") }, { value: "local", label: t("لوکال (روی کامپیوتر خودم)") }]} />
        <div className="grid2">
          <Field label={t("سرویس")}>
            <select value={s.provider} onChange={(e) => set({ provider: e.target.value, model: "" })}>
              {providers.map(([k, v]: any) => <option key={k} value={k}>{v.name}</option>)}
            </select>
          </Field>
          <Field label={t("مدل")}>
            <input list="ai-models" dir="ltr" value={s.model} onChange={(e) => set({ model: e.target.value })} placeholder={meta.suggested?.[0] || ""} />
            <datalist id="ai-models">{[...new Set([...(meta.suggested || []), ...models])].map((m) => <option key={m} value={m} />)}</datalist>
          </Field>
        </div>
        {s.provider === "custom" && (
          <Field label={t("آدرس سرویس (هر سرور سازگار با OpenAI)")}><input dir="ltr" value={s.base_url} onChange={(e) => set({ base_url: e.target.value })} placeholder="https://…/v1" /></Field>
        )}
        {keyName && (
          <Field label={t("کلید API")}>
            <div className="row gap">
              <input type="password" dir="ltr" value={key} placeholder={hasKey ? keys.keys[keyName].hint : t("کلید را اینجا بچسبانید")} onChange={(e) => setKey(e.target.value)} />
              <Btn className="small" kind="primary" disabled={!key} onClick={() => saveKey(keyName, key)}>{t("ذخیره")}</Btn>
              {hasKey && <Btn className="small" kind="ghost" onClick={async () => setKeys(await del(`/secrets/${keyName}`))}>🗑</Btn>}
              {meta.key_url && <a className="small nowrap" onClick={() => openExternal(meta.key_url)}>{t("گرفتن کلید")}</a>}
            </div>
          </Field>
        )}
        {s.provider === "ollama" && !prov.ollama.running && <p className="warn small">{t("Ollama اجرا نیست. از «ابزارها و مدل‌ها» نصبش کنید یا برنامه‌اش را باز کنید.")}</p>}
        {s.provider === "lmstudio" && !prov.lmstudio.running && <p className="warn small">{t("در LM Studio، سرور محلی (Local Server) را روشن کنید.")}</p>}
        <div className="row gap wrap ai-status">
          {status?.ok ? <Badge status="ok">{t("آماده")}</Badge> : <Badge status="no">{t("تنظیم نشده")}</Badge>}
          <Caps caps={status?.caps} />
          <Btn className="small" busy={testing} onClick={async () => {
            setTesting(true);
            try { const r = await post("/llm/test", { provider: s.provider, model: s.model }); toast(`✓ ${r.model}`, "ok"); }
            catch (e: any) { toast(e.message, "err"); } finally { setTesting(false); }
          }}>{t("تست اتصال")}</Btn>
        </div>
        <p className="muted small">
          {t("برای «گوش دادن به محل کات‌ها» مدل باید صدا بفهمد (مثل Gemini). اگر نفهمد، بررسی با Whisper و تحلیل سیگنال انجام می‌شود.")}
        </p>
        <More title={t("تنظیمات بیشتر")}>
          <div className="grid2">
            <Field label={t("مدل صدا را می‌فهمد؟")}>
              <Select value={s.audio} onChange={(v) => set({ audio: v })} options={[{ value: "auto", label: t("خودکار") }, { value: "yes", label: t("بله") }, { value: "no", label: t("خیر") }]} />
            </Field>
            <Field label={t("مدل تصویر را می‌فهمد؟")}>
              <Select value={s.vision} onChange={(v) => set({ vision: v })} options={[{ value: "auto", label: t("خودکار") }, { value: "yes", label: t("بله") }, { value: "no", label: t("خیر") }]} />
            </Field>
          </div>
          <Field label={t("خلاقیت")}><input type="range" min={0} max={1} step={0.05} value={s.temperature} onChange={(e) => set({ temperature: +e.target.value })} /></Field>
          <Toggle value={settings.local_only} onChange={(v) => setSettings({ local_only: v })} label={t("حالت فقط لوکال (هیچ داده‌ای به اینترنت فرستاده نشود)")} />
        </More>
      </Card>

      <Card title={t("متن‌نویسی گفتار (برای کات دقیق و زیرنویس)")} help={t("پیش‌فرض: faster-whisper مدل small روی کامپیوتر خودتان؛ زمان دقیق هر کلمه را برای پیدا کردن تپق‌ها و جای دقیق کات می‌دهد.")}>
        <Segmented value={tr.engine} onChange={(v) => setSettings({ transcription: { engine: v } })}
          options={[{ value: "local", label: t("لوکال (Whisper)") }, { value: "api", label: t("سرویس آنلاین") }]} />
        {tr.engine === "local" ? (
          <Field label={t("مدل")}>
            <select value={tr.local_model} onChange={(e) => setSettings({ transcription: { local_model: e.target.value } })}>
              {deps?.whisper.map((m: any) => <option key={m.id} value={m.id}>{m.name}{m.recommended ? " — " + t("پیشنهادی برای این سیستم") : ""} {m.installed ? "✓" : `(${t("دانلود نشده")})`}</option>)}
            </select>
          </Field>
        ) : (
          <div className="grid2">
            <Field label={t("سرویس")}>
              <select value={tr.api_provider} onChange={(e) => setSettings({ transcription: { api_provider: e.target.value, api_model: "" } })}>
                {Object.entries(prov.stt).map(([k, v]: any) => <option key={k} value={k}>{v.name}</option>)}
              </select>
            </Field>
            <Field label={keys.keys[sttKey]?.set ? t("کلید (ذخیره شده)") : t("کلید API این سرویس")}>
              <div className="row gap">
                <input type="password" dir="ltr" value={sttKeyVal} placeholder={keys.keys[sttKey]?.hint || ""} onChange={(e) => setSttKeyVal(e.target.value)} />
                <Btn className="small" kind="primary" disabled={!sttKeyVal} onClick={() => saveKey(sttKey, sttKeyVal)}>{t("ذخیره")}</Btn>
              </div>
            </Field>
          </div>
        )}
        <div className="grid2">
          <Field label={t("زبان گفتار")}>
            <Select value={tr.language} onChange={(v) => setSettings({ transcription: { language: v } })} options={[
              { value: "fa", label: "فارسی" }, { value: "en", label: "English" }, { value: "auto", label: t("تشخیص خودکار") },
              { value: "ar", label: "العربية" }, { value: "tr", label: "Türkçe" }, { value: "de", label: "Deutsch" }, { value: "fr", label: "Français" },
            ]} />
          </Field>
          <Field label={t("واژه‌های خاص (با ویرگول)")}><input value={tr.vocabulary} onChange={(e) => setSettings({ transcription: { vocabulary: e.target.value } })} placeholder="ChatGPT, Midjourney" /></Field>
        </div>
      </Card>

      <Card title={t("بررسی کیفیت خروجی")} help={t("بعد از ساخت خروجی، محل همه کات‌ها، بلندی صدا، سطح موسیقی و تصویر بررسی می‌شود؛ مشکلات قابل اصلاح خودکار درست و ویدیو دوباره ساخته می‌شود.")}>
        <Toggle value={settings.qc.enabled} onChange={(v) => setSettings({ qc: { enabled: v } })} label={t("بعد از هر خروجی نهایی بررسی شود")} />
        <Toggle value={settings.qc.auto_fix} onChange={(v) => setSettings({ qc: { auto_fix: v } })} label={t("مشکلات خودکار اصلاح و دوباره رندر شود")} />
        <Toggle value={settings.qc.use_ai} onChange={(v) => setSettings({ qc: { use_ai: v } })} label={t("هوش مصنوعی هم به کات‌ها گوش دهد و زوم‌ها را ببیند")} />
        <Field label={t("حداکثر دور بازبینی")}>
          <Segmented value={String(settings.qc.rounds ?? 3)} onChange={(v) => setSettings({ qc: { rounds: +v } })} options={[{ value: "1", label: "۱" }, { value: "2", label: "۲" }, { value: "3", label: "۳" }]} />
        </Field>
      </Card>
    </>
  );
}
