import { useEffect, useState } from "react";
import { del, get, mediaUrl } from "../api";
import { fmtTime, t } from "../i18n";
import { useApp } from "../store";
import { Btn, Empty } from "../ui";

export default function Home() {
  const { go, ask, onJobDone } = useApp();
  const [list, setList] = useState<any[] | null>(null);
  const load = () => get("/projects").then(setList);
  useEffect(() => {
    load();
    return onJobDone(() => load());
  }, []);

  async function remove(p: any) {
    const v = await ask(t("حذف پروژه"), <p>{t("پروژه «{name}» حذف شود؟ فایل‌های اصلی و خروجی‌ها پاک نمی‌شوند.", { name: p.name })}</p>, [
      { label: t("حذف"), kind: "danger", value: "yes" },
      { label: t("لغو"), kind: "ghost", value: "no" },
    ]);
    if (v === "yes") {
      await del(`/projects/${p.id}`);
      load();
    }
  }

  return (
    <div className="page">
      <div className="page-h">
        <h1>{t("پروژه‌ها")}</h1>
        <Btn kind="primary" onClick={() => go("new")}>＋ {t("پروژه جدید")}</Btn>
      </div>
      {list === null ? (
        <span className="spin big" />
      ) : list.length === 0 ? (
        <Empty title={t("هنوز پروژه‌ای ندارید")}>
          <p className="muted">{t("ویدیوی خود را بدهید؛ ویدیار تکه‌های اضافه را کات می‌کند، صدا را سینک می‌کند و زیرنویس می‌گذارد.")}</p>
          <Btn kind="primary" onClick={() => go("new")}>{t("ساخت اولین پروژه")}</Btn>
        </Empty>
      ) : (
        <div className="grid">
          {list.map((p) => (
            <div key={p.id} className="proj" onClick={() => go("editor", p.id)}>
              <div className="proj-thumb">
                <img src={mediaUrl(p.thumb)} onError={(e) => ((e.target as HTMLImageElement).style.opacity = "0")} />
                <span className="proj-dur">{fmtTime(p.duration)}</span>
              </div>
              <div className="proj-b">
                <b>{p.name}</b>
                <small className="muted">
                  {new Date((p.updated || 0) * 1000).toLocaleString("fa-IR")} {p.has_cuts ? "· " + t("کات شده") : ""}
                </small>
              </div>
              <button className="proj-del" title={t("حذف")} onClick={(e) => { e.stopPropagation(); remove(p); }}>🗑</button>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
