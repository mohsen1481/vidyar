import React, { useState } from "react";
import { t } from "./i18n";

export function Help({ text }: { text: string }) {
  const [open, setOpen] = useState(false);
  return (
    <span className="help" onMouseEnter={() => setOpen(true)} onMouseLeave={() => setOpen(false)} onClick={() => setOpen(!open)}>
      ؟{open && <span className="help-pop">{text}</span>}
    </span>
  );
}

export function Card({ title, help, children, actions, className = "" }: {
  title?: React.ReactNode; help?: string; children: React.ReactNode; actions?: React.ReactNode; className?: string;
}) {
  return (
    <section className={`card ${className}`}>
      {(title || actions) && (
        <header className="card-h">
          <h3>
            {title} {help && <Help text={help} />}
          </h3>
          <div className="row gap">{actions}</div>
        </header>
      )}
      {children}
    </section>
  );
}

export function Field({ label, help, children, inline = false }: { label: string; help?: string; children: React.ReactNode; inline?: boolean }) {
  return (
    <label className={`field ${inline ? "inline" : ""}`}>
      <span className="field-l">
        {label} {help && <Help text={help} />}
      </span>
      {children}
    </label>
  );
}

export function Toggle({ value, onChange, label, help }: { value: boolean; onChange: (v: boolean) => void; label: string; help?: string }) {
  return (
    <label className="toggle">
      <input type="checkbox" checked={!!value} onChange={(e) => onChange(e.target.checked)} />
      <span className="slider" />
      <span>
        {label} {help && <Help text={help} />}
      </span>
    </label>
  );
}

export function Select<T extends string>({ value, onChange, options }: { value: T; onChange: (v: T) => void; options: { value: T; label: string }[] }) {
  return (
    <select value={value} onChange={(e) => onChange(e.target.value as T)}>
      {options.map((o) => (
        <option key={o.value} value={o.value}>
          {o.label}
        </option>
      ))}
    </select>
  );
}

export function Progress({ value, label }: { value: number; label?: string }) {
  return (
    <div className="progress">
      <div className="progress-bar" style={{ width: `${Math.round(value * 100)}%` }} />
      {label && <span className="progress-l">{label}</span>}
    </div>
  );
}

export function Empty({ icon = "🎬", title, children }: { icon?: string; title: string; children?: React.ReactNode }) {
  return (
    <div className="empty">
      <div className="empty-i">{icon}</div>
      <h3>{title}</h3>
      {children}
    </div>
  );
}

export function Badge({ status, children }: { status: string; children: React.ReactNode }) {
  return <span className={`badge ${status}`}>{children}</span>;
}

export function Steps({ steps, current }: { steps: string[]; current: number }) {
  return (
    <div className="steps">
      {steps.map((s, i) => (
        <div key={s} className={`step ${i < current ? "done" : i === current ? "cur" : ""}`}>
          <span className="step-n">{i < current ? "✓" : i + 1}</span>
          {s}
        </div>
      ))}
    </div>
  );
}

export function Btn(props: React.ButtonHTMLAttributes<HTMLButtonElement> & { kind?: "primary" | "danger" | "ghost" | "small"; busy?: boolean }) {
  const { kind, busy, className = "", children, ...rest } = props;
  return (
    <button className={`btn ${kind || ""} ${className}`} disabled={busy || rest.disabled} {...rest}>
      {busy ? <span className="spin" /> : null}
      {children}
    </button>
  );
}

export function NumberInput({ value, onChange, step = 0.05, min, max }: { value: number; onChange: (v: number) => void; step?: number; min?: number; max?: number }) {
  return <input type="number" value={value} step={step} min={min} max={max} onChange={(e) => onChange(parseFloat(e.target.value))} />;
}

export const REASONS: Record<string, { label: string; color: string }> = {
  silence: { label: "سکوت", color: "#5b6b8c" },
  filler: { label: "کلمه اضافه", color: "#c98a1b" },
  retake: { label: "تکرار / برداشت خراب", color: "#d94a4a" },
  stutter: { label: "لکنت", color: "#b0549b" },
  deadair: { label: "شروع/پایان خالی", color: "#3d4a63" },
  manual: { label: "دستی", color: "#2f8f6b" },
  script: { label: "خواندن متن", color: "#6a4bd1" },
};

export const reasonLabel = (r: string) => t(REASONS[r]?.label || r);

export function More({ title, children, open = false }: { title: string; children: React.ReactNode; open?: boolean }) {
  return (
    <details className="more" open={open}>
      <summary>{title}</summary>
      <div className="more-b">{children}</div>
    </details>
  );
}

export function Segmented<T extends string>({ value, onChange, options }: { value: T; onChange: (v: T) => void; options: { value: T; label: string }[] }) {
  return (
    <div className="seg">
      {options.map((o) => (
        <button key={o.value} className={value === o.value ? "on" : ""} onClick={() => onChange(o.value)} type="button">{o.label}</button>
      ))}
    </div>
  );
}

export function Sheet({ title, onClose, children, wide = false }: { title: string; onClose: () => void; children: React.ReactNode; wide?: boolean }) {
  return (
    <div className="modal-bg" onMouseDown={(e) => e.target === e.currentTarget && onClose()}>
      <div className={`modal sheet ${wide ? "wide" : ""}`}>
        <div className="sheet-h">
          <h3>{title}</h3>
          <button className="x" onClick={onClose}>✕</button>
        </div>
        <div className="sheet-b">{children}</div>
      </div>
    </div>
  );
}

export function Caps({ caps }: { caps?: { text?: boolean; vision?: boolean; audio?: boolean } }) {
  if (!caps) return null;
  const items: [keyof typeof caps, string][] = [["text", "متن"], ["vision", "تصویر"], ["audio", "صدا"]];
  return (
    <span className="caps">
      {items.map(([k, l]) => <span key={k} className={`cap ${caps[k] ? "on" : ""}`}>{caps[k] ? "✓" : "✕"} {t(l)}</span>)}
    </span>
  );
}
