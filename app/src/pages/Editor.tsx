// Editor: step buttons (sync -> cuts -> AI cuts -> attractive edit -> output), program monitor, inspector and a
// Premiere-like timeline with tools (V selection, C razor), ripple delete and the cut-sequence view.
import { useCallback, useEffect, useRef, useState } from "react";
import { FILTERS, get, mediaUrl, pickFiles, post, put, reveal } from "../api";
import { useApp, useProjectJobs } from "../store";
import { Btn, Empty, Progress } from "../ui";
import Timeline, { Sel, Tool, TrackKey } from "../mt/Timeline";
import Preview, { PreviewHandle } from "../mt/Preview";
import Inspector from "../mt/Inspector";
import { timeStore } from "../mt/timeStore";
import { Item, MtView, Plan, fmt, reasonOf, uid } from "../mt/tl";

const STEPS: { id: string; n: string; label: string; help: string }[] = [
  { id: "sync", n: "۱", label: "سینک", help: "هم‌زمان کردن صدای اسکرین و دوربین و بررسی هماهنگی لب (فقط صدای اسکرین در خروجی می‌ماند)" },
  { id: "cut", n: "۲", label: "کات", help: "تبدیل گفتار به متن، کوتاه کردن مکث‌ها؛ اگر هوش مصنوعیِ شنوا وصل باشد از همین مرحله به صدا گوش می‌دهد و تصمیم کات را می‌گیرد" },
  { id: "aicut", n: "۳", label: "کات حرفه‌ای با هوش مصنوعی", help: "جاهای مبهم با گوش دادن روشن می‌شوند و تک‌تک محل‌های اتصال شنیده، اصلاح و دوباره چک می‌شوند" },
  { id: "enhance", n: "۴", label: "جذاب‌سازی", help: "اینترو، زوم‌ها (مرکز از روی تصویر)، فصل‌ها، کارت‌ها، رسانه‌های شما، حالت توضیح، درج موشن‌گرافیک و اوترو" },
  { id: "render", n: "۵", label: "خروجی", help: "اول فریم‌های کنترلی بررسی و اصلاح می‌شوند، بعد ویدیوی ۱۰۸۰p ساخته می‌شود؛ بعد از تغییر فقط تکه‌های عوض‌شده" },
];
const NEEDS: Record<string, string> = { cut: "sync", aicut: "cut", enhance: "cut", render: "cut" };

