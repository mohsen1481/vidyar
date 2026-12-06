import { useEffect, useState } from "react";
import { del, get, put } from "../api";
import { t } from "../i18n";
import { useApp } from "../store";
import { Btn, Card, Field, More, Segmented, Toggle } from "../ui";

/** The editing style ("recipe"): a written guide the AI director follows + fixed rules the engine applies. */
export default function RecipeEditor() {
  const { toast } = useApp();
  const [list, setList] = useState<any[]>([]);
  const [r, setR] = useState<any>(null);
  const [dirty, setDirty] = useState(false);
  const load = (id?: string) => get("/recipes").then((l) => { setList(l); setR(structuredClone(l.find((x: any) => x.id === (id || r?.id)) || l[0])); setDirty(false); });
  useEffect(() => { load("mohtips"); }, []);
  if (!r) return <span className="spin" />;
  const prm = r.params;
  const set = (patch: any) => { setR({ ...r, ...patch }); setDirty(true); };
  const setP = (patch: any) => set({ params: { ...prm, ...patch } });
  const save = async () => { await put(`/recipes/${r.id}`, r); toast(t("قالب ذخیره شد"), "ok"); load(r.id); };

  return (
    <Card title={t("سبک تدوین (قالب ادیت)")} help={t("متن این قالب دستورالعملی است که هوش مصنوعی با آن ویدیو را ادیت می‌کند. قانون‌های ثابت (صدا، کراپ، قاب‌ها، اوترو) را خود برنامه همیشه دقیق اجرا می‌کند. توضیحات مخصوص هر ویدیو را جدا، موقع ساخت پروژه بنویسید.")}
      actions={<>
        {list.length > 1 && <select className="w-auto" value={r.id} onChange={(e) => load(e.target.value)}>{list.map((x) => <option key={x.id} value={x.id}>{x.name}</option>)}</select>}
        <Btn className="small" kind="primary" disabled={!dirty} onClick={save}>{t("ذخیره")}</Btn>
      </>}>
      <Field label={t("دستورالعمل تدوین")}>
        <textarea className="recipe-text" dir="auto" rows={12} value={r.text} onChange={(e) => set({ text: e.target.value })} />
      </Field>
      <div className="grid2">
        <Field label={t("صدای اصلی")}>
          <Segmented value={prm.audio_source} onChange={(v) => setP({ audio_source: v })} options={[
            { value: "screen", label: t("ضبط صفحه") }, { value: "face", label: t("دوربین") }, { value: "auto", label: t("بهترین") },
          ]} />
        </Field>
        <Field label={t("نمایش اسکرین")}>
          <Segmented value={prm.screen_style} onChange={(v) => setP({ screen_style: v })} options={[
            { value: "window", label: t("قاب گرد روی پس‌زمینه") }, { value: "full", label: t("تمام‌صفحه") },
          ]} />
        </Field>
      </div>
      <div className="grid3">
        <Field label={t("حداکثر زوم در دقیقه")}><input type="number" min={0} max={6} step={0.5} value={prm.zoom_per_min} onChange={(e) => setP({ zoom_per_min: +e.target.value })} /></Field>
        <Field label={t("حداکثر نکته برجسته در دقیقه")}><input type="number" min={0} max={6} step={0.5} value={prm.keyword_per_min} onChange={(e) => setP({ keyword_per_min: +e.target.value })} /></Field>
        <Field label={t("موسیقی چند دسی‌بل زیر صدا")}><input type="number" min={14} max={34} value={prm.music_gap_lu} onChange={(e) => setP({ music_gap_lu: +e.target.value })} /></Field>
      </div>
      <Toggle value={prm.sfx === "pop"} onChange={(v) => setP({ sfx: v ? "pop" : "off" })} label={t("افکت صوتی ظریف هنگام ظاهر شدن نکته‌ها (صدای ووش هرگز استفاده نمی‌شود)")} />
      <Toggle value={prm.taskbar_crop === "auto"} onChange={(v) => setP({ taskbar_crop: v ? "auto" : "off" })} label={t("حذف خودکار نوار وظیفه ویندوز از اسکرین‌رکورد")} />
      <Toggle value={prm.open_with_face !== false} onChange={(v) => setP({ open_with_face: v })} label={t("شروع ویدیو با گوینده تمام‌صفحه تا شروع اینترو")} />
      <Toggle value={!!prm.outro} onChange={(v) => setP({ outro: v })} label={t("اوترو با گوینده تمام‌صفحه و لایک، سابسکرایب، زنگوله")} />
      <More title={t("بیشتر")}>
        <div className="grid3">
          <Field label={t("گردی گوشه اسکرین")}><input type="number" min={0} max={60} value={prm.screen_radius} onChange={(e) => setP({ screen_radius: +e.target.value })} /></Field>
          <Field label={t("فاصله اسکرین از لبه")}><input type="number" min={0} max={0.15} step={0.005} value={prm.screen_margin} onChange={(e) => setP({ screen_margin: +e.target.value })} /></Field>
          <Field label={t("اندازه قاب گوینده")}><input type="number" min={0.12} max={0.4} step={0.01} value={prm.pip_size} onChange={(e) => setP({ pip_size: +e.target.value })} /></Field>
        </div>
        <Field label={t("نام قالب")}><input value={r.name} onChange={(e) => set({ name: e.target.value })} /></Field>
        <div className="row gap">
          <Btn className="small" kind="ghost" onClick={async () => { const id = "r" + Date.now().toString(36); await put(`/recipes/${id}`, { ...r, id, name: r.name + " (کپی)" }); load(id); }}>{t("کپی به قالب جدید")}</Btn>
          {r.id === "mohtips" && <Btn className="small" kind="ghost" onClick={async () => { await del(`/recipes/mohtips`); load("mohtips"); toast(t("به متن اصلی برگشت"), "ok"); }}>{t("بازگشت به متن اصلی")}</Btn>}
          {r.id !== "mohtips" && <Btn className="small" kind="danger" onClick={async () => { await del(`/recipes/${r.id}`); load("mohtips"); }}>{t("حذف قالب")}</Btn>}
        </div>
      </More>
    </Card>
  );
}
