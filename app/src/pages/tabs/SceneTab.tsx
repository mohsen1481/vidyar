import { useState } from "react";
import { FILTERS, api, engineUrl, pickFiles, post } from "../../api";
import { fmtTime, t } from "../../i18n";
import { useApp } from "../../store";
import { Btn, Card, Field, Help, More, Segmented, Select, Toggle } from "../../ui";
import type { TabProps } from "../Editor";

const uid = () => Math.random().toString(36).slice(2, 10);

/** Everything visual about the scene: layout of screen + presenter, zooms, on-screen text, b-roll, outro, music. */
export default function SceneTab({ p, update, player, time, busy, flush, reload }: TabProps) {
  const { toast, settings, go } = useApp();
  const [mark, setMark] = useState<number | null>(null);
  const [text, setText] = useState("");
  const face = p.sources.find((s) => s.role === "face" && s.id !== p.master);
  const L = p.layout;
  const brand = settings.brand;

  async function addAssets() {
    const paths = await pickFiles(FILTERS.media, true);
    if (!paths.length) return;
    await flush();
    await post(`/projects/${p.id}/assets`, { paths });
    reload();
  }

  const sc = p.screen || { style: "window", radius: 26, margin: 0.04, taskbar: "auto", taskbar_auto: null };
  const tbAuto = sc.taskbar_auto?.px || 0;
  const setSc = (patch: any) => update((q) => { q.screen = { ...sc, ...patch }; });
  const [prev, setPrev] = useState<string | null>(null);
  async function showPreview() {
    await flush();
    setPrev(engineUrl(`/projects/${p.id}/screen-preview?t=${time.toFixed(1)}&_=${Date.now()}`));
  }
  const motionTitle = (sc0: any) => sc0.data?.title || sc0.data?.text || sc0.data?.name || sc0.data?.label || (sc0.data?.items || sc0.data?.steps || []).map((x: any) => (typeof x === "string" ? x : x.text)).join("، ") || sc0.type;
  const SCENE: Record<string, string> = { title: "تیتر", words: "تایپوگرافی", keyword: "کلمه کلیدی", bullets: "لیست", checklist: "چک‌لیست", cards: "کارت‌ها", compare: "مقایسه", stat: "عدد", bars: "نمودار", flow: "مراحل", icon: "آیکون", timeline: "خط زمانی", quote: "نقل‌قول", tool: "معرفی ابزار", example: "نمونه از ویدیو" };
  const audioAssets = p.assets.filter((a) => a.kind === "audio" && !/bell|زنگ|ding|notif/i.test(a.name));
  const musicName = (p.music?.asset && p.assets.find((a) => a.id === p.music.asset)?.name) || audioAssets[0]?.name || (brand.music ? String(brand.music).split(/[\\/]/).pop() : "");
  async function pickMusic() {
    const paths = await pickFiles(FILTERS.audio, false);
    if (!paths.length) return;
    await flush();
    await post(`/projects/${p.id}/assets`, { paths, as_music: true });
    reload();
  }

  return (
    <>
      <Card title={t("ظاهر اسکرین")} help={t("اسکرین‌رکورد با گوشه‌های گرد و سایه روی پس‌زمینه برند نمایش داده می‌شود و نوار وظیفه ویندوز حذف می‌شود؛ حتی هنگام زوم.")}
        actions={<Btn className="small" kind="ghost" onClick={showPreview}>👁 {t("پیش‌نمایش")}</Btn>}>
        <Segmented value={sc.style} onChange={(v) => setSc({ style: v })} options={[{ value: "window", label: t("قاب گرد روی پس‌زمینه") }, { value: "full", label: t("تمام‌صفحه") }]} />
        <Field label={t("حذف نوار پایین (تسک‌بار)")}>
          <div className="row gap wrap">
            <Segmented value={sc.taskbar === "auto" ? "auto" : sc.taskbar === "off" ? "off" : "manual"} onChange={(v) => setSc({ taskbar: v === "manual" ? (tbAuto || 48) : v })}
              options={[{ value: "auto", label: t("خودکار") + (tbAuto ? ` (${tbAuto}px)` : sc.taskbar_auto ? ` (${t("پیدا نشد")})` : "") }, { value: "manual", label: t("دستی") }, { value: "off", label: t("خاموش") }]} />
            {typeof sc.taskbar === "number" && <input className="w-auto" type="number" min={0} max={160} value={sc.taskbar} onChange={(e) => setSc({ taskbar: +e.target.value })} />}
            <Btn className="small" kind="ghost" onClick={async () => { await flush(); await api(`/projects/${p.id}/taskbar`, { method: "POST", body: {} }); reload(); }}>↻ {t("تشخیص دوباره")}</Btn>
          </div>
        </Field>
        {prev && <img className="screen-prev" src={prev} onClick={() => setPrev(null)} />}
      </Card>

      {(p.motion || []).length > 0 && (
        <Card title={t("موشن گرافیک تمام‌صفحه")} help={t("در این بخش‌ها به‌جای تصویر، موشن گرافیکِ ساخته‌شده با کد نمایش داده می‌شود و صدای گوینده ادامه دارد. متن هر صحنه قابل ویرایش است؛ با «خروجی» دوباره ساخته می‌شود.")}>
          {p.motion.map((seg, si) => (
            <div key={seg.id} className="mg-seg">
              <div className="row gap">
                <input type="checkbox" checked={seg.enabled !== false} onChange={(e) => update((q) => { q.motion[si].enabled = e.target.checked; })} />
                <a onClick={() => player.current?.seek(seg.s)}>{fmtTime(seg.s)}–{fmtTime(seg.e)}</a>
                <span className="muted small grow">{seg.why}</span>
                <button className="x" onClick={() => update((q) => { q.motion.splice(si, 1); }, true)}>✕</button>
              </div>
              {seg.scenes.map((sc0, k) => (
                <div key={k} className="list-row sub">
                  <a onClick={() => player.current?.seek(sc0.ms)}>{fmtTime(sc0.ms)}</a>
                  <span className="tag">{t(SCENE[sc0.type] || sc0.type)}</span>
                  {["title", "text", "name", "label"].some((f) => f in (sc0.data || {})) ? (
                    <input dir="auto" value={sc0.data.title ?? sc0.data.text ?? sc0.data.name ?? sc0.data.label ?? ""} onChange={(e) => update((q) => {
                      const d = q.motion[si].scenes[k].data;
                      const f = ["title", "text", "name", "label"].find((x) => x in d)!;
                      d[f] = e.target.value;
                    })} />
                  ) : <span className="grow">{motionTitle(sc0)}</span>}
                </div>
              ))}
            </div>
          ))}
        </Card>
      )}

      {face && (
        <Card title={t("چیدمان صفحه و گوینده")} help={t("صورت گوینده با OpenCV دنبال می‌شود تا همیشه وسط قاب و کامل داخل آن بماند.")}>
          <Segmented value={L.mode} onChange={(v) => update((q) => { q.layout.mode = v; })} options={[
            { value: "pip", label: t("گوینده در گوشه") }, { value: "side", label: t("کنار هم") }, { value: "screen", label: t("فقط صفحه") }, { value: "face", label: t("فقط گوینده") },
          ]} />
          {L.mode === "pip" && (
            <div className="grid3">
              <Field label={t("شکل قاب")}>
                <Select value={L.pip.shape} onChange={(v) => update((q) => { q.layout.pip.shape = v; })} options={[
                  { value: "portrait", label: t("عمودی") }, { value: "rounded", label: t("افقی") }, { value: "circle", label: t("دایره") }, { value: "square", label: t("مربع") },
                ]} />
              </Field>
              <Field label={t("گوشه")}>
                <Select value={L.pip.corner} onChange={(v) => update((q) => { q.layout.pip.corner = v; })} options={[
                  { value: "bottom-right", label: t("پایین راست") }, { value: "bottom-left", label: t("پایین چپ") }, { value: "top-right", label: t("بالا راست") }, { value: "top-left", label: t("بالا چپ") },
                ]} />
              </Field>
              <Field label={t("اندازه")}><input type="range" min={0.12} max={0.4} step={0.01} value={L.pip.size} onChange={(e) => update((q) => { q.layout.pip.size = +e.target.value; })} /></Field>
            </div>
          )}
          <h4>{t("لحظه‌های گوینده تمام‌صفحه")} <Help text={t("مثلاً وقتی از روی متن ChatGPT می‌خوانید، به‌جای صفحه فقط گوینده دیده شود. ویدیو را روی صفحه‌ای که از رویش می‌خوانید نگه دارید و «مشابه این صفحه» را بزنید؛ همه لحظه‌های مشابه پیدا می‌شوند. تشخیص با هوش مصنوعی در تب «هوش مصنوعی» است.")} /></h4>
          <div className="row gap wrap">
            {mark === null
              ? <Btn className="small" onClick={() => setMark(time)}>⟦ {t("از اینجا")}</Btn>
              : <Btn className="small" kind="primary" onClick={() => {
                  const s = Math.min(mark, time), e = Math.max(mark, time);
                  if (e - s > 0.3) update((q) => { q.layout.face_ranges.push({ id: uid(), s, e }); q.layout.face_ranges.sort((a, b) => a.s - b.s); }, true);
                  setMark(null);
                }}>⟧ {t("تا اینجا")} ({fmtTime(mark)})</Btn>}
            <Btn className="small" busy={busy} onClick={async () => { await flush(); post(`/projects/${p.id}/script-detect`, { ref_time: player.current?.time() || time }).catch((e) => toast(e.message, "err")); }}>🎯 {t("مشابه این صفحه")}</Btn>
          </div>
          <div className="range-list">
            {L.face_ranges.map((r) => (
              <span key={r.id} className="chip">
                <a onClick={() => player.current?.seek(r.s)}>{fmtTime(r.s)}–{fmtTime(r.e)}</a>
                <button onClick={() => update((q) => { q.layout.face_ranges = q.layout.face_ranges.filter((x) => x.id !== r.id); })}>✕</button>
              </span>
            ))}
          </div>
        </Card>
      )}

      <Card title={t("زوم")} help={t("زوم خودکار جاهایی را که تایپ یا کلیک می‌کنید پیدا می‌کند (بدون هوش مصنوعی). برای زوم دستی، ویدیو را روی لحظه موردنظر نگه دارید.")}
        actions={<>
          <Btn className="small" busy={busy} onClick={async () => { await flush(); post(`/projects/${p.id}/autozoom`, {}).catch((e) => toast(e.message, "err")); }}>✨ {t("خودکار")}</Btn>
          <Btn className="small" onClick={() => update((q) => { q.zooms.push({ id: uid(), s: time, e: time + 4, x: 0.5, y: 0.5, z: 1.6, enabled: true }); }, true)}>＋ {t("اینجا")}</Btn>
        </>}>
        {p.zooms.length === 0 ? <p className="muted small">{t("زومی ندارید.")}</p> : (
          <div className="list">
            {p.zooms.map((z, i) => (
              <div key={z.id} className="list-row">
                <input type="checkbox" checked={z.enabled !== false} onChange={(e) => update((q) => { q.zooms[i].enabled = e.target.checked; })} />
                <a onClick={() => player.current?.seek(z.s)}>{fmtTime(z.s)}</a>
                <label className="mini">× <input type="number" step={0.1} min={1.1} max={3} value={z.z} onChange={(e) => update((q) => { q.zooms[i].z = +e.target.value; })} /></label>
                <label className="mini">↔ <input type="range" min={0} max={1} step={0.01} value={z.x} onChange={(e) => update((q) => { q.zooms[i].x = +e.target.value; })} /></label>
                <label className="mini">↕ <input type="range" min={0} max={1} step={0.01} value={z.y} onChange={(e) => update((q) => { q.zooms[i].y = +e.target.value; })} /></label>
                <label className="mini">{t("ثانیه")} <input type="number" step={0.5} value={+(z.e - z.s).toFixed(1)} onChange={(e) => update((q) => { q.zooms[i].e = q.zooms[i].s + Math.max(0.8, +e.target.value); })} /></label>
                <button className="x" onClick={() => update((q) => { q.zooms.splice(i, 1); })}>✕</button>
              </div>
            ))}
          </div>
        )}
      </Card>

      <Card title={t("متن، نکته‌ها و نمونه‌ها")} help={t("تیتر، نوار معرفی، نکته‌های برجسته (که کارگردان هوشمند می‌سازد) و نمونه‌های اینترو. فارسی با فونت وزیرمتن درست نوشته می‌شود.")}>
        <div className="row gap">
          <input dir="auto" value={text} onChange={(e) => setText(e.target.value)} placeholder={t("متن…")} />
          <Btn className="small" disabled={!text} onClick={() => { update((q) => { q.overlays.push({ id: uid(), type: "text", s: time, e: time + 4, text, x: 0.5, y: 0.12, enabled: true }); }, true); setText(""); }}>{t("تیتر")}</Btn>
          <Btn className="small" disabled={!text} onClick={() => { update((q) => { q.overlays.push({ id: uid(), type: "lower_third", s: time, e: time + 5, text, x: 0.5, y: 0.84, enabled: true }); }, true); setText(""); }}>{t("نوار پایین")}</Btn>
          <Btn className="small" disabled={!text} onClick={() => { update((q) => { const n = q.overlays.filter((o: any) => o.type === "callout").length; q.overlays.push({ id: uid(), type: "callout", s: time, e: time + 2.4, text, x: n % 2 ? 0.22 : 0.8, y: [0.3, 0.68, 0.5][n % 3], style: ["pill", "box", "outline", "marker", "tag"][n % 5], enabled: true }); }, true); setText(""); }}>{t("کلمه کنار گوینده")}</Btn>
        </div>
        <div className="list">
          {p.overlays.filter((o) => o.type === "clip").map((o) => {
            const i = p.overlays.indexOf(o);
            return (
              <div key={o.id} className="list-row">
                <input type="checkbox" checked={o.enabled !== false} onChange={(e) => update((q) => { q.overlays[i].enabled = e.target.checked; })} />
                <a onClick={() => player.current?.seek(o.s)}>{fmtTime(o.s)}</a>
                <span className="tag">{t("نمونه در اینترو")}</span>
                <input dir="auto" value={o.label || ""} onChange={(e) => update((q) => { q.overlays[i].label = e.target.value; })} />
                <a className="small nowrap" onClick={() => player.current?.seek(o.source_s || 0)}>{t("از")} {fmtTime(o.source_s || 0)}</a>
                <button className="x" onClick={() => update((q) => { q.overlays.splice(i, 1); })}>✕</button>
              </div>
            );
          })}
          {p.overlays.filter((o) => o.text !== undefined).map((o) => {
            const i = p.overlays.indexOf(o);
            return (
              <div key={o.id} className="list-row">
                <input type="checkbox" checked={o.enabled !== false} onChange={(e) => update((q) => { q.overlays[i].enabled = e.target.checked; })} />
                <a onClick={() => player.current?.seek(o.s)}>{fmtTime(o.s)}</a>
                {o.type === "keyword" && <span className="tag">{t("نکته")}</span>}
                {o.type === "callout" && <span className="tag">{t("کلمه اینترو")}</span>}
                {o.type === "callout" && (
                  <select className="mini" value={o.style || "pill"} onChange={(e) => update((q) => { q.overlays[i].style = e.target.value; })}>
                    {[["pill", "پیل زرد"], ["box", "کارت سفید"], ["outline", "قاب خطی"], ["marker", "ماژیک"], ["tag", "برچسب قرمز"]].map(([v, l]) => <option key={v} value={v}>{t(l)}</option>)}
                  </select>
                )}
                <input dir="auto" value={o.text} onChange={(e) => update((q) => { q.overlays[i].text = e.target.value; })} />
                <label className="mini">{t("ثانیه")} <input type="number" step={0.5} value={+(o.e - o.s).toFixed(1)} onChange={(e) => update((q) => { q.overlays[i].e = q.overlays[i].s + Math.max(0.5, +e.target.value); })} /></label>
                <button className="x" onClick={() => update((q) => { q.overlays.splice(i, 1); })}>✕</button>
              </div>
            );
          })}
        </div>
      </Card>

      <Card title={t("عکس و ویدیوی کمکی")} actions={<Btn className="small" onClick={addAssets}>＋ {t("افزودن فایل")}</Btn>}>
        {p.assets.filter((a) => a.kind !== "audio").length === 0 && <p className="muted small">{t("فایلی اضافه نشده است.")}</p>}
        <div className="list">
          {p.assets.filter((a) => a.kind === "image" || a.kind === "video").map((a) => (
            <div key={a.id} className="list-row">
              <span className="tag">{a.kind === "image" ? t("عکس") : t("ویدیو")}</span>
              <span className="grow">{a.name}</span>
              <Btn className="small" onClick={() => update((q) => { q.overlays.push({ id: uid(), type: a.kind as any, s: time, e: time + (a.kind === "video" ? 5 : 4), asset: a.id, fullscreen: a.kind === "video", w: 0.35, x: 0.5, y: 0.5, enabled: true }); }, true)}>＋ {t("در این لحظه")}</Btn>
            </div>
          ))}
          {p.overlays.filter((o) => o.asset).map((o) => {
            const i = p.overlays.indexOf(o);
            return (
              <div key={o.id} className="list-row sub">
                <a onClick={() => player.current?.seek(o.s)}>{fmtTime(o.s)}</a>
                <span className="grow">{p.assets.find((a) => a.id === o.asset)?.name}</span>
                <label className="mini"><input type="checkbox" checked={!!o.fullscreen} onChange={(e) => update((q) => { q.overlays[i].fullscreen = e.target.checked; })} /> {t("تمام‌صفحه")}</label>
                <button className="x" onClick={() => update((q) => { q.overlays.splice(i, 1); })}>✕</button>
              </div>
            );
          })}
        </div>
      </Card>

      <Card title={t("موسیقی، اوترو و برند")} help={t("فایل‌ها (موزیک، صدای زنگوله، آیکون‌ها، لوگو) یک بار در «کیت برند» تعریف می‌شوند.")}
        actions={<Btn className="small" kind="ghost" onClick={() => go("brand")}>🎨 {t("کیت برند")}</Btn>}>
        <div className="row">
          <Toggle value={p.music?.enabled !== false} onChange={(v) => update((q) => { q.music = { ...q.music, enabled: v }; })} label={`${t("موزیک پس‌زمینه خیلی آرام")}: ${musicName || t("انتخاب نشده")}`} />
          <Btn className="small" kind="ghost" onClick={pickMusic}>🎵 {t("انتخاب موزیک")}</Btn>
        </div>
        <Toggle value={p.brand.outro !== false} onChange={(v) => update((q) => { q.brand.outro = v; })} label={t("اوترو: گوینده تمام‌صفحه + لایک، سابسکرایب و زنگوله")} />
        <Toggle value={!!p.brand.watermark} onChange={(v) => update((q) => { q.brand.watermark = v; })} label={`${t("لوگو روی ویدیو")}${brand.logo ? "" : " (" + t("انتخاب نشده") + ")"}`} />
        {brand.intro && <Toggle value={!!p.brand.use_intro} onChange={(v) => update((q) => { q.brand.use_intro = v; })} label={t("اینترو")} />}
        <More title={t("صدا")}>
          <Field label={t("حذف نویز (afftdn)")}>
            <Segmented value={p.audio.denoise || "normal"} onChange={(v) => update((q) => { q.audio.denoise = v; })} options={[
              { value: "off", label: t("خاموش") }, { value: "light", label: t("کم") }, { value: "normal", label: t("معمولی") }, { value: "strong", label: t("زیاد") },
            ]} />
          </Field>
          <Field label={t("موسیقی چند دسی‌بل آرام‌تر از صدا؟")}>
            <input type="range" min={14} max={34} step={1} value={p.audio.music_gap_lu ?? 24} onChange={(e) => update((q) => { q.audio.music_gap_lu = +e.target.value; })} />
          </Field>
          {audioAssets.length > 1 && (
            <Field label={t("موزیک مخصوص این پروژه")}>
              <select value={p.music?.asset || ""} onChange={(e) => update((q) => { q.music = { ...q.music, asset: e.target.value }; })}>
                <option value="">{t("موزیک کیت برند")}</option>
                {p.assets.filter((a) => a.kind === "audio").map((a) => <option key={a.id} value={a.id}>{a.name}</option>)}
              </select>
            </Field>
          )}
        </More>
      </Card>
    </>
  );
}
