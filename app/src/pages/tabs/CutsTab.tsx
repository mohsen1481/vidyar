import { memo, useMemo, useState } from "react";
import { post } from "../../api";
import { useActiveIndex } from "../../hooks";
import { fmtTime, num, t } from "../../i18n";
import { useApp } from "../../store";
import { Btn, Card, Field, More, REASONS, Select, Toggle, reasonLabel } from "../../ui";
import type { Job, Removal } from "../../types";
import type { TabProps } from "../Editor";

const uid = () => Math.random().toString(36).slice(2, 10);

export function AutoEditCard({ p, busy, flush }: Pick<TabProps, "p" | "busy" | "flush">) {
  const { ensureWhisper, toast, settings } = useApp();
  const face = p.sources.find((s) => s.role === "face" && s.id !== p.master);
  const [opts, setOpts] = useState({ subtitles: false, script_detect: !!face, render: false });
  const [notes, setNotes] = useState(p.notes || "");
  async function run() {
    const w = await ensureWhisper();
    if (w === "cancel") return;
    await flush();
    await post<Job>(`/projects/${p.id}/auto`, { ...opts, director: true, notes }).catch((e) => toast(e.message, "err"));
  }
  return (
    <Card className="hero" title={"✨ " + t("ادیت کامل طبق سبک")}
      help={t("سینک، صدای ضبط صفحه، حذف تپق‌ها و سکوت‌ها با دقت کلمه، کراپ تسک‌بار، قاب‌ها، دنبال کردن صورت؛ سپس کارگردان هوشمند طبق سبک تدوین و توضیحات این ویدیو اینترو، موشن گرافیک، زوم‌ها و نکته‌ها را می‌سازد. فایل اصلی تغییر نمی‌کند.")}>
      <textarea rows={3} dir="auto" value={notes} onChange={(e) => setNotes(e.target.value)} placeholder={t("توضیحات مخصوص این ویدیو (اختیاری)؛ مثلاً از کدام جمله موشن گرافیک تمام‌صفحه شود یا در اینترو چه نشان داده شود.")} />
      <div className="checks">
        <Toggle value={opts.subtitles} onChange={(v) => setOpts({ ...opts, subtitles: v })} label={t("زیرنویس")} />
        {face && <Toggle value={opts.script_detect} onChange={(v) => setOpts({ ...opts, script_detect: v })} label={t("وقتی از روی متن (مثلاً ChatGPT) می‌خوانم، گوینده تمام‌صفحه شود")} />}
        <Toggle value={opts.render} onChange={(v) => setOpts({ ...opts, render: v })} label={t("در پایان خروجی نهایی بساز و کیفیت را بررسی کن")} />
      </div>
      {opts.script_detect && settings && <p className="muted small">{t("تشخیص خواندن متن از هوش مصنوعیِ تنظیم‌شده استفاده می‌کند.")}</p>}
      <div className="row end"><Btn kind="primary" busy={busy} onClick={run}>{p.cuts.done ? t("انجام دوباره") : t("شروع")}</Btn></div>
    </Card>
  );
}

