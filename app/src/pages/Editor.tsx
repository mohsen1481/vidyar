// Editor: step buttons (sync -> cuts -> AI cuts -> attractive edit -> output), preview, inspector and a
// Premiere-like multi-track timeline. Every step can be run again; every item can be edited by hand.
import { useCallback, useEffect, useRef, useState } from "react";
import { get, mediaUrl, post, put, reveal } from "../api";
import { useApp, useProjectJobs } from "../store";
import { Btn, Empty, Progress } from "../ui";
import Timeline, { Sel, TrackKey } from "../mt/Timeline";
import Preview, { PreviewHandle } from "../mt/Preview";
import Inspector from "../mt/Inspector";
import { Item, MtView, Plan, fmt, reasonOf, uid } from "../mt/tl";

const STEPS: { id: string; n: string; label: string; help: string }[] = [
  { id: "sync", n: "۱", label: "سینک", help: "هم‌زمان کردن صدای اسکرین و دوربین (فقط صدای اسکرین در خروجی می‌ماند)" },
  { id: "cut", n: "۲", label: "کات", help: "تبدیل گفتار به متن، کوتاه کردن مکث‌ها به ۰٫۳۲ ثانیه، حذف تکرارها و تپق‌ها" },
  { id: "aicut", n: "۳", label: "کات حرفه‌ای با هوش مصنوعی", help: "هوش مصنوعی به صدا گوش می‌دهد، اشتباه‌ها را پیدا می‌کند و تک‌تک اتصال‌ها را چک و اصلاح می‌کند" },
  { id: "enhance", n: "۴", label: "جذاب‌سازی", help: "اینترو، زوم‌ها، فصل‌ها، کارت‌ها، حالت توضیح، درج موشن‌گرافیک و اوترو" },
  { id: "render", n: "۵", label: "خروجی", help: "ساخت ویدیوی ۱۰۸۰p با موزیک و زنگوله؛ فقط بخش‌های تغییرکرده دوباره ساخته می‌شوند" },
];
const NEEDS: Record<string, string> = { cut: "sync", aicut: "cut", enhance: "cut", render: "cut" };
const LISTS: TrackKey[] = ["cuts", "protect", "zooms", "chapters", "cards", "tcards", "talk", "broll"];

