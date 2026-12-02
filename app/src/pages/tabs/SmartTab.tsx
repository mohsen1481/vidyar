import { useEffect, useState } from "react";
import { FILTERS, get, pickFiles, post } from "../../api";
import { fmtTime, num, t } from "../../i18n";
import { useApp } from "../../store";
import { Btn, Card, Field, Toggle } from "../../ui";
import type { Job } from "../../types";
import type { TabProps } from "../Editor";

const uid = () => Math.random().toString(36).slice(2, 10);

export default function SmartTab({ p, update, player, time, busy, flush, reload }: TabProps) {
  const { toast, settings, waitJob } = useApp();
  const [instr, setInstr] = useState("");
  const [vision, setVision] = useState(true);
  const [est, setEst] = useState<any>(null);
  const [last, setLast] = useState<any>(null);
  const [styles, setStyles] = useState<any[]>([]);
  const [text, setText] = useState("");
  const provider = settings?.llm?.provider;

  useEffect(() => {
    get("/styles").then(setStyles);
    if (p.transcript) post("/estimate", { kind: "llm", project_id: p.id }).then(setEst).catch(() => {});
  }, [p.id]);

  async function aiEdit() {
    await flush();
    try {
      const j = await post<Job>(`/projects/${p.id}/ai-edit`, { instructions: instr, vision });
      const r = await waitJob(j);
      if (r.status === "done") {
        setLast(r.result);
        toast(t("{n} پیشنهاد اعمال شد", { n: num(r.result.applied) }), "ok");
      }
    } catch (e: any) {
      toast(e.message, "err");
    }
  }

  async function addAssets() {
    const paths = await pickFiles(FILTERS.media, true);
    if (!paths.length) return;
    await flush();
    await post(`/projects/${p.id}/assets`, { paths });
    reload();
  }

  const insertAsset = (a: any) => {
    const kind = a.kind === "video" ? "video" : "image";
    update((q) => { q.overlays.push({ id: uid(), type: kind, s: time, e: time + (kind === "video" ? 5 : 4), asset: a.id, fullscreen: kind === "video", w: 0.35, x: 0.5, y: 0.5, enabled: true }); }, true);
  };

  const yt = p.youtube;
  const copy = (s: string) => navigator.clipboard.writeText(s).then(() => toast(t("کپی شد"), "ok"));

  return (
    <>
      <Card title={t("ادیت هوشمند با هوش مصنوعی")} help={t("مدل هوش مصنوعی متن (و چند فریم از) ویدیو را می‌بیند و زوم، متن روی تصویر، تصویر گوینده و جای فایل‌های کمکی را پیشنهاد و اعمال می‌کند. همه پیشنهادها بعداً قابل حذف هستند.")}>
        <p className="muted small">
          {t("مدل فعلی")}: <b>{provider}</b> {settings?.llm?.model && `· ${settings.llm.model}`}
          {est && est.usd > 0 && <> · {t("هزینه تقریبی")}: ${est.usd}</>}
          {est && est.usd === 0 && <> · {t("رایگان (لوکال)")}</>}
        </p>
        <Field label={t("دستور شما (اختیاری)")}>
          <textarea rows={3} value={instr} onChange={(e) => setInstr(e.target.value)} placeholder={t("مثلاً: روی بخش‌هایی که تنظیمات را نشان می‌دهم زوم کن و تیتر هر بخش را بالای صفحه بنویس")} />
        </Field>
        <Toggle value={vision} onChange={setVision} label={t("مدل تصویر ویدیو را هم ببیند (نیاز به مدل بینایی)")} />
        <div className="row end"><Btn kind="primary" busy={busy} disabled={!p.transcript} onClick={aiEdit}>🤖 {t("پیشنهاد و اعمال ادیت")}</Btn></div>
        {last?.summary && <p className="note">{last.summary}</p>}
      </Card>

      <Card title={t("زوم")} help={t("زوم خودکار جاهایی از صفحه که تایپ یا کلیک می‌کنید را پیدا می‌کند. می‌توانید زوم دستی هم اضافه کنید: ویدیو را روی جای مورد نظر نگه دارید و دکمه را بزنید.")}
        actions={<>
          <Btn className="small" busy={busy} onClick={async () => { await flush(); post(`/projects/${p.id}/autozoom`, {}).catch((e) => toast(e.message, "err")); }}>✨ {t("زوم خودکار")}</Btn>
          <Btn className="small" onClick={() => update((q) => { q.zooms.push({ id: uid(), s: time, e: time + 4, x: 0.5, y: 0.5, z: 1.6, enabled: true }); }, true)}>＋ {t("زوم در اینجا")}</Btn>
        </>}
      >
        <div className="list">
          {p.zooms.length === 0 && <p className="muted small">{t("هنوز زومی اضافه نشده است.")}</p>}
          {p.zooms.map((z, i) => (
            <div key={z.id} className="list-row">
              <input type="checkbox" checked={z.enabled !== false} onChange={(e) => update((q) => { q.zooms[i].enabled = e.target.checked; })} />
              <a onClick={() => player.current?.seek(z.s)}>{fmtTime(z.s)}–{fmtTime(z.e)}</a>
              <label className="mini">{t("مقدار")} <input type="number" step={0.1} min={1.1} max={3} value={z.z} onChange={(e) => update((q) => { q.zooms[i].z = +e.target.value; })} /></label>
              <label className="mini">X <input type="range" min={0} max={1} step={0.01} value={z.x} onChange={(e) => update((q) => { q.zooms[i].x = +e.target.value; })} /></label>
              <label className="mini">Y <input type="range" min={0} max={1} step={0.01} value={z.y} onChange={(e) => update((q) => { q.zooms[i].y = +e.target.value; })} /></label>
              <label className="mini">{t("مدت")} <input type="number" step={0.5} value={+(z.e - z.s).toFixed(1)} onChange={(e) => update((q) => { q.zooms[i].e = q.zooms[i].s + Math.max(0.8, +e.target.value); })} /></label>
              {z.auto && <small className="muted">{t("خودکار")}</small>}
              {z.ai && <small className="muted">AI</small>}
              <button className="x" onClick={() => update((q) => { q.zooms.splice(i, 1); })}>✕</button>
            </div>
          ))}
        </div>
      </Card>

      <Card title={t("متن روی تصویر")} help={t("تیتر، زیرنویس معرفی (lower third) یا نکته کوتاه. فارسی با فونت برند و چیدمان درست راست‌به‌چپ نمایش داده می‌شود.")}>
        <div className="row gap">
          <input dir="auto" value={text} onChange={(e) => setText(e.target.value)} placeholder={t("متن…")} />
          <Btn className="small" disabled={!text} onClick={() => { update((q) => { q.overlays.push({ id: uid(), type: "text", s: time, e: time + 4, text, x: 0.5, y: 0.12, enabled: true }); }, true); setText(""); }}>{t("تیتر بالا")}</Btn>
          <Btn className="small" disabled={!text} onClick={() => { update((q) => { q.overlays.push({ id: uid(), type: "lower_third", s: time, e: time + 5, text, x: 0.5, y: 0.84, enabled: true }); }, true); setText(""); }}>{t("نوار پایین")}</Btn>
        </div>
        <div className="list">
          {p.overlays.map((o, i) => (
            <div key={o.id} className="list-row">
              <input type="checkbox" checked={o.enabled !== false} onChange={(e) => update((q) => { q.overlays[i].enabled = e.target.checked; })} />
              <a onClick={() => player.current?.seek(o.s)}>{fmtTime(o.s)}</a>
              <span className="tag">{o.type === "text" ? t("تیتر") : o.type === "lower_third" ? t("نوار پایین") : o.type === "image" ? t("تصویر") : t("ویدیو")}</span>
              {o.text !== undefined ? (
                <input dir="auto" value={o.text} onChange={(e) => update((q) => { q.overlays[i].text = e.target.value; })} />
              ) : (
                <span className="grow">{p.assets.find((a) => a.id === o.asset)?.name}</span>
              )}
              <label className="mini">{t("مدت")} <input type="number" step={0.5} value={+(o.e - o.s).toFixed(1)} onChange={(e) => update((q) => { q.overlays[i].e = q.overlays[i].s + Math.max(0.5, +e.target.value); })} /></label>
              {(o.type === "image" || o.type === "video") && (
                <label className="mini"><input type="checkbox" checked={!!o.fullscreen} onChange={(e) => update((q) => { q.overlays[i].fullscreen = e.target.checked; })} /> {t("تمام‌صفحه")}</label>
              )}
              <button className="x" onClick={() => update((q) => { q.overlays.splice(i, 1); })}>✕</button>
            </div>
          ))}
        </div>
      </Card>

      <Card title={t("فایل‌های کمکی و موسیقی")} actions={<Btn className="small" onClick={addAssets}>＋ {t("افزودن")}</Btn>}
        help={t("عکس یا ویدیو را در لحظه فعلی پخش‌کننده اضافه کنید. موسیقی پس‌زمینه خیلی آرام زیر صدا پخش می‌شود و هنگام صحبت خودکار کم می‌شود.")}>
        <div className="list">
          {p.assets.map((a) => (
            <div key={a.id} className="list-row">
              <span className="tag">{a.kind}</span>
              <span className="grow">{a.name}</span>
              {(a.kind === "image" || a.kind === "video") && <Btn className="small" onClick={() => insertAsset(a)}>＋ {t("در لحظه فعلی")}</Btn>}
              {a.kind === "audio" && (
                <Btn className="small" kind={p.music.asset === a.id ? "primary" : undefined} onClick={() => update((q) => { q.music.asset = q.music.asset === a.id ? "" : a.id; })}>
                  🎵 {p.music.asset === a.id ? t("موسیقی انتخاب‌شده") : t("موسیقی پس‌زمینه")}
                </Btn>
              )}
            </div>
          ))}
        </div>
        {p.music.asset && (
          <div className="grid2">
            <Field label={t("بلندی موسیقی (dB)")}>
              <input type="range" min={-40} max={-12} step={1} value={p.music.volume_db} onChange={(e) => update((q) => { q.music.volume_db = +e.target.value; })} />
            </Field>
            <Toggle value={p.music.duck} onChange={(v) => update((q) => { q.music.duck = v; })} label={t("کم شدن خودکار هنگام صحبت")} />
          </div>
        )}
      </Card>

      <Card title={t("قالب سبک ادیت")} help={t("قالب‌هایی که از ویدیوهای نمونه ساخته‌اید (بخش «سبک ادیت») را اینجا اعمال کنید: شدت کات، زیرنویس، چیدمان و …")}>
        {styles.length === 0 ? <p className="muted small">{t("هنوز قالبی ندارید.")}</p> : (
          <div className="row gap wrap">
            {styles.map((s) => (
              <Btn key={s.id} className="small" kind={p.style_template?.id === s.id ? "primary" : undefined}
                onClick={async () => { await flush(); await post(`/projects/${p.id}/style/${s.id}/apply`); reload(); toast(t("قالب اعمال شد"), "ok"); }}>{s.name}</Btn>
            ))}
          </div>
        )}
      </Card>

      <Card title={t("فصل‌ها، عنوان و توضیحات یوتیوب")} help={t("از روی متن ویدیوی نهایی، فصل‌ها با زمان دقیق، چند عنوان پیشنهادی، توضیحات و تگ ساخته می‌شود.")}
        actions={<>
          <Btn className="small" busy={busy} disabled={!p.transcript} onClick={async () => { await flush(); post(`/projects/${p.id}/youtube`, { use_ai: true }).catch((e) => toast(e.message, "err")); }}>🤖 {t("ساخت با هوش مصنوعی")}</Btn>
          <Btn className="small" kind="ghost" disabled={!p.transcript} onClick={async () => { await flush(); post(`/projects/${p.id}/youtube`, { use_ai: false }); }}>{t("فقط فصل‌ها (بدون AI)")}</Btn>
        </>}>
        {yt && (
          <div className="yt">
            <h4>{t("فصل‌ها")} <button className="x" onClick={() => copy(yt.chapters_text)}>📋</button></h4>
            <pre dir="auto">{yt.chapters_text}</pre>
            {yt.titles?.length > 0 && (<><h4>{t("عنوان‌ها")}</h4>{yt.titles.map((x: string) => <div key={x} className="yt-line" onClick={() => copy(x)}>{x}</div>)}</>)}
            {yt.description && (<><h4>{t("توضیحات")} <button className="x" onClick={() => copy(yt.description)}>📋</button></h4><pre dir="auto">{yt.description}</pre></>)}
            {yt.tags?.length > 0 && (<><h4>{t("تگ‌ها")} <button className="x" onClick={() => copy(yt.tags.join(", "))}>📋</button></h4><p dir="auto">{yt.tags.join("، ")}</p></>)}
          </div>
        )}
      </Card>
    </>
  );
}