export default function CutsTab(props: TabProps) {
  const { p, update, player, time, busy, flush } = props;
  const { toast } = useApp();
  const [sel, setSel] = useState<[number, number] | null>(null);
  const [filter, setFilter] = useState("all");
  const words = p.transcript?.words || [];
  const removals = p.cuts.removals;
  const trRef = useActiveIndex(words, time);
  const seekWord = useMemo(() => (s: number) => player.current?.seek(s), [player]);
  const removedWord = useMemo(() => {
    const en = removals.filter((r) => r.enabled);
    return words.map((w) => { const m = (w.s + w.e) / 2; return en.some((r) => m >= r.s && m <= r.e); });
  }, [words, removals]);

  if (!p.cuts.done) return <AutoEditCard p={p} busy={busy} flush={flush} />;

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

  return (
    <>
      <div className="chips">
        {counts.map(([k, n]) => {
          const on = removals.filter((r) => r.reason === k && r.enabled).length;
          return (
            <label key={k} className={`chip-t ${on ? "on" : ""}`} title={t("روشن/خاموش کردن همه کات‌های این نوع")}>
              <input type="checkbox" checked={on > 0} onChange={(e) => setReason(k, e.target.checked)} />
              <i style={{ background: REASONS[k].color }} />{reasonLabel(k)} <b>{num(on)}</b>
            </label>
          );
        })}
      </div>

      <div className="ai-cut">
        {p.cuts.ai_review?.ranges !== undefined
          ? <span className="ok small">✓ {t("کات‌ها را هوش مصنوعی جمله‌به‌جمله بازبینی کرد")} ({num(p.cuts.ai_review.removed_words)} {t("کلمه")})</span>
          : <span className="muted small">{t("کات‌ها فقط با قانون‌ها انجام شده‌اند")}</span>}
        <Btn className="small" busy={busy} onClick={async () => { await flush(); post(`/projects/${p.id}/cut-review`).catch((e) => toast(e.message, "err")); }}>🤖 {t("بازبینی کات‌ها با هوش مصنوعی")}</Btn>
      </div>

      <Card title={t("ادیت با متن")} help={t("بخشی از متن را با موس انتخاب کنید و «حذف» بزنید تا از ویدیو هم حذف شود. کلمات خط‌خورده حذف شده‌اند؛ برای برگرداندن، انتخابشان کنید و «بازگرداندن» بزنید. با کلیک روی هر کلمه به همان لحظه می‌روید.")}>
        {sel && (
          <div className="sel-bar">
            <span>{t("{n} کلمه", { n: num(sel[1] - sel[0] + 1) })}</span>
            <Btn kind="danger" className="small" onClick={cutSelection}>✂ {t("حذف")}</Btn>
            <Btn className="small" onClick={restoreSelection}>↺ {t("بازگرداندن")}</Btn>
            <Btn kind="ghost" className="small" onClick={() => player.current?.playRange(words[sel[0]].s - 0.5, words[sel[1]].e + 0.5)}>▶</Btn>
          </div>
        )}
        <div ref={trRef} className="transcript tall" onMouseUp={onMouseUp} dir="auto">
          {words.length === 0 && <p className="muted">{t("متنی استخراج نشده است.")}</p>}
          <WordList words={words} removed={removedWord} onSeek={seekWord} />
        </div>
      </Card>

      <More title={t("لیست همه کات‌ها") + ` (${num(removals.length)})`}>
        <select value={filter} onChange={(e) => setFilter(e.target.value)}>
          <option value="all">{t("همه")}</option>
          {counts.map(([k]) => <option key={k} value={k}>{reasonLabel(k)}</option>)}
        </select>
        <div className="cut-list">
          {list.map((r: Removal) => (
            <div key={r.id} className={`cut-row ${r.enabled ? "" : "off"}`}>
              <input type="checkbox" checked={r.enabled} onChange={() => toggle(r.id)} />
              <i style={{ background: REASONS[r.reason]?.color }} />
              <span className="cut-time" onClick={() => player.current?.seek(Math.max(0, r.s - 1))}>{fmtTime(r.s, true)}</span>
              <span className="cut-reason">{reasonLabel(r.reason)}</span>
              <span className="cut-text">{r.text}</span>
              <button className="x" title={t("پخش اطراف این کات")} onClick={() => player.current?.playRange(Math.max(0, r.s - 1.5), r.e + 1.5)}>▶</button>
            </div>
          ))}
        </div>
      </More>

      <More title={t("تنظیمات کات")}>
        <Field label={t("شدت کات")}>
          <Select value={p.cuts.settings.aggressiveness || "normal"} onChange={(v) => update((q) => { q.cuts.settings.aggressiveness = v; })} options={[
            { value: "gentle", label: t("ملایم") }, { value: "normal", label: t("معمولی") }, { value: "tight", label: t("فشرده (ریتم سریع)") },
          ]} />
        </Field>
        <Toggle value={p.cuts.settings.remove_fillers} onChange={(v) => update((q) => { q.cuts.settings.remove_fillers = v; })} label={t("حذف کلمات اضافه (اِ، اوم…)")} />
        <Toggle value={p.cuts.settings.remove_retakes} onChange={(v) => update((q) => { q.cuts.settings.remove_retakes = v; })} label={t("حذف تکرارها و برداشت‌های خراب")} />
        <Toggle value={p.cuts.settings.remove_stutters} onChange={(v) => update((q) => { q.cuts.settings.remove_stutters = v; })} label={t("حذف لکنت")} />
        <div className="row end gap">
          <Btn busy={busy} onClick={async () => { await flush(); post(`/projects/${p.id}/cuts`, { settings: p.cuts.settings }).catch((e) => toast(e.message, "err")); }}>↻ {t("کات دوباره")}</Btn>
        </div>
      </More>
      <More title={t("ادیت کامل خودکار دوباره")}>
        <AutoEditCard p={p} busy={busy} flush={flush} />
      </More>
    </>
  );
}

const WordList = memo(function WordList({ words, removed, onSeek }: { words: { w: string; s: number; e: number; p?: number }[]; removed: boolean[]; onSeek: (s: number) => void }) {
  return (
    <>
      {words.map((w, i) => (
        <span key={i} data-i={i} className={`w ${removed[i] ? "removed" : ""} ${(w.p ?? 1) < 0.45 ? "low" : ""}`}
          onClick={() => window.getSelection()?.isCollapsed && onSeek(w.s)}>
          {w.w}{" "}
        </span>
      ))}
    </>
  );
});