export default function Editor() {
  const { projectId, go, onJobDone, toast } = useApp();
  const [view, setView] = useState<MtView | null>(null);
  const [plan, setPlanState] = useState<Plan | null>(null);
  const [name, setName] = useState("");
  const [time, setTime] = useState(0);
  const [sel, setSel] = useState<Sel | null>(null);
  const [wordSel, setWordSel] = useState<[number, number] | null>(null);
  const [peaks, setPeaks] = useState<{ per_sec: number; peaks: number[] } | null>(null);
  const [version, setVersion] = useState(0);
  const [pickZoom, setPickZoom] = useState(false);
  const [report, setReport] = useState<string | null>(null);
  const pv = useRef<PreviewHandle>(null);
  const undo = useRef<Plan[]>([]);
  const redo = useRef<Plan[]>([]);
  const saveT = useRef<number | null>(null);
  const running = useProjectJobs(projectId);
  const busy = running.length > 0;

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
      try {
        const v = await put<MtView>(`/projects/${projectId}/mt/plan`, { plan: next });
        setView(v);
        setVersion((x) => x + 1);
      } catch (e: any) { toast(e.message, "err"); }
    }, 350);
  }, [projectId, toast]);

  const setPlan = useCallback((fn: (p: Plan) => void, commit: boolean) => {
    setPlanState((prev) => {
      if (!prev) return prev;
      const next: Plan = structuredClone(prev);
      fn(next);
      if (commit) {
        undo.current.push(prev);
        if (undo.current.length > 60) undo.current.shift();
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
      const list = (p as any)[track] as Item[];
      const i = list.findIndex((x) => x.id === item.id);
      if (i >= 0) list[i] = item; else list.push(item);
      list.sort((a, b) => a.s - b.s);
    }, commit);
  }, [setPlan]);
  const onPlan = useCallback((patch: Partial<Plan>, commit: boolean) => setPlan((p) => { Object.assign(p, patch); }, commit), [setPlan]);
  const onDelete = useCallback((track: TrackKey, id: string) => {
    setPlan((p) => {
      if (track === "inserts") p.inserts = p.inserts.filter((x) => x.id !== id);
      else (p as any)[track] = ((p as any)[track] as Item[]).filter((x) => x.id !== id);
    }, true);
    setSel(null);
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
    const s = +time.toFixed(2);
    const base: Item = { id: uid(), s, e: s + 3, by: "user" };
    const it: Item = track === "zooms" ? { ...base, cx: 960, cy: 516, z: 1.7 } : track === "chapters" ? { ...base, e: s + 20, text: "فصل جدید" }
      : track === "cards" ? { ...base, e: s + 6, y: 120, title: "عنوان", value: "مقدار", sub: "", color: "YEL" }
      : track === "tcards" ? { ...base, e: s + 6, side: "R", title: "عنوان", value: "مقدار", sub: "", color: "YEL", w: 420 }
      : track === "talk" ? { ...base, e: s + 10 } : track === "broll" ? { ...base, e: s + 5, kind: "scr", src: s, crop: [0, 0, 1920, 1032], label: "نمونه" }
      : track === "cuts" ? { ...base, e: s + 1, reason: "manual", enabled: true, text: "" } : base;
    if (track === "inserts") { onItem("inserts", { id: uid(), s, e: s, at: s } as any, true); return; }
    onItem(track, it, true);
    setSel({ track, id: it.id });
  }

  function cutWords() {
    if (!view || !wordSel) return;
    const ws = view.words.slice(wordSel[0], wordSel[1] + 1);
    if (!ws.length) return;
    const it: Item = { id: uid(), s: +(ws[0].s - 0.03).toFixed(3), e: +(ws[ws.length - 1].e + 0.03).toFixed(3), reason: "manual", enabled: true, by: "user", text: ws.map((w) => w.w).join(" ") };
    onItem("cuts", it, true);
    setWordSel(null);
    setSel({ track: "cuts", id: it.id });
  }

  // keyboard: space play, delete, undo/redo, arrows
  useEffect(() => {
    const h = (e: KeyboardEvent) => {
      const tag = (e.target as HTMLElement)?.tagName;
      if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT") return;
      if (e.code === "Space") { e.preventDefault(); pv.current?.toggle(); }
      else if ((e.key === "Delete" || e.key === "Backspace") && sel && sel.track !== "plan" && sel.track !== "outro") onDelete(sel.track, sel.id);
      else if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "z") { e.preventDefault(); doUndo(e.shiftKey); }
      else if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "y") { e.preventDefault(); doUndo(true); }
      else if (e.key === "ArrowLeft") pv.current?.seek(Math.max(0, time - (e.shiftKey ? 1 : 1 / 30)));
      else if (e.key === "ArrowRight") pv.current?.seek(time + (e.shiftKey ? 1 : 1 / 30));
      else if (e.key.toLowerCase() === "c" && wordSel) cutWords();
    };
    window.addEventListener("keydown", h);
    return () => window.removeEventListener("keydown", h);
  });

  async function runStep(id: string) {
    if (saveT.current) { window.clearTimeout(saveT.current); saveT.current = null; if (plan) await put(`/projects/${projectId}/mt/plan`, { plan }).catch(() => {}); }
    try { await post(`/projects/${projectId}/mt/step/${id}`, {}); } catch (e: any) { toast(e.message, "err"); }
  }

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
                {d?.report && <button className="mt-rep" title="گزارش این مرحله" onClick={() => setReport(report === s.id ? null : s.id)}>ⓘ</button>}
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
      <div className="mt-mid">
        <Preview ref={pv} pid={projectId} view={view} plan={plan} time={time} onTime={setTime} version={version} output={out}
          pickPoint={pickZoom && sel?.track === "zooms" ? (x, y) => { const it = plan.zooms.find((z) => z.id === sel.id); if (it) onItem("zooms", { ...it, cx: x, cy: y, by: "user" }, true); setPickZoom(false); } : null} />
        <div className={`mt-side ${busy ? "locked" : ""}`}>
          <Inspector view={view} plan={plan} sel={sel} time={time} onItem={onItem} onDelete={onDelete} onPlan={onPlan}
            onSeek={(s) => pv.current?.seek(s)} pickZoom={pickZoom} setPickZoom={setPickZoom} />
        </div>
      </div>
      <div className="mt-bar">
        <span className="muted small" dir="ltr">{fmt(view.duration)} → <b>{fmt(view.total)}</b></span>
        <span className="muted small">{cutsOn.length} کات</span>
        <div className="grow" />
        <span className="muted small">افزودن در جای فعلی:</span>
        <button className="btn small ghost" onClick={() => addAt("cuts")}>✂ کات</button>
        <button className="btn small ghost" disabled={!wordSel} onClick={cutWords} title="کلمه‌ها را در نوار متن انتخاب کنید (کشیدن)، بعد C">✂ کات کلمه‌های انتخاب‌شده</button>
        <button className="btn small ghost" onClick={() => addAt("zooms")}>🔍 زوم</button>
        <button className="btn small ghost" onClick={() => addAt("chapters")}>▭ فصل</button>
        <button className="btn small ghost" onClick={() => addAt("cards")}>▤ کارت</button>
        <button className="btn small ghost" onClick={() => addAt("talk")}>👤 توضیح</button>
        <button className="btn small ghost" onClick={() => addAt("tcards")}>◧ کارت کناری</button>
        <button className="btn small ghost" onClick={() => addAt("broll")}>▣ بی‌رول</button>
        {plan.mg_file && <button className="btn small ghost" onClick={() => addAt("inserts")}>▶ درج ویدیو</button>}
        <button className="btn small ghost" title="Ctrl+Z" onClick={() => doUndo(false)}>↶</button>
        <button className="btn small ghost" title="Ctrl+Y" onClick={() => doUndo(true)}>↷</button>
      </div>
      <div className={busy ? "locked" : ""}>
        <Timeline view={view} plan={plan} time={time} onSeek={(s) => pv.current?.seek(s)} sel={sel} onSelect={setSel} onItem={onItem}
          onPlan={onPlan} peaks={peaks?.peaks || null} perSec={peaks?.per_sec || 50} wordSel={wordSel} onWordSel={setWordSel} />
      </div>
    </div>
  );
}