export default function Editor() {
  const { projectId, go, onJobDone, toast } = useApp();
  const [view, setView] = useState<MtView | null>(null);
  const [plan, setPlanState] = useState<Plan | null>(null);
  const [name, setName] = useState("");
  const [sel, setSel] = useState<Sel | null>(null);
  const [wordSel, setWordSel] = useState<[number, number] | null>(null);
  const [peaks, setPeaks] = useState<{ per_sec: number; peaks: number[] } | null>(null);
  const [version, setVersion] = useState(0);
  const [pickZoom, setPickZoom] = useState(false);
  const [report, setReport] = useState<string | null>(null);
  const [tool, setTool] = useState<Tool>("select");
  const [seq, setSeq] = useState(() => localStorage.getItem("vidyar.seq") !== "0");
  const [clean, setClean] = useState(false);
  const [exportOpen, setExportOpen] = useState(false);
  const pv = useRef<PreviewHandle>(null);
  const undo = useRef<Plan[]>([]);
  const redo = useRef<Plan[]>([]);
  const saveT = useRef<number | null>(null);
  const running = useProjectJobs(projectId);
  const busy = running.length > 0;
  useEffect(() => localStorage.setItem("vidyar.seq", seq ? "1" : "0"), [seq]);

  const load = useCallback(async () => {
    if (!projectId) return;
    const v = await get<MtView>(`/projects/${projectId}/mt`);
    setView(v);
    setPlanState(v.plan);
    setVersion((x) => x + 1);
    get(`/projects/${projectId}`).then((p: any) => setName(p.name)).catch(() => {});
    if (v.steps.sync?.done) get(`/projects/${projectId}/mt/waveform`).then(setPeaks).catch(() => {});
  }, [projectId]);

  useEffect(() => { setView(null); load().catch(() => go("home", null)); }, [projectId]);
  useEffect(() => onJobDone((j) => { if (j.project_id === projectId) load(); }), [projectId, load, onJobDone]);

  const save = useCallback((next: Plan) => {
    if (saveT.current) window.clearTimeout(saveT.current);
    saveT.current = window.setTimeout(async () => {
      saveT.current = null;
      try {
        const v = await put<MtView>(`/projects/${projectId}/mt/plan`, { plan: next });
        setView(v);
        setVersion((x) => x + 1);
      } catch (e: any) { toast(e.message, "err"); }
    }, 300);
  }, [projectId, toast]);

  const setPlan = useCallback((fn: (p: Plan) => void, commit: boolean) => {
    setPlanState((prev) => {
      if (!prev) return prev;
      const next: Plan = structuredClone(prev);
      fn(next);
      if (commit) {
        undo.current.push(prev);
        if (undo.current.length > 80) undo.current.shift();
        redo.current = [];
        save(next);
      }
      return next;
    });
  }, [save]);

  const onItem = useCallback((track: TrackKey, item: Item, commit: boolean) => {
    setPlan((p) => {
      if (track === "inserts") {
        const i = p.inserts.findIndex((x) => x.id === item.id);
        const v = { id: item.id, at: (item as any).at ?? item.s, by: "user" };
        if (i >= 0) p.inserts[i] = v; else p.inserts.push(v);
        return;
      }
      const list = ((p as any)[track] ||= []) as Item[];
      const i = list.findIndex((x) => x.id === item.id);
      if (i >= 0) list[i] = item; else list.push(item);
      list.sort((a, b) => a.s - b.s);
    }, commit);
  }, [setPlan]);
  const onPlan = useCallback((patch: Partial<Plan>, commit: boolean) => setPlan((p) => { Object.assign(p, patch); }, commit), [setPlan]);

  const words = view?.words || [];
  const textOf = (a: number, b: number) => words.filter((w) => w.s >= a - 0.02 && w.e <= b + 0.02).map((w) => w.w).join(" ").slice(0, 120);

  /** Delete the selection. A clip is removed and the gap closes (ripple delete, like Premiere). */
  const onDelete = useCallback((track: TrackKey, id: string) => {
    if (track === "plan" || track === "outro") return;
    if (track === "clip") {
      const [kind, a, b] = id.split("|");
      if (kind === "mg") setPlan((p) => { p.inserts = p.inserts.filter((x) => Math.abs(x.at - +a) > 0.01); }, true);
      else setPlan((p) => { p.cuts.push({ id: uid(), s: +a, e: +b, reason: "manual", enabled: true, by: "user", text: textOf(+a, +b) }); p.cuts.sort((x, y) => x.s - y.s); }, true);
      setSel(null);
      return;
    }
    setPlan((p) => {
      if (track === "inserts") p.inserts = p.inserts.filter((x) => x.id !== id);
      else (p as any)[track] = ((p as any)[track] as Item[]).filter((x) => x.id !== id);
    }, true);
    setSel(null);
  }, [setPlan, words]);

  const onSplit = useCallback((s: number) => {
    setPlan((p) => {
      const sp = p.splits || [];
      if (sp.some((x) => Math.abs(x - s) < 0.05)) return;
      p.splits = [...sp, s].sort((a, b) => a - b);
    }, true);
  }, [setPlan]);

  function doUndo(r = false) {
    const from = r ? redo.current : undo.current, to = r ? undo.current : redo.current;
    const prev = from.pop();
    if (!prev || !plan) return;
    to.push(plan);
    setPlanState(prev);
    save(prev);
  }

  function addAt(track: TrackKey) {
    if (!plan) return;
    const s = +timeStore.get().toFixed(2);
    const base: Item = { id: uid(), s, e: s + 3, by: "user" };
    const it: Item = track === "zooms" ? { ...base, cx: 960, cy: 516, z: 1.7 } : track === "chapters" ? { ...base, e: s + 20, text: "فصل جدید" }
      : track === "cards" ? { ...base, e: s + 6, y: 120, title: "عنوان", value: "مقدار", sub: "", color: "YEL" }
      : track === "tcards" ? { ...base, e: s + 6, side: "R", title: "عنوان", value: "مقدار", sub: "", color: "YEL", w: 420 }
      : track === "talk" ? { ...base, e: s + 10 } : track === "broll" ? { ...base, e: s + 5, kind: "scr", src: s, crop: [0, 0, 1920, 1032], label: "نمونه" }
      : base;
    if (track === "inserts") { onItem("inserts", { id: uid(), s, e: s, at: s } as any, true); return; }
    onItem(track, it, true);
    setSel({ track, id: it.id });
  }

  async function addMedia() {
    const files = await pickFiles([{ name: "Image/Video", extensions: [...FILTERS.image[0].extensions, ...FILTERS.video[0].extensions] }], true);
    if (!files.length || !plan) return;
    await flushSave();
    const v = await post<MtView>(`/projects/${projectId}/mt/pool`, { add: files.map((path) => ({ path })) });
    const s = +timeStore.get().toFixed(2);
    const added = v.pool.filter((x) => files.includes(x.path));
    setView(v);
    setPlanState(v.plan);
    added.forEach((m, k) => onItem("media", { id: m.id, s: s + k * 4, e: s + k * 4 + (m.kind === "video" ? Math.min(12, m.dur || 5) : 5), path: m.path, kind: m.kind, note: "", label: "", mode: "window", src: 0, by: "user" }, true));
    if (added[0]) setSel({ track: "media", id: added[0].id });
  }

  function cutWords() {
    if (!view || !wordSel) return;
    const ws = view.words.slice(wordSel[0], wordSel[1] + 1);
    if (!ws.length) return;
    const it: Item = { id: uid(), s: +(ws[0].s - 0.03).toFixed(3), e: +(ws[ws.length - 1].e + 0.03).toFixed(3), reason: "manual", enabled: true, by: "user", text: ws.map((w) => w.w).join(" ") };
    onItem("cuts", it, true);
    setWordSel(null);
  }

  async function flushSave() {
    if (saveT.current) { window.clearTimeout(saveT.current); saveT.current = null; if (plan) await put(`/projects/${projectId}/mt/plan`, { plan }).catch(() => {}); }
  }

  // Premiere shortcuts: V selection · C razor · Ctrl+K split at playhead · Delete ripple delete · Space / J K L ·
  // arrows (frame, Shift = 1 s) · Home End · Ctrl+Z / Ctrl+Shift+Z / Ctrl+Y
  useEffect(() => {
    const h = (e: KeyboardEvent) => {
      const tag = (e.target as HTMLElement)?.tagName;
      if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT") return;
      const k = e.key.toLowerCase(), t = timeStore.get(), mod = e.ctrlKey || e.metaKey;
      if (e.code === "Space") { e.preventDefault(); pv.current?.toggle(); }
      else if (mod && k === "k") { e.preventDefault(); onSplit(+t.toFixed(3)); }
      else if (mod && k === "z") { e.preventDefault(); doUndo(e.shiftKey); }
      else if (mod && k === "y") { e.preventDefault(); doUndo(true); }
      else if (mod) return;
      else if (k === "v") setTool("select");
      else if (k === "c" && wordSel) cutWords();
      else if (k === "c") setTool("razor");
      else if (k === "delete" || k === "backspace") { if (sel) { e.preventDefault(); onDelete(sel.track, sel.id); } else if (wordSel) cutWords(); }
      else if (k === "escape") { setSel(null); setWordSel(null); setTool("select"); }
      else if (k === "arrowleft") pv.current?.seek(t - (e.shiftKey ? 1 : 1 / 30));
      else if (k === "arrowright") pv.current?.seek(t + (e.shiftKey ? 1 : 1 / 30));
      else if (k === "home") pv.current?.seek(plan?.start || 0);
      else if (k === "end") pv.current?.seek((plan?.end || 0) - 0.1);
      else if (k === "j") pv.current?.seek(t - 5);
      else if (k === "l") pv.current?.seek(t + 5);
      else if (k === "k") { if (pv.current?.playing()) pv.current.toggle(); }
    };
    window.addEventListener("keydown", h);
    return () => window.removeEventListener("keydown", h);
  });

  async function runStep(id: string, body: any = {}) {
    if (id === "render" && !body.height) { setExportOpen(true); return; }
    setExportOpen(false);
    await flushSave();
    try { await post(`/projects/${projectId}/mt/step/${id}`, body); } catch (e: any) { toast(e.message, "err"); }
  }
  const onSeek = useCallback((s: number) => pv.current?.seek(s), []);

  if (!projectId) return <div className="page"><Empty title="پروژه‌ای باز نیست" /></div>;
  if (!view || !plan) return <div className="page"><span className="spin big" /></div>;

  const st = view.steps;
  const runningStep = running.find((j: any) => String(j.kind || "").startsWith("mt_"));
  const out = st.render?.report?.path || null;
  const cutsOn = plan.cuts.filter((c) => c.enabled !== false);

  return (
    <div className="mt-ed">
      <div className="mt-top">
        <b className="mt-name">{name}</b>
        <div className="mt-steps">
          {STEPS.map((s, i) => {
            const d = st[s.id];
            const need = NEEDS[s.id];
            const locked = !!need && !st[need]?.done;
            const isRun = runningStep && runningStep.kind === `mt_${s.id}`;
            return (
              <div key={s.id} className="mt-step-wrap">
                {i > 0 && <span className="mt-arrow" />}
                <button className={`mt-step ${d?.done ? (d.stale ? "stale" : "done") : ""} ${isRun ? "run" : ""}`} disabled={locked || busy} title={s.help} onClick={() => runStep(s.id)}>
                  <span className="n">{d?.done && !d.stale ? "✓" : s.n}</span>
                  <span>{s.label}</span>
                  {d?.stale && <small>دوباره</small>}
                </button>
                {d?.report && <button className="mt-rep" title="گزارش این مرحله" onClick={() => setReport(report === s.id ? null : s.id)}>گزارش</button>}
              </div>
            );
          })}
        </div>
        {out && <Btn className="small" onClick={() => reveal(out)}>📂 فایل خروجی</Btn>}
      </div>
      {busy && (
        <div className="mt-busy">
          {running.map((j: any) => <div key={j.id}><b>{j.title}</b><Progress value={j.progress} label={j.message} /><button className="btn small ghost" onClick={() => post(`/jobs/${j.id}/cancel`)}>توقف</button></div>)}
        </div>
      )}
      {report && st[report]?.report && <StepReport id={report} r={st[report].report} onClose={() => setReport(null)} />}
      {exportOpen && <ExportPop pid={projectId} view={view} plan={plan} onClose={() => setExportOpen(false)} onGo={(h) => runStep("render", { height: h })} />}
      <div className="mt-mid">
        <Preview ref={pv} pid={projectId} view={view} plan={plan} version={version} output={out} seq={seq} clean={clean}
          pickPoint={pickZoom && sel?.track === "zooms" ? (x, y) => { const it = plan.zooms.find((z) => z.id === sel.id); if (it) onItem("zooms", { ...it, cx: x, cy: y, by: "user" }, true); setPickZoom(false); } : null} />
        <div className={`mt-side ${busy ? "locked" : ""}`}>
          <Inspector view={view} plan={plan} sel={sel} onItem={onItem} onDelete={onDelete} onPlan={onPlan} onSeek={onSeek}
            pickZoom={pickZoom} setPickZoom={setPickZoom} pid={projectId} onView={(v) => { setView(v); setPlanState(v.plan); }} />
        </div>
      </div>
      <div className="mt-bar" dir="rtl">
        <div className="tools" dir="ltr">
          <button className={tool === "select" ? "on" : ""} title="ابزار انتخاب (V)" onClick={() => setTool("select")}>➤ <kbd>V</kbd></button>
          <button className={tool === "razor" ? "on" : ""} title="ابزار برش (C) — روی کلیپ کلیک کنید" onClick={() => setTool("razor")}>✂ <kbd>C</kbd></button>
          <button title="برش در جای نشانگر (Ctrl+K)" onClick={() => onSplit(+timeStore.get().toFixed(3))}>برش در نشانگر <kbd>Ctrl+K</kbd></button>
          <button title="حذف قسمت انتخاب‌شده و چسباندن بقیه (Delete)" disabled={!sel} onClick={() => sel && onDelete(sel.track, sel.id)}>حذف و چسباندن <kbd>Del</kbd></button>
          <button title="برگرداندن (Ctrl+Z)" onClick={() => doUndo(false)}>↶</button>
          <button title="انجام دوباره (Ctrl+Shift+Z)" onClick={() => doUndo(true)}>↷</button>
        </div>
        <div className="seg">
          <button className={seq ? "on" : ""} onClick={() => setSeq(true)} title="فقط قسمت‌های باقی‌مانده، پشت سر هم">ویدیوی کات‌شده</button>
          <button className={!seq ? "on" : ""} onClick={() => setSeq(false)} title="کل فایل؛ قسمت‌های حذف‌شده قرمز">کل ویدیو</button>
        </div>
        <label className="chk"><input type="checkbox" checked={clean} onChange={(e) => setClean(e.target.checked)} /> بدون گرافیک</label>
        <span className="muted small" dir="ltr">{fmt(view.duration)} → <b>{fmt(view.total)}</b> · {cutsOn.length} کات</span>
        <div className="grow" />
        <div className="adds">
          <span className="muted small">افزودن:</span>
          <button onClick={addMedia} title="عکس یا ویدیو در جای نشانگر">🖼 رسانه</button>
          <button onClick={() => addAt("zooms")}>🔍 زوم</button>
          <button onClick={() => addAt("chapters")}>▭ فصل</button>
          <button onClick={() => addAt("cards")}>▤ کارت</button>
          <button onClick={() => addAt("talk")}>👤 توضیح</button>
          <button onClick={() => addAt("tcards")}>◧ کارت کناری</button>
          <button onClick={() => addAt("broll")}>▣ بی‌رول</button>
          {plan.mg_file && <button onClick={() => addAt("inserts")}>▶ درج ویدیو</button>}
          {wordSel && <button className="hot" onClick={cutWords}>✂ حذف کلمه‌های انتخاب‌شده (C)</button>}
        </div>
      </div>
      <div className={busy ? "locked" : ""}>
        <Timeline view={view} plan={plan} seq={seq} tool={tool} onSeek={onSeek} sel={sel} onSelect={setSel} onItem={onItem} onPlan={onPlan}
          onSplit={onSplit} peaks={peaks?.peaks || null} perSec={peaks?.per_sec || 50} wordSel={wordSel} onWordSel={setWordSel} />
      </div>
    </div>
  );
}

