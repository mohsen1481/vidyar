import { useRef } from "react";
import { fmtTime, t } from "../i18n";
import type { Project } from "../types";
import { REASONS, reasonLabel } from "../ui";

export default function Timeline({ p, time, onSeek, update }: {
  p: Project; time: number; onSeek: (t: number) => void; update: (fn: (p: Project) => void) => void;
}) {
  const ref = useRef<HTMLDivElement>(null);
  const dur = p.sources.find((s) => s.id === p.master)?.probe.duration || 1;
  const pct = (x: number) => `${(x / dur) * 100}%`;
  const pos = (e: React.MouseEvent) => {
    const r = ref.current!.getBoundingClientRect();
    // RTL layout: time still flows left -> right like every video editor
    return Math.max(0, Math.min(dur, ((e.clientX - r.left) / r.width) * dur));
  };
  const ticks = Array.from({ length: 11 }, (_, i) => (i * dur) / 10);
  return (
    <div className="timeline" dir="ltr">
      <div className="tl-ticks">
        {ticks.map((x, i) => <span key={i} style={{ left: pct(x) }}>{fmtTime(x)}</span>)}
      </div>
      <div ref={ref} className="tl-track" onMouseDown={(e) => onSeek(pos(e))}>
        <div className="tl-row cuts">
          {(p.cuts.done ? p.cuts.removals : []).map((r) => (
            <div
              key={r.id}
              className={`tl-cut ${r.enabled ? "" : "off"}`}
              style={{ left: pct(r.s), width: pct(Math.max(0.05, r.e - r.s)), background: REASONS[r.reason]?.color }}
              title={`${reasonLabel(r.reason)} ${fmtTime(r.s, true)}–${fmtTime(r.e, true)}${r.text ? " · " + r.text : ""}\n${t("کلیک راست: روشن/خاموش")}`}
              onContextMenu={(e) => {
                e.preventDefault();
                update((q) => {
                  const x = q.cuts.removals.find((y) => y.id === r.id);
                  if (x) x.enabled = !x.enabled;
                });
              }}
            />
          ))}
        </div>
        <div className="tl-row layers">
          {(p.motion || []).filter((m) => m.enabled !== false).map((m) => <div key={m.id} className="tl-mg" style={{ left: pct(m.s), width: pct(m.e - m.s) }} title={t("موشن گرافیک")} />)}
          {p.layout.face_ranges.map((r) => <div key={r.id} className="tl-face" style={{ left: pct(r.s), width: pct(r.e - r.s) }} title={t("تصویر گوینده تمام‌صفحه")} />)}
          {p.zooms.filter((z) => z.enabled !== false).map((z) => <div key={z.id} className="tl-zoom" style={{ left: pct(z.s), width: pct(z.e - z.s) }} title={t("زوم")} />)}
          {p.overlays.filter((o) => o.enabled !== false).map((o) => <div key={o.id} className="tl-ov" style={{ left: pct(o.s), width: pct(o.e - o.s) }} title={o.text || o.type} />)}
        </div>
        <div className="tl-head" style={{ left: pct(time) }} />
      </div>
      <div className="tl-legend" dir="rtl">
        {Object.entries(REASONS).slice(0, 5).map(([k, v]) => <span key={k}><i style={{ background: v.color }} />{t(v.label)}</span>)}
        <span><i className="lg-face" />{t("گوینده")}</span>
        <span><i className="lg-zoom" />{t("زوم")}</span>
        <span><i className="lg-ov" />{t("متن/تصویر")}</span>
        <span><i className="lg-mg" />{t("موشن گرافیک")}</span>
      </div>
    </div>
  );
}
