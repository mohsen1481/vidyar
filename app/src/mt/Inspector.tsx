// Properties of the selected timeline item, or the whole edit when nothing is selected.
import { useState } from "react";
import { pickFiles, FILTERS, post, thumbUrl, mediaUrl } from "../api";
import { timeStore } from "./timeStore";
import { Field, Toggle } from "../ui";
import { Sel, TrackKey } from "./Timeline";
import { BgSpec, CARD_COLORS, Item, MtView, Plan, REASON, bgCss, fmt } from "./tl";

interface Props {
  view: MtView; plan: Plan; sel: Sel | null; pid: string; onView: (v: MtView) => void;
  onItem: (track: TrackKey, item: Item, commit: boolean) => void;
  onDelete: (track: TrackKey, id: string) => void;
  onPlan: (patch: Partial<Plan>, commit: boolean) => void;
  onSeek: (s: number) => void;
  pickZoom: boolean; setPickZoom: (v: boolean) => void;
}

const TRACK_NAME: Record<string, string> = {
  cuts: "کات", protect: "پخش نمونه (بدون کات)", zooms: "زوم", chapters: "فصل", cards: "کارت ستون راست", tcards: "کارت کناری (حالت توضیح)",
  talk: "صورت تمام‌صفحه (توضیح)", broll: "بی‌رول اینترو", inserts: "درج ویدیوی موشن‌گرافیک", media: "عکس / ویدیوی نمایشی", mg_segs: "موشن‌گرافیک تمام‌صفحه",
};
const SCENE_TYPES: Record<string, string> = { title: "تیتر", words: "تایپوگرافی", keyword: "کلمه کلیدی", bullets: "لیست", checklist: "چک‌لیست",
  cards: "کارت‌ها", compare: "مقایسه", stat: "عدد", bars: "نمودار", flow: "مراحل", timeline: "خط زمانی", icon: "آیکون", quote: "نقل‌قول", tool: "معرفی ابزار" };
const sceneText = (d: any) => d.title ?? d.text ?? d.name ?? d.value ?? ((d.phrases || d.items || d.steps || []).map((x: any) => (typeof x === "string" ? x : x.text || x.title)).join(" | "));
function setSceneText(type: string, d: any, v: string) {
  const parts = v.split("|").map((x) => x.trim()).filter(Boolean);
  if (type === "title" || type === "bullets" && false) return { ...d, title: v };
  if (type === "keyword" || type === "quote") return { ...d, text: v };
  if (type === "tool") return { ...d, name: v };
  if (type === "stat") return { ...d, value: v };
  if (type === "icon") return { ...d, label: v };
  if (type === "words") return { ...d, phrases: parts };
  if (type === "flow") return { ...d, steps: parts };
  if (type === "cards") return { ...d, items: parts.map((x, i) => ({ ...(d.items?.[i] || {}), title: x })) };
  if (type === "bars") return { ...d, items: parts.map((x, i) => ({ ...(d.items?.[i] || { value: 1 }), label: x })) };
  return { ...d, items: parts };
}

function Num({ label, value, step = 0.05, onChange, min, max }: { label: string; value: number; step?: number; onChange: (v: number) => void; min?: number; max?: number }) {
  return (
    <Field label={label} inline>
      <input type="number" dir="ltr" step={step} min={min} max={max} value={Number.isFinite(value) ? +(+value).toFixed(3) : 0} onChange={(e) => onChange(parseFloat(e.target.value))} />
    </Field>
  );
}

