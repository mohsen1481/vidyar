import { memo, useMemo, useState } from "react";
import { useActiveIndex } from "../../hooks";
import { post } from "../../api";
import { fmtTime, num, t } from "../../i18n";
import { useApp } from "../../store";
import { Btn, Card, Field, Help, REASONS, Select, Toggle, reasonLabel } from "../../ui";
import type { Job, Removal } from "../../types";
import type { TabProps } from "../Editor";

const uid = () => Math.random().toString(36).slice(2, 10);

export default function CutsTab({ p, update, player, time, busy, flush }: TabProps) {
  const { ensureWhisper, toast, settings } = useApp();
  const pro = settings?.ui_mode === "pro";
  const [opts, setOpts] = useState({ subtitles: false, auto_zoom: false, script_detect: false, script_ai: true });
  const [filter, setFilter] = useState<string>("all");
  const [sel, setSel] = useState<[number, number] | null>(null);
  const words = p.transcript?.words || [];
  const face = p.sources.find((s) => s.role === "face" && s.id !== p.master);
  const removals = p.cuts.removals;
  const trRef = useActiveIndex(words, time);
  const seekWord = useMemo(() => (s: number) => player.current?.seek(s), [player]);

  const removedWord = useMemo(() => {
    const en = removals.filter((r) => r.enabled);
    return words.map((w) => {
      const m = (w.s + w.e) / 2;
      return en.some((r) => m >= r.s && m <= r.e);
    });
  }, [words, removals]);

  async function runAuto() {
    const w = await ensureWhisper();
    if (w === "cancel") return;
    await flush();
    await post<Job>(`/projects/${p.id}/auto`, opts).catch((e) => toast(e.message, "err"));
  }
  async function recut() {
    await flush();
    await post<Job>(`/projects/${p.id}/cuts`, { settings: p.cuts.settings }).catch((e) => toast(e.message, "err"));
  }

  function onMouseUp() {
    const s = window.getSelection();
    if (!s || s.isCollapsed) return setSel(null);
    const idx = (n: Node | null) => {
      let el = n as HTMLElement | null;
      while (el && !(el.dataset && el.dataset.i)) el = el.parentElement;
      return el ? +el.dataset.i! : -1;
    };
    const a = idx(s.anchorNode), b = idx(s.focusNode);
    if (a < 0 || b < 0) return setSel(null);
    setSel([Math.min(a, b), Math.max(a, b)]);
  }

  function cutSelection() {
    if (!sel) return;
    const [i, j] = sel;
    const prevE = i > 0 ? words[i - 1].e : 0;
    const nextS = j + 1 < words.length ? words[j + 1].s : words[j].e + 0.3;
    const s = Math.max(prevE + 0.02, words[i].s - 0.06);
    const e = Math.min(nextS - 0.02, words[j].e + 0.06);
    update((q) => {
      q.cuts.removals.push({ id: uid(), s, e, reason: "manual", enabled: true, text: words.slice(i, j + 1).map((w) => w.w).join(" ") });
      q.cuts.removals.sort((a, b) => a.s - b.s);
    }, true);
    setSel(null);
    window.getSelection()?.removeAllRanges();
  }

  function restoreSelection() {
    if (!sel) return;
    const s = words[sel[0]].s, e = words[sel[1]].e;
    update((q) => {
      q.cuts.removals = q.cuts.removals.filter((r) => !(r.reason === "manual" && r.e > s && r.s < e));
      q.cuts.removals.forEach((r) => { if (r.e > s && r.s < e) r.enabled = false; });
    }, true);
    setSel(null);
  }

  const setReason = (reason: string, enabled: boolean) => update((q) => q.cuts.removals.forEach((r) => { if (r.reason === reason) r.enabled = enabled; }), true);
  const toggle = (id: string) => update((q) => { const r = q.cuts.removals.find((x) => x.id === id); if (r) r.enabled = !r.enabled; });
  const counts = Object.keys(REASONS).map((k) => [k, removals.filter((r) => r.reason === k).length] as const).filter(([, n]) => n);
  const list = removals.filter((r) => filter === "all" || r.reason === filter);

  if (!p.cuts.done) {
    return (
      <Card title={t("ادیت خودکار")} help={t("ویدیار متن ویدیو را با زمان دقیق هر کلمه استخراج می‌کند، سکوت‌ها، تکرارها، برداشت‌های خراب و کلمات اضافه را پیدا می‌کند و کات می‌زند. هیچ تغییری روی فایل اصلی انجام نمی‌شود.")}>
        <Toggle value={opts.subtitles} onChange={(v) => setOpts({ ...opts, subtitles: v })} label={t("زیرنویس هم ساخته شود")} />
        <Toggle value={opts.auto_zoom} onChange={(v) => setOpts({ ...opts, auto_zoom: v })} label={t("زوم خودکار روی بخش‌های فعال صفحه")} />
        {face && <Toggle value={opts.script_detect} onChange={(v) => setOpts({ ...opts, script_detect: v })} label={t("تشخیص بخش‌های خواندن متن (با هوش مصنوعی بینایی)")} />}
        <div className="row end"><Btn kind="primary" busy={busy} onClick={runAuto}>✨ {t("شروع ادیت خودکار")}</Btn></div>
      </Card>
    );
  }

  return (
    <>
      <Card title={t("خلاصه کات‌ها")} help={t("هر نوع کات را می‌توانید یکجا روشن یا خاموش کنید. روی نوار زمان هم با کلیک راست، هر کات جداگانه روشن/خاموش می‌شود.")}>
        <div className="reason-grid">
          {counts.map(([k, n]) => {
            const on = removals.filter((r) => r.reason === k && r.enabled).length;
            return (
              <div key={k} className="reason">
                <i style={{ background: REASONS[k].color }} />
                <span>{reasonLabel(k)}</span>
                <b>{num(on)}/{num(n)}</b>
                <input type="checkbox" checked={on > 0} onChange={(e) => setReason(k, e.target.checked)} />
              </div>
            );
          })}
        </div>
      </Card>

      <Card title={t("ادیت با متن")} help={t("مثل ادیت متن: بخشی از متن را با موس انتخاب کنید و «حذف» بزنید تا از ویدیو هم حذف شود. کلمات خط‌خورده حذف شده‌اند؛ برای برگرداندن، انتخابشان کنید و «بازگرداندن» بزنید. روی هر کلمه کلیک کنید تا به آن نقطه بروید.")}>
        {sel && (
          <div className="sel-bar">
            <span>{t("{n} کلمه انتخاب شد", { n: num(sel[1] - sel[0] + 1) })}</span>
            <Btn kind="danger" className="small" onClick={cutSelection}>✂ {t("حذف")}</Btn>
            <Btn className="small" onClick={restoreSelection}>↺ {t("بازگرداندن")}</Btn>
            <Btn kind="ghost" className="small" onClick={() => player.current?.playRange(words[sel[0]].s - 0.5, words[sel[1]].e + 0.5)}>▶</Btn>
          </div>
        )}
        <div ref={trRef} className="transcript" onMouseUp={onMouseUp} dir="auto">
          {words.length === 0 && <p className="muted">{t("متنی استخراج نشده است.")}</p>}
          <WordList words={words} removed={removedWord} onSeek={seekWord} />
        </div>
      </Card>

      <Card
        title={t("لیست کات‌ها")}
        actions={
          <select value={filter} onChange={(e) => setFilter(e.target.value)}>
            <option value="all">{t("همه")}</option>
            {counts.map(([k]) => <option key={k} value={k}>{reasonLabel(k)}</option>)}
          </select>
        }
      >
        <div className="cut-list">
          {list.map((r: Removal) => (
            <div key={r.id} className={`cut-row ${r.enabled ? "" : "off"}`}>
              <input type="checkbox" checked={r.enabled} onChange={() => toggle(r.id)} />
              <i style={{ background: REASONS[r.reason]?.color }} />
              <span className="cut-time" onClick={() => player.current?.seek(Math.max(0, r.s - 1))}>{fmtTime(r.s, true)}</span>
              <span className="cut-reason">{reasonLabel(r.reason)}</span>
              <span className="cut-len">{num((r.e - r.s).toFixed(1))}s</span>
              <span className="cut-text">{r.text}</span>
              <button className="x" title={t("پخش اطراف این کات")} onClick={() => player.current?.playRange(Math.max(0, r.s - 1.5), r.e + 1.5)}>▶</button>
              {r.reason === "manual" && <button className="x" onClick={() => update((q) => { q.cuts.removals = q.cuts.removals.filter((x) => x.id !== r.id); })}>✕</button>}
            </div>
          ))}
        </div>
      </Card>

      <Card title={t("تنظیمات کات")} help={t("بعد از تغییر، «کات دوباره» را بزنید. کات‌های دستی شما حفظ می‌شوند.")}>
        <Field label={t("شدت کات")}>
          <Select
            value={p.cuts.settings.aggressiveness || "normal"}
            onChange={(v) => update((q) => { q.cuts.settings.aggressiveness = v; })}
            options={[
              { value: "gentle", label: t("ملایم (مکث‌های طبیعی بیشتر)") },
              { value: "normal", label: t("معمولی") },
              { value: "tight", label: t("فشرده (ریتم سریع)") },
              ...(pro ? [{ value: "custom", label: t("سفارشی") }] : []),
            ]}
          />
        </Field>
        <Toggle value={p.cuts.settings.remove_fillers} onChange={(v) => update((q) => { q.cuts.settings.remove_fillers = v; })} label={t("حذف کلمات اضافه (اِ، اوم، …)")} />
        <Toggle value={p.cuts.settings.remove_retakes} onChange={(v) => update((q) => { q.cuts.settings.remove_retakes = v; })} label={t("حذف تکرارها و برداشت‌های خراب (آخرین نسخه می‌ماند)")} />
        <Toggle value={p.cuts.settings.remove_stutters} onChange={(v) => update((q) => { q.cuts.settings.remove_stutters = v; })} label={t("حذف لکنت و کلمات تکراری")} />
        <Toggle value={p.cuts.settings.trim_dead_air} onChange={(v) => update((q) => { q.cuts.settings.trim_dead_air = v; })} label={t("حذف شروع و پایان خالی")} />
        {pro && p.cuts.settings.aggressiveness === "custom" && (
          <div className="grid2">
            {[["silence_min", "حداقل سکوت برای کات (ثانیه)"], ["keep_pause", "مکثی که باقی می‌ماند"], ["pad_before", "فاصله قبل از کلمه"], ["pad_after", "فاصله بعد از کلمه"]].map(([k, l]) => (
              <Field key={k} label={t(l)}>
                <input type="number" step={0.02} value={p.cuts.settings[k]} onChange={(e) => update((q) => { q.cuts.settings[k] = +e.target.value; })} />
              </Field>
            ))}
          </div>
        )}
        <div className="row end gap">
          <Btn busy={busy} onClick={recut}>↻ {t("کات دوباره")}</Btn>
        </div>
      </Card>

      <LayoutCard p={p} update={update} player={player} time={time} busy={busy} flush={flush} />
    </>
  );
}