function StepReport({ id, r, onClose }: { id: string; r: any; onClose: () => void }) {
  const rows: [string, any][] = [];
  if (id === "sync") {
    if (r.aoff) rows.push(["اختلاف شروع صدا و تصویر داخل فایل‌ها", `اسکرین ${Math.round(r.aoff.screen * 1000)} ms · دوربین ${Math.round(r.aoff.face * 1000)} ms`]);
    rows.push(["اختلاف زمانی دوربین", `${r.global} ثانیه`], ["اطمینان", r.corr], ["پرش‌های سینک", (r.jumps || []).length ? r.jumps.map((x: number) => fmt(x)).join("، ") : "ندارد"], ["صورت پیدا شد", r.faces]);
    if (r.lipsync) rows.push(["هماهنگی لب و صدا", r.lipsync.ok ? (r.lipsync.fixed ? `${Math.round(r.lipsync.fixed * 1000)} میلی‌ثانیه اصلاح شد` : `درست (${Math.round((r.lipsync.lag || 0) * 1000)} ms)`) : "قابل اندازه‌گیری نبود"]);
    if (r.note) rows.push(["توجه", r.note]);
  } else if (id === "cut") {
    rows.push(["تصمیم کات با", r.decided_by === "rules" ? "قاعده‌های خودکار (هوش مصنوعیِ شنوا وصل نیست)" : `هوش مصنوعی (${r.decided_by})`]);
    rows.push(["مدت", `${fmt(r.original)} → ${fmt(r.final)}`], ["کلمات", r.words], ["مکث‌های کوتاه‌شده", r.pauses_trimmed]);
    for (const [k, v] of Object.entries(r.cuts || {})) rows.push([reasonOf(k).label, v]);
    if (r.ai && !r.ai.error) rows.push(["کات تازه از گوش دادن", r.ai.added], ["کات خودکارِ ردشده", r.ai.rejected]);
    if (r.ai?.error) rows.push(["خطای هوش مصنوعی", r.ai.error]);
    rows.push(["پیشنهاد (خاموش)", r.suggestions], ["پخش نمونه (محافظت‌شده)", r.protect]);
    if (r.sync_check && !r.sync_check.error) rows.push(["سینک تکه‌ها بعد از کات", `${r.sync_check.checked} تکه، ${r.sync_check.fixed} اصلاح، ${r.sync_check.low} کم‌اطمینان`]);
  } else if (id === "aicut") {
    rows.push(["موتور", r.engine]);
    if (r.map) rows.push(["کات تازه از گوش دادن", r.map.added], ["کات اشتباه برگردانده شد", r.map.rejected]);
    if (r.ambiguous) rows.push(["جاهای مبهم بررسی‌شده", `${r.ambiguous.checked} (تغییر: ${r.ambiguous.changed})`]);
    rows.push(["اتصال‌های بررسی‌شده", r.joins_checked], ["اصلاح‌شده", r.joins_fixed], ["نیاز به بررسی شما", r.joins_flagged], ["مدت نهایی", fmt(r.final)]);
    if (r.note) rows.push(["توجه", r.note]);
  } else if (id === "enhance") {
    const ds: any[] = r.directives || [];
    if (ds.length) rows.push(["— دستورهای توضیحات شما —", ""]);
    for (const d of ds) rows.push([(d.done ? (d.unsure ? "⚠ " : "✓ ") : "✕ ") + (d.text || `(خودکار) ${d.file || ""}`),
      `${d.what || d.why || ""}${d.s != null && d.done ? ` · ${fmt(d.s)}–${fmt(d.e)}` : ""}${d.unsure ? " · مطمئن نبودم، روی تایم‌لاین بررسی کنید" : ""}`]);
    if (r.mg_segs) rows.push(["موشن‌گرافیک تمام‌صفحه", r.mg_segs]);
    rows.push(["موتور", r.engine], ["تیتر", r.title || "—"], ["پایان اینترو", fmt(r.intro_end)], ["شروع اوترو", fmt(r.out_src)], ["بی‌رول", r.broll], ["زوم", r.zooms],
      ["فصل", r.chapters], ["کارت", r.cards], ["رسانه‌های شما", `${r.media} از ${r.media_pool}`], ["حالت توضیح", r.talk], ["درج ویدیو", r.inserts], ["پنجره عمودی", r.vert ? "دارد" : "ندارد"]);
    if (r.zooms_checked || (r as any).zooms?.checked) rows.push(["زوم‌های دیده‌شده روی تصویر", JSON.stringify((r as any).zooms)]);
  } else if (id === "render") {
    rows.push(["فایل", r.path], ["کیفیت", r.height >= 2160 ? "4K" : `${r.height || 1080}p`], ["مدت", fmt(r.duration)], ["تکه‌ها", `${r.rendered} از ${r.chunks} دوباره ساخته شد`], ["بلندی کل", `${r.mix_lufs} LUFS`],
      ["صدای گوینده", `${r.voice_lufs} LUFS`], ["موزیک", r.music ? `${r.music_target_lufs} LUFS (${r.music_gain_db} dB)` : "ندارد"],
      ["فریم سیاه", (r.black_segments || []).length ? r.black_segments.join("، ") : "ندارد"], ["پایان صدا", r.tail_ok ? "کامل" : "بررسی کنید"]);
    if (r.frame_review) rows.push(["بررسی تصویری فریم‌ها", r.frame_review.error ? r.frame_review.error : `${r.frame_review.problems} ایراد، ${r.frame_review.fixed} اصلاح شد`]);
    for (const n of r.frame_review?.left || []) rows.push([`⚠ ${fmt(n.t)}`, `${n.problem}: ${n.note}`]);
  }
  return (
    <div className="mt-report">
      <div className="row"><b>گزارش</b><div className="grow" /><button className="x" onClick={onClose}>✕</button></div>
      <table><tbody>{rows.map(([k, v], i) => <tr key={k + i}><td>{k}</td><td dir="auto">{String(v ?? "—")}</td></tr>)}</tbody></table>
      {id === "render" && r.sheet && <img className="sheet-img" src={mediaUrl(r.sheet)} />}
    </div>
  );
}



