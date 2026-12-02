import { useEffect, useState } from "react";
import { engineReady, get, openExternal, post } from "./api";
import { getLang, num, setLang, t } from "./i18n";
import { AppProvider, Page, useApp } from "./store";
import { Progress } from "./ui";
import Home from "./pages/Home";
import NewProject from "./pages/NewProject";
import Editor from "./pages/Editor";
import Styles from "./pages/Styles";
import Queue from "./pages/Queue";
import Settings from "./pages/Settings";
import HelpPage from "./pages/Help";
import Setup from "./pages/Setup";

const NAV: { id: Page; icon: string; label: string }[] = [
  { id: "home", icon: "🏠", label: "پروژه‌ها" },
  { id: "editor", icon: "✂️", label: "ویرایشگر" },
  { id: "styles", icon: "🎨", label: "سبک ادیت" },
  { id: "queue", icon: "📋", label: "صف کارها" },
  { id: "settings", icon: "⚙️", label: "تنظیمات" },
  { id: "help", icon: "❓", label: "راهنما" },
];

function Shell() {
  const { page, go, jobs, projectId, settings } = useApp();
  const [update, setUpdate] = useState<any>(null);
  const running = Object.values(jobs).filter((j) => j.status === "running" || j.status === "queued");

  useEffect(() => {
    get("/update/check").then((u) => u?.available && setUpdate(u)).catch(() => {});
  }, []);

  if (!settings) return <Splash />;
  return (
    <div className="app">
      <aside className="side">
        <div className="logo">
          <span className="logo-mark">▶</span> {t("ویدیار")}
        </div>
        <nav>
          {NAV.map((n) => (
            <button
              key={n.id}
              className={`nav ${page === n.id || (page === "new" && n.id === "home") ? "active" : ""}`}
              disabled={n.id === "editor" && !projectId}
              onClick={() => go(n.id)}
            >
              <span className="nav-i">{n.icon}</span>
              {t(n.label)}
              {n.id === "queue" && running.length > 0 && <span className="pill">{num(running.length)}</span>}
            </button>
          ))}
        </nav>
        <div className="side-foot">
          <button className="btn ghost small" onClick={() => go("new")}>
            ＋ {t("پروژه جدید")}
          </button>
          <select
            className="lang"
            value={getLang()}
            onChange={(e) => {
              setLang(e.target.value);
              location.reload();
            }}
          >
            <option value="fa">فارسی</option>
            <option value="en">English</option>
          </select>
        </div>
      </aside>
      <main className="main">
        {update && (
          <div className="banner">
            {t("نسخه جدید ویدیار آماده است")}: {update.latest}
            <button className="btn small primary" onClick={() => openExternal(update.url)}>
              {t("دانلود")}
            </button>
            <button className="btn small ghost" onClick={() => setUpdate(null)}>
              ✕
            </button>
          </div>
        )}
        {page === "setup" && <Setup />}
        {page === "home" && <Home />}
        {page === "new" && <NewProject />}
        {page === "editor" && <Editor />}
        {page === "styles" && <Styles />}
        {page === "queue" && <Queue />}
        {page === "settings" && <Settings />}
        {page === "help" && <HelpPage />}
      </main>
      {running.length > 0 && page !== "queue" && (
        <div className="dock" onClick={() => go("queue")}>
          {running.slice(0, 3).map((j) => (
            <div key={j.id} className="dock-item">
              <div className="dock-t">{j.title}</div>
              <Progress value={j.progress} label={j.message} />
            </div>
          ))}
        </div>
      )}
    </div>
  );
}

function Splash({ error }: { error?: string }) {
  return (
    <div className="splash">
      <div className="logo big">
        <span className="logo-mark">▶</span> {t("ویدیار")}
      </div>
      {error ? <p className="err">{error}</p> : <p className="muted">{t("در حال آماده‌سازی موتور پردازش…")}</p>}
      {!error && <span className="spin big" />}
    </div>
  );
}

export default function App() {
  const [state, setState] = useState<"loading" | "ok" | string>("loading");
  useEffect(() => {
    setLang(getLang());
    engineReady()
      .then(() => setState("ok"))
      .catch((e) => setState(String(e.message || e)));
  }, []);
  if (state === "loading") return <Splash />;
  if (state !== "ok") return <Splash error={state} />;
  return (
    <AppProvider>
      <Shell />
    </AppProvider>
  );
}

export { post };
