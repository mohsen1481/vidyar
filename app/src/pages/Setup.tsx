import { useEffect, useState } from "react";
import { num, t } from "../i18n";
import { useApp } from "../store";
import { Btn, Card, Steps } from "../ui";
import AiSettings from "../components/AiSettings";
import { Tools } from "./Settings";

const TIER: Record<string, { label: string; desc: string }> = {
  strong: { label: "قوی", desc: "همه بخش‌ها روی سیستم شما اجرا می‌شوند؛ می‌توانید مدل‌های هوش مصنوعی لوکال هم استفاده کنید." },
  medium: { label: "متوسط", desc: "ادیت، زیرنویس و رندر روی سیستم شما اجرا می‌شود؛ برای هوش مصنوعی، سرویس آنلاین (مثل Gemini) پیشنهاد می‌شود." },
  weak: { label: "ضعیف", desc: "ادیت و رندر اجرا می‌شود ولی کندتر؛ برای متن‌نویسی و هوش مصنوعی، سرویس آنلاین پیشنهاد می‌شود." },
};

export default function Setup() {
  const { deps, refreshDeps, setSettings, go } = useApp();
  const [step, setStep] = useState(0);
  useEffect(() => { refreshDeps(); }, [refreshDeps]);
  if (!deps) return <div className="page"><span className="spin big" /></div>;
  const hw = deps.hardware;
  const finish = async () => { await setSettings({ first_run_done: true }); go("home"); };

  return (
    <div className="page narrow">
      <h1>{t("خوش آمدید! بیایید ویدیار را آماده کنیم")}</h1>
      <Steps steps={[t("سیستم"), t("ابزارها"), t("هوش مصنوعی (اختیاری)")]} current={step} />
      {step === 0 && (
        <Card title={t("سیستم شما")}>
          <div className="hw-grid">
            <div><span className="muted">{t("پردازنده")}</span><b>{hw.cpu || "—"}</b><small>{num(hw.threads)} {t("رشته")}</small></div>
            <div><span className="muted">{t("رم")}</span><b>{num(hw.ram_gb)} GB</b></div>
            <div><span className="muted">{t("کارت گرافیک")}</span><b>{hw.gpus[0]?.name || t("ندارد")}</b><small>{hw.vram_gb ? `${num(hw.vram_gb)} GB` : ""}</small></div>
            <div><span className="muted">{t("فضای خالی")}</span><b>{num(hw.disk_free_gb)} GB</b></div>
          </div>
          <div className={`tier ${hw.tier}`}><b>{t("سطح سیستم")}: {t(TIER[hw.tier].label)}</b><p>{t(TIER[hw.tier].desc)}</p></div>
          <div className="row end"><Btn kind="primary" onClick={() => setStep(1)}>{t("ادامه")}</Btn></div>
        </Card>
      )}
      {step === 1 && (
        <>
          <Tools />
          <div className="row end gap">
            <Btn kind="ghost" onClick={() => setStep(0)}>{t("قبلی")}</Btn>
            <Btn kind="primary" disabled={!deps.ready} onClick={() => setStep(2)}>{deps.ready ? t("ادامه") : t("اول موارد لازم را نصب کنید")}</Btn>
          </div>
        </>
      )}
      {step === 2 && (
        <>
          <p className="muted">{t("برای ادیت هوشمند و بررسی کیفیت (گوش دادن به کات‌ها) یک هوش مصنوعی وصل کنید؛ می‌توانید بعداً هم از «تنظیمات» این کار را انجام دهید.")}</p>
          <AiSettings />
          <div className="row end gap">
            <Btn kind="ghost" onClick={finish}>{t("بعداً")}</Btn>
            <Btn kind="primary" onClick={finish}>{t("شروع")}</Btn>
          </div>
        </>
      )}
    </div>
  );
}