function ExportPop({ pid, view, plan, onClose, onGo }: { pid: string; view: MtView; plan: Plan; onClose: () => void; onGo: (h: number) => void }) {
  const [h, setH] = useState(plan.export_h && view.heights.includes(plan.export_h) ? plan.export_h : 1080);
  const [est, setEst] = useState<{ seconds: number; duration: number } | null>(null);
  useEffect(() => { get(`/projects/${pid}/mt/estimate?h=${h}`).then(setEst).catch(() => setEst(null)); }, [h, pid]);
  const all = [720, 1080, 1440, 2160];
  const m = est ? Math.max(1, Math.round(est.seconds / 60)) : null;
  return (
    <div className="export-pop">
      <div className="row"><b>کیفیت خروجی</b><div className="grow" /><button className="x" onClick={onClose}>✕</button></div>
      <div className="q" dir="ltr">
        {all.map((x) => (
          <button key={x} className={h === x ? "on" : ""} disabled={!view.heights.includes(x)} onClick={() => setH(x)}
            title={!view.heights.includes(x) ? "اسکرین‌رکورد 4K نیست" : ""}>{x >= 2160 ? "4K" : `${x}p`}</button>
        ))}
      </div>
      {!view.heights.includes(2160) && <small className="muted">4K فقط وقتی فعال است که اسکرین‌رکورد 4K باشد (اسکرین شما {view.screen_h}p است).</small>}
      {m && <small className="muted">زمان تقریبی ساخت روی این سیستم: حدود {m} دقیقه (ویدیوی {fmt(est!.duration)})</small>}
      <button className="btn primary" onClick={() => onGo(h)}>ساخت خروجی {h >= 2160 ? "4K" : `${h}p`}</button>
    </div>
  );
}
