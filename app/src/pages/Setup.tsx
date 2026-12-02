import { useEffect, useState } from "react";
import { post } from "../api";
import { fmtSize, num, t } from "../i18n";
import { useApp } from "../store";
import { Badge, Btn, Card, Steps } from "../ui";
import type { Job } from "../types";

const TIER: Record<string, { label: string; desc: string }> = {
  strong: { label: "قوی", desc: "همه بخش‌ها از جمله زیرنویس دقیق و مدل‌های هوش مصنوعی لوکال روی سیستم شما اجرا می‌شوند." },
  medium: { label: "متوسط", desc: "کات و زیرنویس لوکال اجرا می‌شود؛ برای ادیت هوشمند، مدل‌های سبک یا API پیشنهاد می‌شود." },
  weak: { label: "ضعیف", desc: "کات خودکار و رندر لوکال انجام می‌شود؛ برای زیرنویس و هوش مصنوعی استفاده از API پیشنهاد می‌شود." },
};

export default function Setup() {
  const { deps, refreshDeps, setSettings, go, waitJob, toast, jobs } = useApp();
  const [step, setStep] = useState(0);
  const [installing, setInstalling] = useState<string | null>(null);

  useEffect(() => {
    refreshDeps();
  }, [refreshDeps]);
  if (!deps) return <div className="page"><span className="spin big" /></div>;
  const hw = deps.hardware;
  const ff = deps.tools.find((x: any) => x.id === "ffmpeg");
  const rec = deps.whisper.find((m: any) => m.id === deps.recommended_whisper);
  const cuda = deps.tools.find((x: any) => x.id === "cuda-libs");
  const tier = TIER[hw.tier];

  async function install(id: string) {
    setInstalling(id);
    try {
      const j = await post<Job>(`/deps/${id}/install`);
      const r = await waitJob(j);
      if (r.status !== "done") toast(r.error || t("نصب انجام نشد"), "err");
      await refreshDeps();
    } finally {
      setInstalling(null);
    }
  }
  const prog = Object.values(jobs).find((j) => j.kind === "install" && j.status === "running");

  async function finish(useApi: boolean) {
    await setSettings({ first_run_done: true, transcription: useApi ? { engine: "api", api_provider: "groq" } : { engine: "local", local_model: rec?.installed ? rec.id : "" } });
    go(useApi ? "settings" : "home");
  }

  return (
    <div className="page narrow">
      <h1>{t("خوش آمدید! بیایید ویدیار را آماده کنیم")}</h1>
      <Steps steps={[t("بررسی سیستم"), t("ابزار اصلی"), t("مدل زیرنویس"), t("تمام")]} current={step} />

      {step === 0 && (
        <Card title={t("سیستم شما")} help={t("ویدیار سخت‌افزار شما را بررسی می‌کند تا بگوید کدام بخش‌ها روی کامپیوتر خودتان اجرا می‌شوند و کجا بهتر است از API استفاده کنید.")}>
          <div className="hw-grid">
            <div><span className="muted">{t("پردازنده")}</span><b>{hw.cpu || "—"}</b><small>{num(hw.cores)} {t("هسته")} / {num(hw.threads)} {t("رشته")}</small></div>
            <div><span className="muted">{t("رم")}</span><b>{num(hw.ram_gb)} {t("گیگابایت")}</b></div>
            <div><span className="muted">{t("کارت گرافیک")}</span><b>{hw.gpus[0]?.name || t("ندارد / شناسایی نشد")}</b><small>{hw.vram_gb ? `${num(hw.vram_gb)} GB VRAM` : ""}</small></div>
            <div><span className="muted">{t("فضای خالی")}</span><b>{num(hw.disk_free_gb)} {t("گیگابایت")}</b></div>
          </div>
          <div className={`tier ${hw.tier}`}>
            <b>{t("سطح سیستم")}: {t(tier.label)}</b>
            <p>{t(tier.desc)}</p>
          </div>
          <div className="row end"><Btn kind="primary" onClick={() => setStep(1)}>{t("ادامه")}</Btn></div>
        </Card>
      )}

      {step === 1 && (
        <Card title="FFmpeg" help={t("FFmpeg موتور اصلی پردازش ویدیو است و برای همه بخش‌ها لازم است. فقط یک بار دانلود می‌شود.")}>
          {ff?.installed ? (
            <p className="ok">✓ {t("FFmpeg نصب است")} <span className="muted">({ff.details?.version})</span></p>
          ) : (
            <>
              <p>{t("FFmpeg روی سیستم شما پیدا نشد. اجازه می‌دهید دانلود و نصب شود؟")}</p>
              <p className="muted">{t("حجم تقریبی")}: {fmtSize(ff?.size_mb || 140)}</p>
              {installing === "ffmpeg" && prog && <p className="muted">{prog.message}</p>}
              <Btn kind="primary" busy={installing === "ffmpeg"} onClick={() => install("ffmpeg")}>{t("دانلود و نصب")}</Btn>
            </>
          )}
          {cuda && !cuda.installed && (
            <div className="sub-card">
              <b>{cuda.name}</b> <Badge status="ok">{t("پیشنهادی برای کارت گرافیک شما")}</Badge>
              <p className="muted">{cuda.desc} — {fmtSize(cuda.size_mb)}</p>
              <Btn busy={installing === "cuda-libs"} onClick={() => install("cuda-libs")}>{t("دانلود")}</Btn>
            </div>
          )}
          <div className="row end gap">
            <Btn kind="ghost" onClick={() => setStep(0)}>{t("قبلی")}</Btn>
            <Btn kind="primary" disabled={!ff?.installed} onClick={() => setStep(2)}>{t("ادامه")}</Btn>
          </div>
        </Card>
      )}

      {step === 2 && (
        <Card title={t("مدل تبدیل گفتار به متن (برای کات دقیق و زیرنویس)")}>
          <p>{t("پیشنهاد ما برای سیستم شما")}:</p>
          <div className="model-row">
            <div>
              <b>{rec?.name}</b> <Badge status={rec?.rating.status}>{rec?.rating.note}</Badge>
              <p className="muted">{rec?.desc} — {fmtSize(rec?.size_mb || 0)}</p>
            </div>
            {rec?.installed ? <span className="ok">✓ {t("نصب است")}</span> : (
              <Btn kind={hw.tier === "weak" ? "" as any : "primary"} busy={installing === rec?.id} onClick={() => install(rec.id)}>{t("دانلود مدل")}</Btn>
            )}
          </div>
          {installing && prog && <p className="muted">{prog.message}</p>}
          <div className="sub-card">
            <b>{t("یا استفاده از API")}</b>
            <p className="muted">{t("اگر سیستم شما ضعیف است یا دقت بیشتر می‌خواهید، می‌توانید از سرویس‌های آنلاین (Groq، OpenAI، ElevenLabs، Deepgram، AssemblyAI) استفاده کنید. فقط کلید API لازم است.")}</p>
          </div>
          <div className="row end gap">
            <Btn kind="ghost" onClick={() => setStep(1)}>{t("قبلی")}</Btn>
            <Btn onClick={() => finish(true)}>{t("استفاده از API")}</Btn>
            <Btn kind="primary" onClick={() => setStep(3)}>{t("ادامه")}</Btn>
          </div>
        </Card>
      )}

      {step === 3 && (
        <Card title={t("همه‌چیز آماده است!")}>
          <p>{t("حالا یک پروژه جدید بسازید: ویدیو(ها) را بدهید و دکمه «ادیت خودکار» را بزنید.")}</p>
          <p className="muted">{t("هر زمان خواستید، مدل‌ها، کلیدهای API و کیت برند را از «تنظیمات» تغییر دهید. کنار هر بخش علامت ؟ راهنمای کوتاه دارد.")}</p>
          <div className="row end"><Btn kind="primary" onClick={() => finish(false)}>{t("شروع")}</Btn></div>
        </Card>
      )}
    </div>
  );
}
