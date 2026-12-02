// i18n: Persian text is the source language and the lookup key.
// Other languages live in src/locales/<lang>.json as { "<Persian text>": "<translation>" }.
// Run `node scripts/extract-i18n.mjs` to collect every t("...") string into the locale files.
import en from "./locales/en.json";

type Dict = Record<string, string>;
const LOCALES: Record<string, Dict> = { en: en as Dict };
export const LANGS = [
  { id: "fa", name: "فارسی", dir: "rtl" },
  { id: "en", name: "English (به‌زودی کامل می‌شود)", dir: "ltr" },
];

let lang = localStorage.getItem("vidyar.lang") || "fa";

export function setLang(l: string) {
  lang = l;
  localStorage.setItem("vidyar.lang", l);
  const meta = LANGS.find((x) => x.id === l) || LANGS[0];
  document.documentElement.lang = l;
  document.documentElement.dir = meta.dir;
}

export function getLang() {
  return lang;
}

export function t(text: string, vars?: Record<string, string | number>): string {
  let out = lang === "fa" ? text : LOCALES[lang]?.[text] || text;
  if (vars) for (const [k, v] of Object.entries(vars)) out = out.split(`{${k}}`).join(String(v));
  return out;
}

const FA_DIGITS = "۰۱۲۳۴۵۶۷۸۹";
export function num(n: number | string): string {
  const s = String(n);
  return lang === "fa" ? s.replace(/\d/g, (d) => FA_DIGITS[+d]) : s;
}

export function fmtTime(sec: number, ms = false): string {
  if (!isFinite(sec)) sec = 0;
  const neg = sec < 0;
  sec = Math.abs(sec);
  const h = Math.floor(sec / 3600);
  const m = Math.floor((sec % 3600) / 60);
  const s = Math.floor(sec % 60);
  const f = Math.floor((sec % 1) * 10);
  const core = (h ? `${h}:${String(m).padStart(2, "0")}` : `${m}`) + `:${String(s).padStart(2, "0")}` + (ms ? `.${f}` : "");
  return num((neg ? "-" : "") + core);
}

export function fmtSize(mb: number): string {
  return mb >= 1024 ? `${num((mb / 1024).toFixed(1))} ${t("گیگابایت")}` : `${num(Math.round(mb))} ${t("مگابایت")}`;
}
