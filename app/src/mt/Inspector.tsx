// Properties of the selected timeline item, or the whole edit when nothing is selected.
import { pickFiles, FILTERS } from "../api";
import { Field, Toggle } from "../ui";
import { Sel, TrackKey } from "./Timeline";
import { CARD_COLORS, Item, MtView, Plan, REASON, fmt } from "./tl";

interface Props {
  view: MtView; plan: Plan; sel: Sel | null; time: number;
  onItem: (track: TrackKey, item: Item, commit: boolean) => void;
  onDelete: (track: TrackKey, id: string) => void;
  onPlan: (patch: Partial<Plan>, commit: boolean) => void;
  onSeek: (s: number) => void;
  pickZoom: boolean; setPickZoom: (v: boolean) => void;
}

const TRACK_NAME: Record<string, string> = {
  cuts: "کات", protect: "پخش نمونه (بدون کات)", zooms: "زوم", chapters: "فصل", cards: "کارت ستون راست", tcards: "کارت کناری (حالت توضیح)",
  talk: "صورت تمام‌صفحه (توضیح)", broll: "بی‌رول اینترو", inserts: "درج ویدیوی موشن‌گرافیک",
};

function Num({ label, value, step = 0.05, onChange, min, max }: { label: string; value: number; step?: number; onChange: (v: number) => void; min?: number; max?: number }) {
  return (
    <Field label={label} inline>
      <input type="number" dir="ltr" step={step} min={min} max={max} value={Number.isFinite(value) ? +(+value).toFixed(3) : 0} onChange={(e) => onChange(parseFloat(e.target.value))} />
    </Field>
  );
}

export default function Inspector(p: Props) {
  const { plan, sel } = p;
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
              <button className="btn small ghost" onClick={() => set({ src: +p.time.toFixed(2) })}>= جای فعلی تایم‌لاین</button>
            </div>
            <Field label="برش (x, y, عرض, ارتفاع روی ۱۹۲۰×۱۰۸۰)">
              <input dir="ltr" value={(it.crop || []).join(", ")} onChange={(e) => {
                const v = e.target.value.split(",").map((x) => parseInt(x.trim(), 10));
                if (v.length === 4 && v.every((x) => Number.isFinite(x))) set({ crop: v });
              }} />
            </Field>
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
      <Field label="کلمات کمکی برای تشخیص گفتار (نام ابزارها)"><input dir="auto" value={plan.asr_prompt} placeholder="آموزش هوش مصنوعی، Anijam، Sensei، …" onChange={(e) => p.onPlan({ asr_prompt: e.target.value }, false)} onBlur={() => p.onPlan({}, true)} /></Field>
    </div>
  );
}
