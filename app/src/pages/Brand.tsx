import { FILTERS, mediaUrl, pickFiles } from "../api";
import { t } from "../i18n";
import { useApp } from "../store";
import { Btn, Card, Field, Segmented, Select, Toggle } from "../ui";

const name0 = (p: string) => (p ? p.split(/[\\/]/).pop() : "");

function AssetRow({ label, k, kind, hint }: { label: string; k: string; kind: "image" | "audio" | "video"; hint?: string }) {
  const { settings, setSettings } = useApp();
  const v = settings.brand[k] || "";
  const pick = async () => {
    const f = await pickFiles(kind === "image" ? FILTERS.image : kind === "audio" ? FILTERS.audio : FILTERS.video, false);
    if (f[0]) setSettings({ brand: { [k]: f[0] } });
  };
  return (
    <div className="asset-row">
      <div className="asset-prev">
        {v && kind === "image" ? <img src={mediaUrl(v)} /> : <span>{kind === "audio" ? "🎵" : kind === "video" ? "🎞" : "🖼"}</span>}
      </div>
      <div className="grow">
        <b>{t(label)}</b>
        <div className="muted small">{v ? name0(v) : hint ? t(hint) : t("انتخاب نشده")}</div>
        {v && kind === "audio" && <audio controls src={mediaUrl(v)} preload="none" />}
      </div>
      <Btn className="small" onClick={pick}>{v ? t("تغییر") : t("انتخاب")}</Btn>
      {v && <button className="x" onClick={() => setSettings({ brand: { [k]: "" } })}>✕</button>}
    </div>
  );
}

/** Brand kit: the user's own files (music, bell sound, icons, logo) and look, set once for every project. */
export default function Brand() {
  const { settings, setSettings } = useApp();
  const b = settings.brand;
  const set = (patch: any) => setSettings({ brand: patch });
  return (
    <div className="page narrow">
      <h1>{t("کیت برند")}</h1>
      <p className="muted">{t("فایل‌های خودتان را یک بار اینجا بدهید؛ در همه ویدیوها و ریلزها استفاده می‌شوند.")}</p>

      <Card title={t("صدا")} help={t("موسیقی خیلی آرام زیر صدا پخش می‌شود (به‌طور پیش‌فرض ۲۴ دسی‌بل آرام‌تر از صدای گوینده). صدای زنگوله دقیقاً وقتی در اوترو روی زنگوله کلیک می‌شود پخش می‌شود.")}>
        <Field label={t("صدای اصلی ویدیو وقتی دو فایل دارید")}>
          <Segmented value={settings.audio.source} onChange={(v) => setSettings({ audio: { source: v } })} options={[
            { value: "auto", label: t("خودکار (بهترین کیفیت)") }, { value: "screen", label: t("صدای ضبط صفحه") }, { value: "face", label: t("صدای دوربین") },
          ]} />
        </Field>
        <AssetRow label="موزیک پس‌زمینه" k="music" kind="audio" />
        <AssetRow label="صدای زنگوله" k="bell_sound" kind="audio" hint="اگر ندهید، یک صدای زنگ ساده استفاده می‌شود" />
        <Field label={t("موسیقی چند دسی‌بل آرام‌تر از صدا باشد؟")}>
          <div className="row gap">
            <input type="range" min={14} max={34} step={1} value={settings.audio.music_gap_lu} onChange={(e) => setSettings({ audio: { music_gap_lu: +e.target.value } })} />
            <b className="nowrap">{settings.audio.music_gap_lu} dB</b>
          </div>
        </Field>
      </Card>

      <Card title={t("اوترو (لایک، سابسکرایب، زنگوله)")} help={t("در ثانیه‌های پایانی، تصویر گوینده تمام‌صفحه می‌شود؛ نشانگر موس روی لایک، سابسکرایب و زنگوله کلیک می‌کند و زنگوله تکان می‌خورد.")}>
        <Toggle value={b.outro} onChange={(v) => set({ outro: v })} label={t("اوترو در پایان ویدیو")} />
        <AssetRow label="آیکون لایک" k="like_icon" kind="image" hint="PNG با پس‌زمینه شفاف" />
        <AssetRow label="آیکون زنگوله" k="bell_icon" kind="image" hint="PNG با پس‌زمینه شفاف" />
        <AssetRow label="آیکون نشانگر موس" k="cursor_icon" kind="image" hint="PNG با پس‌زمینه شفاف" />
        <div className="grid2">
          <Field label={t("مدت اوترو (ثانیه)")}><input type="number" min={3} max={15} step={0.5} value={b.outro_seconds} onChange={(e) => set({ outro_seconds: +e.target.value })} /></Field>
          <Field label={t("متن دکمه سابسکرایب")}><input value={b.subscribe_text} placeholder={t("سابسکرایب")} onChange={(e) => set({ subscribe_text: e.target.value })} /></Field>
        </div>
      </Card>

      <Card title={t("لوگو و اینترو")}>
        <AssetRow label="لوگو" k="logo" kind="image" />
        <AssetRow label="ویدیوی اینترو (اختیاری)" k="intro" kind="video" />
        <div className="grid2">
          <Toggle value={b.watermark} onChange={(v) => set({ watermark: v })} label={t("لوگو روی ویدیو")} />
          <Toggle value={b.use_intro} onChange={(v) => set({ use_intro: v })} label={t("اینترو در ابتدای ویدیو")} />
        </div>
      </Card>

      <Card title={t("رنگ‌ها و فونت")}>
        <div className="grid3">
          {[["bg", "پس‌زمینه"], ["primary", "رنگ اصلی (زرد)"], ["accent", "رنگ تأکید"], ["text", "متن"]].map(([k, l]) => (
            <Field key={k} label={t(l)}><input type="color" value={b.colors[k]} onChange={(e) => set({ colors: { [k]: e.target.value } })} /></Field>
          ))}
          <Field label={t("فونت تیترها")}>
            <Select value={`${b.title_font}|${b.title_weight}`} onChange={(v) => { const [f, w] = v.split("|"); set({ title_font: f, title_weight: w }); }} options={[
              { value: "Vazirmatn|Black", label: "Vazirmatn Black" }, { value: "Vazirmatn|ExtraBold", label: "Vazirmatn ExtraBold" },
              { value: "Vazirmatn|Bold", label: "Vazirmatn Bold" }, { value: "Lalezar|Regular", label: "Lalezar" },
            ]} />
          </Field>
        </div>
        <div className="brand-preview" style={{ background: b.colors.bg }}>
          <span className="pill-prev" style={{ background: b.colors.primary, fontFamily: b.title_font, fontWeight: b.title_weight === "Black" ? 900 : 800 }}>{t("نمونه تیتر")}</span>
          <span style={{ color: b.colors.text, fontFamily: "Vazirmatn", fontWeight: 900 }}>{t("نمونه زیرنویس با")} <i style={{ color: b.colors.primary, fontStyle: "normal" }}>{t("کلمه فعال")}</i></span>
        </div>
      </Card>
    </div>
  );
}