export default function Inspector(p: Props) {
  const { plan, sel } = p;
  if (sel && sel.track === "sync") {
    const c = (plan.sync_check || []).find((x) => `${x.s}` === sel.id);
    if (!c) return <div className="insp"><p className="muted">بخش پیدا نشد.</p></div>;
    const fixes = plan.sync_fix || [];
    const user = fixes.find((f) => f.by === "user" && f.s <= c.s + 0.01 && c.e <= f.e + 0.01);
    const cur = user ? user.d : c.fixed ? c.d : c.exp;
    const setD = (d: number | null) => {
      const rest = fixes.filter((f) => !(f.by === "user" && f.s <= c.s + 0.01 && c.e <= f.e + 0.01));
      p.onPlan({ sync_fix: d === null ? rest : [...rest, { id: Math.random().toString(16).slice(2, 10), s: c.s, e: c.e, d: +d.toFixed(4), by: "user" }] }, true);
    };
    return (
      <div className="insp">
        <div className="insp-h"><b>سینک این تکه</b><span className="muted small" dir="ltr">{fmt(c.s)} → {fmt(c.e)}</span><div className="grow" />
          <button className="btn small ghost" onClick={() => p.onSeek(c.s)}>⏵ پخش</button></div>
        <p className="small">اطمینان اندازه‌گیری: <b className={c.ok ? "ok" : "warn"}>{Math.min(100, Math.round(c.corr * 100))}٪</b>{c.fixed && " · خودکار اصلاح شد"}{user && " · تنظیم دستی"}</p>
        <p className="muted small" dir="ltr">measured {c.d.toFixed(3)}s · map {c.exp.toFixed(3)}s · now {cur.toFixed(3)}s</p>
        <p className="muted small">اگر لب و صدا در این تکه هماهنگ نیست، تصویر دوربین را جابه‌جا کنید (منفی = تصویر زودتر):</p>
        <div className="row gap" dir="ltr">
          {[-0.1, -0.04, -0.01, 0.01, 0.04, 0.1].map((x) => <button key={x} className="btn small" onClick={() => setD(cur + x)}>{x > 0 ? "+" : ""}{Math.round(x * 1000)}ms</button>)}
        </div>
        <Num label="فاصله‌ی دوربین (ثانیه)" step={0.005} value={cur} onChange={(v) => setD(v)} />
        {user && <button className="btn small ghost" onClick={() => setD(null)}>برگشت به سینک خودکار</button>}
      </div>
    );
  }
  if (sel && sel.track === "clip") {
    const [kind, a, b] = sel.id.split("|");
    return (
      <div className="insp">
        <div className="insp-h"><b>{kind === "mg" ? "ویدیوی درج‌شده" : "کلیپ"}</b>
          {kind !== "mg" && <span className="muted small" dir="ltr">{fmt(+a)} → {fmt(+b)} ({(+b - +a).toFixed(2)}s)</span>}
          <div className="grow" />
          {kind !== "mg" && <button className="btn small ghost" onClick={() => p.onSeek(+a)}>⏵ پخش</button>}
          <button className="btn small danger" onClick={() => p.onDelete("clip", sel.id)}>حذف و چسباندن (Delete)</button>
        </div>
        {kind !== "mg" && <p className="quote" dir="auto">«{p.view.words.filter((w) => w.s >= +a - 0.02 && w.e <= +b + 0.02).map((w) => w.w).join(" ") || "—"}»</p>}
        <p className="muted small">با ابزار برش (C) روی کلیپ کلیک کنید تا دو تکه شود؛ تکه‌ی اضافه را انتخاب کنید و Delete بزنید تا حذف و بقیه به هم چسبانده شود. Ctrl+K در جای نشانگر برش می‌زند.</p>
      </div>
    );
  }
  if (sel && sel.track !== "plan" && sel.track !== "outro") {
    const list: Item[] = sel.track === "inserts" ? plan.inserts.map((x) => ({ ...x, s: x.at, e: x.at })) : (plan as any)[sel.track] || [];
    const it = list.find((x) => x.id === sel.id);
    if (!it) return <div className="insp"><p className="muted">آیتم پیدا نشد.</p></div>;
    const set = (patch: Partial<Item>, commit = true) => {
      const n = { ...it, ...patch, by: "user" } as Item;
      if (sel.track === "inserts") { p.onItem("inserts", { id: it.id, at: n.s, by: "user" } as any, commit); return; }
      p.onItem(sel.track, n, commit);
    };
    return (
      <div className="insp">
        <div className="insp-h">
          <b>{TRACK_NAME[sel.track] || sel.track}</b>
          <span className="muted small" dir="ltr">{fmt(it.s)}{sel.track !== "inserts" && ` → ${fmt(it.e)} (${(it.e - it.s).toFixed(2)}s)`}</span>
          <div className="grow" />
          <button className="btn small ghost" onClick={() => p.onSeek(it.s)}>⏵ پخش از اینجا</button>
          <button className="btn small danger" onClick={() => p.onDelete(sel.track, it.id)}>حذف</button>
        </div>
        <div className="insp-grid">
          <Num label="شروع (ثانیه)" value={it.s} onChange={(v) => set(sel.track === "inserts" ? { s: v, e: v } : { s: v })} />
          {sel.track !== "inserts" && <Num label="پایان (ثانیه)" value={it.e} onChange={(v) => set({ e: v })} />}
        </div>
        {sel.track === "cuts" && (
          <>
            <Toggle value={it.enabled !== false} onChange={(v) => set({ enabled: v, toggled: true })} label="این قسمت حذف شود" />
            <Field label="دلیل">
              <select value={it.reason} onChange={(e) => set({ reason: e.target.value })}>
                {Object.entries(REASON).map(([k, v]) => <option key={k} value={k}>{v.label}</option>)}
              </select>
            </Field>
            {it.text && <p className="quote" dir="auto">«{it.text}»</p>}
            {it.why && <p className="muted small">{it.why}</p>}
            <p className="muted small">{it.by === "ai" ? "تصمیم هوش مصنوعی" : it.by === "user" ? "ساخته/ویرایش‌شده توسط شما (با اجرای دوباره‌ی مراحل حفظ می‌شود)" : "پیدا شده به‌صورت خودکار"}</p>
          </>
        )}
        {sel.track === "zooms" && (
          <>
            <Field label={`بزرگ‌نمایی ×${(+it.z).toFixed(2)}`}>
              <input type="range" min={1.2} max={2.5} step={0.05} value={it.z} onChange={(e) => set({ z: +e.target.value }, false)} onMouseUp={() => set({})} />
            </Field>
            <div className="insp-grid">
              <Num label="مرکز X (۰ تا ۱۹۲۰)" step={10} value={it.cx} onChange={(v) => set({ cx: v })} />
              <Num label="مرکز Y (۰ تا ۱۰۳۲)" step={10} value={it.cy} onChange={(v) => set({ cy: v })} />
            </div>
            <button className={`btn small ${p.pickZoom ? "primary" : ""}`} onClick={() => p.setPickZoom(!p.pickZoom)}>🎯 انتخاب مرکز با کلیک روی تصویر</button>
          </>
        )}
        {sel.track === "chapters" && <Field label="متن فصل"><input dir="auto" value={it.text || ""} onChange={(e) => set({ text: e.target.value }, false)} onBlur={() => set({})} /></Field>}
        {(sel.track === "cards" || sel.track === "tcards") && (
          <>
            <Field label="عنوان کوچک"><input dir="auto" value={it.title || ""} onChange={(e) => set({ title: e.target.value }, false)} onBlur={() => set({})} /></Field>
            <Field label="مقدار (درشت)"><input dir="auto" value={it.value || ""} onChange={(e) => set({ value: e.target.value }, false)} onBlur={() => set({})} /></Field>
            <Field label="توضیح"><input dir="auto" value={it.sub || ""} onChange={(e) => set({ sub: e.target.value }, false)} onBlur={() => set({})} /></Field>
            <div className="row gap">
              {Object.entries(CARD_COLORS).map(([k, c]) => (
                <button key={k} className={`swatch ${it.color === k ? "on" : ""}`} style={{ background: c }} onClick={() => set({ color: k })} />
              ))}
              {sel.track === "cards" && (
                <select value={it.y || 120} onChange={(e) => set({ y: +e.target.value })}><option value={120}>بالا</option><option value={330}>پایین</option></select>
              )}
              {sel.track === "tcards" && (
                <select value={it.side || "R"} onChange={(e) => set({ side: e.target.value })}><option value="R">راست</option><option value="L">چپ</option></select>
              )}
            </div>
          </>
        )}
        {sel.track === "broll" && (
          <>
            <Field label="برچسب قرمز"><input dir="auto" value={it.label || ""} onChange={(e) => set({ label: e.target.value }, false)} onBlur={() => set({})} /></Field>
            <Field label="نوع">
              <select value={it.kind} onChange={(e) => set({ kind: e.target.value })}>
                <option value="scr">بخشی از اسکرین‌رکورد</option><option value="vert">محتوای عمودی</option>
                <option value="mg" disabled={!plan.mg_file}>ویدیوی موشن‌گرافیک</option>
              </select>
            </Field>
            <div className="insp-grid">
              <Num label="نمایش از ثانیه‌ی" step={0.5} value={it.src} onChange={(v) => set({ src: v })} />
              <button className="btn small ghost" onClick={() => set({ src: +timeStore.get().toFixed(2) })}>= جای فعلی تایم‌لاین</button>
            </div>
            <Field label="برش (x, y, عرض, ارتفاع روی ۱۹۲۰×۱۰۸۰)">
              <input dir="ltr" value={(it.crop || []).join(", ")} onChange={(e) => {
                const v = e.target.value.split(",").map((x) => parseInt(x.trim(), 10));
                if (v.length === 4 && v.every((x) => Number.isFinite(x))) set({ crop: v });
              }} />
            </Field>
          </>
        )}
        {sel.track === "media" && (
          <>
            <div className="media-prev">{it.kind === "image" ? <img src={mediaUrl(it.path)} /> : <img src={thumbUrl(it.path, 1, 320)} />}</div>
            <Field label="برچسب قرمز (اختیاری)"><input dir="auto" value={it.label || ""} onChange={(e) => set({ label: e.target.value }, false)} onBlur={() => set({})} /></Field>
            <Field label="نمایش">
              <select value={it.mode || "window"} onChange={(e) => set({ mode: e.target.value })}>
                <option value="window">داخل پنجره‌ی اسکرین (با قاب صورت)</option><option value="full">تمام‌صفحه</option>
              </select>
            </Field>
            {it.kind === "video" && <Num label="شروع از ثانیه‌ی ویدیو" step={0.5} value={it.src || 0} onChange={(v) => set({ src: Math.max(0, v) })} />}
            {it.note && <p className="muted small">توضیح: {it.note}</p>}
          </>
        )}
        {sel.track === "mg_segs" && (
          <>
            <p className="muted small">در این بازه تصویر شما نمایش داده نمی‌شود و موشن‌گرافیک تمام‌صفحه هم‌زمان با کلمه‌های شما ساخته می‌شود. متن هر صحنه را می‌توانید عوض کنید (چند بخش را با | جدا کنید).</p>
            <div className="row gap">
              <button className="btn small" onClick={() => post(`/projects/${p.pid}/mt/mgseg/${it.id}/rebuild`, {})}>✦ ساخت دوباره از حرف‌ها</button>
              <button className="btn small ghost" onClick={async () => {
                const f = await pickFiles(FILTERS.video, false);
                const src = f[0] || window.prompt("یا لینک یوتیوب/آپارات ویدیوی نمونه را وارد کنید:") || "";
                if (src) post(`/projects/${p.pid}/mt/style`, { source: src, id: it.id });
              }}>🎨 سبک از ویدیوی نمونه</button>
            </div>
            {it.style?.source && <p className="muted small" dir="auto">سبک: {String(it.style.source).split(/[\\/]/).pop()} · {it.style.box} · {it.style.pace}
              <span className="row gap">{[it.style.bg, it.style.primary, it.style.accent].filter(Boolean).map((c: string) => <i key={c} className="swatch" style={{ background: c }} />)}</span></p>}
            {(it.scenes || []).map((sc: any, i: number) => (
              <div key={i} className="scene-row">
                <select value={sc.type} onChange={(e) => { const sc2 = [...it.scenes]; sc2[i] = { ...sc, type: e.target.value }; set({ scenes: sc2 }); }}>
                  {Object.entries(SCENE_TYPES).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
                </select>
                <input dir="auto" defaultValue={sceneText(sc.data || {}) || ""} onBlur={(e) => { const sc2 = [...it.scenes]; sc2[i] = { ...sc, data: setSceneText(sc.type, sc.data || {}, e.target.value) }; set({ scenes: sc2 }); }} />
              </div>
            ))}
          </>
        )}
        {sel.track === "inserts" && <p className="muted small">ویدیوی موشن‌گرافیک از این لحظه تمام‌صفحه با صدای خودش پخش می‌شود؛ موزیک زیر آن ساکت می‌شود.</p>}
        {sel.track === "protect" && <p className="muted small">پخش نمونه با صدای خودش: سکوت‌هایش کوتاه نمی‌شود و موزیک زیرش ساکت است.</p>}
      </div>
    );
  }
  // ---------------- whole edit
  const o = plan.outro;
  return (
    <div className="insp">
      <div className="insp-h"><b>تنظیمات کل ادیت</b><span className="muted small">برای ویرایش هر آیتم، روی آن در تایم‌لاین کلیک کنید</span></div>
      <Field label="تیتر اینترو (لاله‌زار زرد)"><input dir="auto" value={plan.title1} onChange={(e) => p.onPlan({ title1: e.target.value, locked: { ...(plan.locked || {}), titles: true } }, false)} onBlur={() => p.onPlan({}, true)} /></Field>
      <Field label="زیرتیتر (سفید)"><input dir="auto" value={plan.title2} onChange={(e) => p.onPlan({ title2: e.target.value, locked: { ...(plan.locked || {}), titles: true } }, false)} onBlur={() => p.onPlan({}, true)} /></Field>
      <div className="insp-grid">
        <Num label="پایان اینترو" value={plan.intro_end} onChange={(v) => p.onPlan({ intro_end: v }, true)} />
        <Num label="شروع اوترو" value={plan.out_src} onChange={(v) => p.onPlan({ out_src: v }, true)} />
        <Num label="مکث بین جمله‌ها (ثانیه)" step={0.02} min={0.1} max={1} value={plan.silence_keep} onChange={(v) => p.onPlan({ silence_keep: v }, true)} />
        <Num label="موزیک چند LU زیر صدا" step={0.5} min={14} max={34} value={plan.music_under} onChange={(v) => p.onPlan({ music_under: v }, true)} />
      </div>
      <Field label="واترمارک بالا-چپ"><input dir="auto" value={plan.watermark} onChange={(e) => p.onPlan({ watermark: e.target.value }, false)} onBlur={() => p.onPlan({}, true)} /></Field>
      <Field label="متن پیل زرد آخر اوترو"><input dir="auto" value={o.comment_text} onChange={(e) => p.onPlan({ outro: { ...o, comment_text: e.target.value } }, false)} onBlur={() => p.onPlan({}, true)} /></Field>
      <div className="insp-grid">
        <Num label="👍 لایک" value={o.like} onChange={(v) => p.onPlan({ outro: { ...o, like: v } }, true)} />
        <Num label="سابسکرایب" value={o.sub} onChange={(v) => p.onPlan({ outro: { ...o, sub: v } }, true)} />
        <Num label="🔔 زنگوله" value={o.bell} onChange={(v) => p.onPlan({ outro: { ...o, bell: v } }, true)} />
        <Num label="💬 کامنت" value={o.comment} onChange={(v) => p.onPlan({ outro: { ...o, comment: v } }, true)} />
      </div>
      <Field label="ویدیوی موشن‌گرافیک برای درج تمام‌صفحه">
        <div className="row gap">
          <span className="muted small grow" dir="ltr">{plan.mg_file ? plan.mg_file.split(/[\\/]/).pop() + ` (${plan.mg_dur.toFixed(1)}s)` : "ندارد"}</span>
          <button className="btn small" onClick={async () => {
            const f = await pickFiles(FILTERS.video, false);
            if (f[0]) p.onPlan({ mg_file: f[0], mg_dur: 0 }, true);
          }}>انتخاب</button>
          {plan.mg_file && <button className="btn small ghost" onClick={() => p.onPlan({ mg_file: "", mg_dur: 0, inserts: [] }, true)}>حذف</button>}
        </div>
      </Field>
      <Background {...p} />
      <Pool {...p} />
      <Field label="کلمات کمکی برای تشخیص گفتار (نام ابزارها)"><input dir="auto" value={plan.asr_prompt} placeholder="آموزش هوش مصنوعی، Anijam، Sensei، …" onChange={(e) => p.onPlan({ asr_prompt: e.target.value }, false)} onBlur={() => p.onPlan({}, true)} /></Field>
    </div>
  );
}


/** Images / videos the user wants shown, each with a description: the enhance step places them where he talks about it. */
function Pool(p: Props) {
  const [busy, setBusy] = useState(false);
  const call = async (body: any) => { setBusy(true); try { p.onView(await post<MtView>(`/projects/${p.pid}/mt/pool`, body)); } finally { setBusy(false); } };
  const placed = new Set((p.plan.media || []).map((m) => m.id));
  return (
    <div className="pool">
      <div className="row"><b>عکس‌ها و ویدیوهای نمایشی</b><div className="grow" />
        <button className="btn small" disabled={busy} onClick={async () => {
          const f = await pickFiles([{ name: "Image/Video", extensions: [...FILTERS.image[0].extensions, ...FILTERS.video[0].extensions] }], true);
          if (f.length) call({ add: f.map((path) => ({ path })) });
        }}>＋ افزودن</button>
      </div>
      <p className="muted small">برای هر کدام بنویسید چه چیزی را نشان می‌دهد؛ در مرحله‌ی «جذاب‌سازی» هوش مصنوعی آن را همان جایی می‌گذارد که درباره‌اش صحبت می‌کنید.</p>
      {p.view.pool.map((m) => (
        <div key={m.id} className="pool-row">
          <img src={m.kind === "image" ? mediaUrl(m.path) : thumbUrl(m.path, 1, 160)} />
          <div className="grow">
            <textarea rows={2} dir="auto" defaultValue={m.note} placeholder="مثلاً: نتیجه‌ی ساخت بازی ماشین‌سواری" onBlur={(e) => e.target.value !== m.note && call({ update: [{ id: m.id, note: e.target.value }] })} />
            <small className={placed.has(m.id) ? "ok" : "muted"}>{placed.has(m.id) ? "روی تایم‌لاین قرار گرفته" : "هنوز قرار نگرفته"}</small>
          </div>
          <button className="x" onClick={() => call({ remove: [m.id] })}>✕</button>
        </div>
      ))}
    </div>
  );
}


/** The edit's background gradient: ready presets or your own colours. */
function Background(p: Props) {
  const bg = p.plan.bg;
  const set = (patch: Partial<BgSpec>) => p.onPlan({ bg: { ...bg, ...patch } }, true);
  return (
    <div className="pool">
      <div className="row"><b>پس‌زمینه</b><div className="grow" /><span className="swatch" style={{ width: 64, height: 22, borderRadius: 6, background: bgCss(bg) }} /></div>
      <div className="bg-presets">
        {Object.entries(p.view.bg_presets || {}).map(([k, v]) => (
          <button key={k} title={k} className={bg.preset === k ? "on" : ""} style={{ background: bgCss(v) }} onClick={() => p.onPlan({ bg: { ...v, preset: k } }, true)} />
        ))}
      </div>
      <Field label="نوع گرادینت">
        <select value={bg.style} onChange={(e) => set({ style: e.target.value, preset: "custom" })}>
          <option value="glow">نورهای نرم</option><option value="radial">نور مرکزی</option><option value="mesh">چهار گوشه</option><option value="linear">ساده (بالا به پایین)</option>
        </select>
      </Field>
      <div className="colors">
        {([["top", "بالا"], ["bottom", "پایین"], ["glow1", "نور ۱"], ["glow2", "نور ۲"], ["glow3", "نور ۳"]] as const).map(([k, l]) => (
          <label key={k}><input type="color" value={(bg as any)[k]} onChange={(e) => p.onPlan({ bg: { ...bg, [k]: e.target.value.toUpperCase(), preset: "custom" } }, false)} onBlur={() => p.onPlan({}, true)} />{l}</label>
        ))}
      </div>
    </div>
  );
}