function LayoutCard({ p, update, player, time, busy, flush }: Pick<TabProps, "p" | "update" | "player" | "time" | "busy" | "flush">) {
  const { toast } = useApp();
  const face = p.sources.find((s) => s.role === "face" && s.id !== p.master);
  const [mark, setMark] = useState<number | null>(null);
  if (!face) return null;
  const L = p.layout;
  async function detect(useAi: boolean) {
    await flush();
    await post(`/projects/${p.id}/script-detect`, useAi ? { use_ai: true } : { ref_time: player.current?.time() || time }).catch((e) => toast(e.message, "err"));
  }
  return (
    <Card title={t("چیدمان تصویر (صفحه + گوینده)")} help={t("تعیین کنید تصویر گوینده کجا و چطور نمایش داده شود. در «بخش‌های گوینده تمام‌صفحه»، به‌جای صفحه، فقط گوینده دیده می‌شود (مثلاً وقتی از روی متن ChatGPT می‌خوانید).")}>
      <Field label={t("حالت")}>
        <Select value={L.mode} onChange={(v) => update((q) => { q.layout.mode = v; })} options={[
          { value: "pip", label: t("صفحه + گوینده در گوشه") },
          { value: "side", label: t("کنار هم (صفحه چپ، گوینده راست)") },
          { value: "screen", label: t("فقط صفحه") },
          { value: "face", label: t("فقط گوینده") },
        ]} />
      </Field>
      {L.mode === "pip" && (
        <div className="grid3">
          <Field label={t("گوشه")}>
            <Select value={L.pip.corner} onChange={(v) => update((q) => { q.layout.pip.corner = v; })} options={[
              { value: "bottom-right", label: t("پایین راست") }, { value: "bottom-left", label: t("پایین چپ") },
              { value: "top-right", label: t("بالا راست") }, { value: "top-left", label: t("بالا چپ") },
            ]} />
          </Field>
          <Field label={t("شکل")}>
            <Select value={L.pip.shape} onChange={(v) => update((q) => { q.layout.pip.shape = v; })} options={[
              { value: "rounded", label: t("مستطیل گرد") }, { value: "circle", label: t("دایره") }, { value: "square", label: t("مربع") }, { value: "wide", label: "16:9" },
            ]} />
          </Field>
          <Field label={t("اندازه")}>
            <input type="range" min={0.12} max={0.45} step={0.01} value={L.pip.size} onChange={(e) => update((q) => { q.layout.pip.size = +e.target.value; })} />
          </Field>
        </div>
      )}
      <h4>{t("بخش‌های گوینده تمام‌صفحه")}</h4>
      <div className="row gap wrap">
        {mark === null ? (
          <Btn className="small" onClick={() => setMark(time)}>⟦ {t("شروع از اینجا")}</Btn>
        ) : (
          <Btn className="small" kind="primary" onClick={() => {
            const s = Math.min(mark, time), e = Math.max(mark, time);
            if (e - s > 0.3) update((q) => { q.layout.face_ranges.push({ id: uid(), s, e }); q.layout.face_ranges.sort((a, b) => a.s - b.s); }, true);
            setMark(null);
          }}>⟧ {t("پایان در اینجا")} ({fmtTime(mark)})</Btn>
        )}
        <Btn className="small" busy={busy} onClick={() => detect(false)}>🎯 {t("این فریم صفحه متن است؛ مشابه‌ها را پیدا کن")}</Btn>
        <Btn className="small" busy={busy} onClick={() => detect(true)}>🤖 {t("تشخیص با هوش مصنوعی")}</Btn>
        <Help text={t("روش اول: ویدیو را روی لحظه‌ای ببرید که صفحه ChatGPT (یا متنی که می‌خوانید) دیده می‌شود و دکمه را بزنید؛ همه لحظه‌های مشابه پیدا می‌شوند. روش دوم با مدل بینایی (لوکال یا API) خودکار تشخیص می‌دهد.")} />
      </div>
      <div className="range-list">
        {L.face_ranges.map((r) => (
          <span key={r.id} className="chip">
            <a onClick={() => player.current?.seek(r.s)}>{fmtTime(r.s)}–{fmtTime(r.e)}</a>
            {r.auto && <small> ({t("خودکار")})</small>}
            <button onClick={() => update((q) => { q.layout.face_ranges = q.layout.face_ranges.filter((x) => x.id !== r.id); })}>✕</button>
          </span>
        ))}
      </div>
    </Card>
  );
}

const WordList = memo(function WordList({ words, removed, onSeek }: { words: { w: string; s: number; e: number; p?: number }[]; removed: boolean[]; onSeek: (s: number) => void }) {
  return (
    <>
      {words.map((w, i) => (
        <span
          key={i}
          data-i={i}
          className={`w ${removed[i] ? "removed" : ""} ${(w.p ?? 1) < 0.45 ? "low" : ""}`}
          onClick={() => window.getSelection()?.isCollapsed && onSeek(w.s)}
        >
          {w.w}{" "}
        </span>
      ))}
    </>
  );
});
