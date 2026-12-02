// Collects every t("...") string from src/ and adds missing keys to each locale file.
// Usage: node scripts/extract-i18n.mjs
import fs from "node:fs";
import path from "node:path";

const root = path.resolve(path.dirname(new URL(import.meta.url).pathname.replace(/^\/([A-Z]:)/, "$1")), "..");
const src = path.join(root, "src");
const keys = new Set();
const rx = /\bt\(\s*(["'`])((?:\\.|(?!\1).)*)\1/g;

function walk(dir) {
  for (const f of fs.readdirSync(dir)) {
    const p = path.join(dir, f);
    if (fs.statSync(p).isDirectory()) walk(p);
    else if (/\.(tsx?|jsx?)$/.test(f)) {
      const s = fs.readFileSync(p, "utf8");
      let m;
      while ((m = rx.exec(s))) keys.add(m[2]);
    }
  }
}
walk(src);

const locDir = path.join(src, "locales");
for (const f of fs.readdirSync(locDir)) {
  if (!f.endsWith(".json")) continue;
  const file = path.join(locDir, f);
  const data = JSON.parse(fs.readFileSync(file, "utf8"));
  let added = 0;
  for (const k of keys) if (!(k in data)) { data[k] = ""; added++; }
  fs.writeFileSync(file, JSON.stringify(data, null, 2) + "\n");
  console.log(`${f}: ${keys.size} keys, ${added} new (empty values fall back to Persian)`);
}