function StepReport({ id, r, onClose }: { id: string; r: any; onClose: () => void }) {
  const rows: [string, any][] = [];
  if (id === "sync") {
    rows.push(["اختلاف زمانی دوربین", `${r.global} ثانیه`], ["اطمینان", r.corr], ["پرش‌های سینک", (r.jumps || []).length ? r.jumps.map((x: number) => fmt(x)).join("، ") : "ندارد"], ["صورت پیدا شد", r.faces]);
    if (r.note) rows.push(["توجه", r.note]);
  } else if (id === "cut") {
    rows.push(["مدت", `${fmt(r.original)} → ${fmt(r.final)}`], ["کلمات", r.words], ["مکث‌های کوتاه‌شده", r.pauses_trimmed]);
    for (const [k, v] of Object.entries(r.cuts || {})) rows.push([reasonOf(k).label, v]);
    rows.push(["پیشنهاد (خاموش)", r.suggestions], ["پخش نمونه (محافظت‌شده)", r.protect]);
  } else if (id === "aicut") {
    rows.push(["موتور", r.engine]);
    if (r.map) rows.push(["کات تازه از گوش دادن", r.map.added], ["کات اشتباه برگردانده شد", r.map.rejected], ["پیشنهاد تأییدشده", r.map.applied]);
    rows.push(["اتصال‌های بررسی‌شده", r.joins_checked], ["اصلاح‌شده", r.joins_fixed], ["نیاز به بررسی شما", r.joins_flagged], ["مدت نهایی", fmt(r.final)]);
    if (r.note) rows.push(["توجه", r.note]);
  } else if (id === "enhance") {
    rows.push(["موتور", r.engine], ["تیتر", r.title || "—"], ["پایان اینترو", fmt(r.intro_end)], ["شروع اوترو", fmt(r.out_src)], ["بی‌رول", r.broll], ["زوم", r.zooms],
      ["فصل", r.chapters], ["کارت", r.cards], ["حالت توضیح", r.talk], ["درج ویدیو", r.inserts], ["پنجره عمودی", r.vert ? "دارد" : "ندارد"]);
  } else if (id === "render") {
    rows.push(["فایل", r.path], ["مدت", fmt(r.duration)], ["تکه‌ها", `${r.rendered} از ${r.chunks} دوباره ساخته شد`], ["بلندی کل", `${r.mix_lufs} LUFS`],
      ["صدای گوینده", `${r.voice_lufs} LUFS`], ["موزیک", r.music ? `${r.music_target_lufs} LUFS (${r.music_gain_db} dB)` : "ندارد"],
      ["فریم سیاه", (r.black_segments || []).length ? r.black_segments.join("، ") : "ندارد"], ["پایان صدا", r.tail_ok ? "کامل" : "بررسی کنید"]);
  }
  return (
    <div className="mt-report">
      <div className="row"><b>گزارش</b><div className="grow" /><button className="x" onClick={onClose}>✕</button></div>
      <table><tbody>{rows.map(([k, v]) => <tr key={k}><td>{k}</td><td dir="auto">{String(v ?? "—")}</td></tr>)}</tbody></table>
      {id === "render" && r.sheet && <img className="sheet-img" src={mediaUrl(r.sheet)} />}
    </div>
  );
}
