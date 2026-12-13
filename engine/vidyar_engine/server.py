"""HTTP API used by the desktop UI (localhost only, token protected)."""
from __future__ import annotations

import asyncio
import json
import logging
import os
import queue
import subprocess
import sys
from pathlib import Path
from typing import Any

import requests
from fastapi import Body, FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, StreamingResponse

from . import (GITHUB_REPO, __version__, catalog, config, deps, features, hardware, llm, nle_export, pipeline, project,
               qc, recipe as recipe_mod, reels, render, screen, secrets_store, smart, style_ref, subtitles, textrender,
               transcribe)
from .cutter import TimeMap
from .ffmpeg_utils import ffmpeg_info, popen_kwargs, reset_cache, thumbnail
from .jobs import MANAGER, UserError

log = logging.getLogger("vidyar.server")
TOKEN = os.environ.get("VIDYAR_TOKEN", "dev")

app = FastAPI(title="Vidyar Engine", version=__version__)
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])


@app.middleware("http")
async def auth(request: Request, call_next):
    if request.method == "OPTIONS" or request.url.path == "/health":
        return await call_next(request)
    tok = request.headers.get("x-token") or request.query_params.get("token")
    if tok != TOKEN:
        return JSONResponse({"error": "unauthorized"}, status_code=401)
    try:
        return await call_next(request)
    except UserError as e:
        return JSONResponse({"error": str(e), "user": True}, status_code=400)


@app.exception_handler(UserError)
async def user_error(_: Request, exc: UserError):
    return JSONResponse({"error": str(exc), "user": True}, status_code=400)


def job_out(j) -> dict:
    return j.to_dict()


# ------------------------------------------------------------------ system

@app.get("/health")
def health():
    return {"ok": True, "version": __version__}


@app.get("/app/info")
def app_info():
    return {"version": __version__, "data_dir": str(config.data_dir()), "platform": sys.platform,
            "ffmpeg": ffmpeg_info(), "features": features.info(), "repo": GITHUB_REPO}


@app.get("/update/check")
def update_check():
    try:
        r = requests.get(f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest", timeout=8)
        if not r.ok:
            return {"available": False}
        tag = r.json().get("tag_name", "").lstrip("v")

        def v(x):
            return [int(p) if p.isdigit() else 0 for p in x.split(".")]
        return {"available": v(tag) > v(__version__), "latest": tag, "current": __version__,
                "url": r.json().get("html_url"), "notes": r.json().get("body", "")[:2000]}
    except Exception:
        return {"available": False}


@app.get("/hardware")
def hw(refresh: bool = False):
    if refresh:
        hardware.detect.cache_clear()
    info = hardware.detect()
    return {"info": info, "recommended_whisper": catalog.recommended_whisper(info)}


@app.get("/deps")
def deps_list():
    return deps.list_all()


@app.post("/deps/{item_id}/install")
def deps_install(item_id: str):
    j = MANAGER.submit("install", f"نصب {item_id}", lambda job: deps.install(item_id, job))
    return job_out(j)


@app.delete("/deps/{item_id}")
def deps_remove(item_id: str):
    return deps.uninstall(item_id)


@app.get("/settings")
def get_settings():
    return config.load_settings()


@app.put("/settings")
def put_settings(body: dict = Body(...)):
    s = config.save_settings(body)
    reset_cache()
    return s


@app.get("/secrets")
def get_secrets():
    return secrets_store.status()


@app.put("/secrets/{name}")
def put_secret(name: str, body: dict = Body(...)):
    secrets_store.set_secret(name, body.get("value", ""))
    return secrets_store.status()


@app.delete("/secrets/{name}")
def del_secret(name: str):
    secrets_store.delete_secret(name)
    return secrets_store.status()


@app.get("/llm/providers")
def llm_providers():
    return {"llm": catalog.LLM_PROVIDERS, "stt": catalog.STT_PROVIDERS, "ollama": deps.ollama_status(),
            "lmstudio": deps.lmstudio_status()}


@app.get("/llm/models")
def llm_models(provider: str):
    return {"models": llm.list_models(provider)}


@app.post("/llm/test")
def llm_test(body: dict = Body(...)):
    return llm.test(body.get("provider"), body.get("model"))


@app.get("/ai/status")
def ai_status():
    return llm.configured()


@app.get("/textengine")
def text_engine():
    return textrender.status()


@app.get("/brand/status")
def brand_status():
    b = config.load_settings()["brand"]
    keys = ["logo", "intro", "music", "bell_sound", "like_icon", "bell_icon", "cursor_icon"]
    return {k: {"path": b.get(k, ""), "ok": bool(b.get(k)) and Path(b.get(k, "")).exists()} for k in keys}


@app.get("/recipes")
def recipes():
    return recipe_mod.list_recipes()


@app.put("/recipes/{rid}")
def put_recipe(rid: str, body: dict = Body(...)):
    body["id"] = rid
    return recipe_mod.save(body)


@app.delete("/recipes/{rid}")
def del_recipe(rid: str):
    recipe_mod.reset(rid)
    return recipe_mod.list_recipes()


@app.get("/features")
def feats():
    return features.info()


# ------------------------------------------------------------------ jobs & events

@app.get("/jobs")
def jobs():
    return MANAGER.list()


@app.get("/jobs/{jid}")
def job(jid: str):
    j = MANAGER.get(jid)
    if not j:
        raise HTTPException(404)
    return job_out(j)


@app.post("/jobs/{jid}/cancel")
def job_cancel(jid: str):
    return {"ok": MANAGER.cancel(jid)}


@app.get("/events")
async def events(request: Request):
    q = MANAGER.subscribe()

    async def gen():
        try:
            yield "retry: 2000\n\n"
            while True:
                if await request.is_disconnected():
                    break
                try:
                    item = await asyncio.to_thread(q.get, True, 15)
                    yield f"data: {json.dumps(item, ensure_ascii=False)}\n\n"
                except queue.Empty:
                    yield ": ping\n\n"
        finally:
            MANAGER.unsubscribe(q)

    return StreamingResponse(gen(), media_type="text/event-stream", headers={"Cache-Control": "no-cache"})


# ------------------------------------------------------------------ projects

@app.get("/projects")
def projects():
    return project.list_projects()


@app.post("/projects")
def create_project(body: dict = Body(...)):
    missing = deps.missing_for("core")
    if missing:
        raise UserError("FFmpeg نصب نیست. اول از صفحه راه‌اندازی آن را نصب کنید.")
    p = pipeline.create_project(body.get("name", ""), body.get("files", []), body.get("assets", []),
                                body.get("notes", ""), body.get("recipe"))
    if body.get("media") or body.get("style_ref"):
        from .mt import media
        if body.get("media"):
            media.add_to_pool(p, body["media"])
        if body.get("style_ref"):
            media.P.ensure(p)["style_ref"] = str(body["style_ref"])
        project.save(p)
    return p


@app.get("/projects/{pid}")
def get_project(pid: str):
    return project.load(pid)


@app.put("/projects/{pid}")
def put_project(pid: str, body: dict = Body(...)):
    if body.get("id") != pid:
        raise UserError("شناسه پروژه نادرست است")
    return project.save(body, snapshot=bool(body.pop("_snapshot", False)))


@app.delete("/projects/{pid}")
def del_project(pid: str):
    project.delete(pid)
    return {"ok": True}


@app.get("/projects/{pid}/history")
def proj_history(pid: str):
    return project.history(pid)


@app.post("/projects/{pid}/restore/{snap}")
def proj_restore(pid: str, snap: str):
    return project.restore(pid, snap)


@app.post("/projects/{pid}/assets")
def add_assets(pid: str, body: dict = Body(...)):
    import uuid

    def f(p):
        for path in body.get("paths", []):
            if any(a["path"] == path for a in p["assets"]):
                continue
            p["assets"].append({"id": uuid.uuid4().hex[:8], "path": path, "name": Path(path).name, "kind": pipeline.kind_of(path)})
        if body.get("as_music"):  # the picked file becomes this project's background music
            a = next((a for a in p["assets"] if a["path"] == (body.get("paths") or [""])[0]), None)
            if a:
                p["music"] = {"enabled": True, "asset": a["id"]}
    return project.update(pid, f)


@app.post("/projects/{pid}/roles")
def set_roles(pid: str, body: dict = Body(...)):
    def f(p):
        for r in body.get("sources", []):
            s = project.source(p, r["id"])
            if s:
                s["role"] = r["role"]
        if body.get("master"):
            p["master"] = body["master"]
        else:
            scr = project.role_source(p, "screen") or project.role_source(p, "main")
            if scr:
                p["master"] = scr["id"]
        if body.get("audio_source"):
            p["audio_source"] = body["audio_source"]
            p["audio_locked"] = True
    return project.update(pid, f)


def _pjob(pid: str, kind: str, title: str, fn, heavy: bool = True):
    project.load(pid)  # validate
    return job_out(MANAGER.submit(kind, title, lambda job: fn(project.load(pid), job), project_id=pid, heavy=heavy))


@app.post("/projects/{pid}/auto")
def auto(pid: str, body: dict = Body(default={})):
    return _pjob(pid, "auto", "ادیت خودکار", lambda p, j: pipeline.auto_edit(p, j, body))


@app.post("/projects/{pid}/proxies")
def proxies(pid: str):
    return _pjob(pid, "proxy", "ساخت پیش‌نمایش سبک", lambda p, j: (pipeline.ensure_proxies(p, j), None)[1])


@app.post("/projects/{pid}/sync")
def do_sync(pid: str):
    return _pjob(pid, "sync", "هماهنگ‌سازی دو ویدیو", lambda p, j: pipeline.do_sync(p, j).get("sync"))


@app.post("/projects/{pid}/transcribe")
def do_transcribe(pid: str, body: dict = Body(default={})):
    return _pjob(pid, "transcribe", "تبدیل گفتار به متن",
                 lambda p, j: {"words": len(pipeline.do_transcribe(p, j, body.get("opts"), body.get("force", False))["transcript"]["words"])})


@app.post("/projects/{pid}/cuts")
def do_cuts(pid: str, body: dict = Body(default={})):
    def run(p, j):
        if not p.get("transcript"):
            p = pipeline.do_transcribe(p, j.sub(0, 0.8))
            j = j.sub(0.8, 1.0)
        return pipeline.do_cuts(p, j, body.get("settings"))["cuts"].get("stats")
    return _pjob(pid, "cuts", "کات خودکار", run)


@app.post("/projects/{pid}/subtitles")
def make_subs(pid: str, body: dict = Body(default={})):
    return _pjob(pid, "subtitles", "ساخت زیرنویس", lambda p, j: {"cues": len(pipeline.do_subtitles(p, j, body.get("style"))["subtitles"]["cues"])})


@app.post("/projects/{pid}/subtitles/correct")
def subs_correct(pid: str, body: dict = Body(default={})):
    return _pjob(pid, "subtitles", "اصلاح زیرنویس با هوش مصنوعی", lambda p, j: smart.correct_subtitles(p, j, body.get("glossary", "")), heavy=False)


@app.post("/projects/{pid}/subtitles/translate")
def subs_translate(pid: str, body: dict = Body(...)):
    return _pjob(pid, "subtitles", f"ترجمه زیرنویس به {body.get('target')}", lambda p, j: smart.translate_subtitles(p, j, body["target"]), heavy=False)


@app.post("/projects/{pid}/subtitles/export")
def subs_export(pid: str, body: dict = Body(default={})):
    p = project.load(pid)
    fmt = body.get("fmt", "srt")
    lang = body.get("lang") or p["subtitles"].get("language", "fa")
    cues = p["subtitles"]["cues"] if lang == p["subtitles"].get("language", "fa") else p["subtitles"]["translations"].get(lang, [])
    info = project.master(p)["probe"]
    keep = render.project_keep(p, info, render.target_fps(info))
    out = subtitles.cues_to_output(cues, TimeMap(keep))
    st = p["subtitles"].get("style", {})
    if fmt == "vtt":
        data = subtitles.to_vtt(out, int(st.get("max_chars", 42)), int(st.get("max_lines", 2)))
    elif fmt == "ass":
        W, H = render.canvas_for(info, 1080)
        doc = subtitles.AssDoc(W, H)
        subtitles.add_subtitles(doc, out, st, H / 1080)
        data = doc.render()
    else:
        data = subtitles.to_srt(out, int(st.get("max_chars", 42)), int(st.get("max_lines", 2)))
    m = project.master(p)
    dest = Path(body.get("dest") or Path(p["export"].get("output_dir") or Path(m["path"]).parent) / f"{Path(m['path']).stem}_{lang}.{fmt}")
    dest.write_text(data, "utf-8-sig" if fmt == "srt" else "utf-8")
    return {"path": str(dest)}


@app.post("/projects/{pid}/script-detect")
def script_detect(pid: str, body: dict = Body(default={})):
    return _pjob(pid, "script", "تشخیص بخش‌های خواندن متن",
                 lambda p, j: {"ranges": smart.detect_script_reading(p, j, body.get("ref_time"), body.get("use_ai", False))["layout"]["face_ranges"]})


@app.post("/projects/{pid}/autozoom")
def autozoom(pid: str, body: dict = Body(default={})):
    return _pjob(pid, "zoom", "زوم خودکار", lambda p, j: {"zooms": len(smart.auto_zoom(p, j, float(body.get("per_min", 2.0)), float(body.get("scale", 1.7)))["zooms"])})


@app.post("/projects/{pid}/ai-edit")
def ai_edit(pid: str, body: dict = Body(default={})):
    return _pjob(pid, "ai_edit", "ادیت هوشمند با هوش مصنوعی",
                 lambda p, j: smart.ai_edit_plan(p, j, body.get("instructions", ""), body.get("vision", True)), heavy=False)


@app.post("/projects/{pid}/render")
def do_render(pid: str, body: dict = Body(default={})):
    preview = bool(body.get("preview"))

    def run(p, j):
        res = render.render(p, j, preview=preview)
        if not preview:
            project.update(pid, lambda q: q.setdefault("renders", []).append(res))
        return res
    return _pjob(pid, "render", "پیش‌نمایش سریع" if preview else "خروجی نهایی", run)


@app.post("/projects/{pid}/lipsync")
def lipsync(pid: str):
    from . import avsync

    def run(p, j):
        out = avsync.verify_and_fix(p, j)
        project.save(p)
        return out
    return _pjob(pid, "sync", "بررسی هماهنگی لب و صدا", run)


@app.post("/projects/{pid}/cut-review")
def cut_review(pid: str):
    from . import cutreview

    def run(p, j):
        res = cutreview.review(p, j)
        project.save(p, snapshot=True)
        return res
    return _pjob(pid, "cuts", "بازبینی کات‌ها با هوش مصنوعی", run, heavy=False)


@app.post("/projects/{pid}/director")
def run_director(pid: str, body: dict = Body(default={})):
    from . import director
    return _pjob(pid, "director", "کارگردان هوشمند (ادیت طبق قالب)",
                 lambda p, j: director.direct(p, j, body.get("notes"), body.get("use_ai", True)), heavy=False)


@app.post("/projects/{pid}/recipe/{rid}")
def set_recipe(pid: str, rid: str):
    return project.update(pid, lambda p: recipe_mod.apply_to_project(p, recipe_mod.get(rid)))


@app.post("/projects/{pid}/taskbar")
def detect_taskbar(pid: str):
    def f(p):
        p.setdefault("screen", {})["taskbar_auto"] = None
    p = project.update(pid, f)
    return pipeline.ensure_taskbar(p)["screen"]


@app.get("/projects/{pid}/screen-preview")
def screen_preview(pid: str, t: float = 5.0):
    p = project.load(pid)
    m = project.master(p)
    sc = p.get("screen") or {}
    info = m["probe"]
    W, H = render.canvas_for(info, 720)
    out = project.cache_dir(pid) / "screen_preview.jpg"
    screen.preview_frame(m["path"], min(t, info["duration"] * 0.9), W, H, screen.taskbar_px(p, info.get("height", 1080)),
                         info.get("height", 1080), config.load_settings()["brand"]["colors"], float(sc.get("margin", 0.04)),
                         int(int(sc.get("radius", 26)) * H / 1080), out)
    return FileResponse(str(out), media_type="image/jpeg", headers={"Cache-Control": "no-store"})


@app.post("/projects/{pid}/finalize")
def finalize(pid: str, body: dict = Body(default={})):
    from . import review
    return _pjob(pid, "render", "بازبینی کامل و خروجی نهایی",
                 lambda p, j: review.finalize(p, j, body.get("use_ai"), body.get("rounds")))


@app.post("/projects/{pid}/qc")
def run_qc(pid: str, body: dict = Body(default={})):
    def run(p, j):
        rr = next((r for r in reversed(p.get("renders", [])) if not r.get("preview") and Path(r["path"]).exists()), None)
        if not rr:
            raise UserError("اول یک خروجی نهایی بسازید.")
        rep = qc.check(p, rr, j, body.get("use_ai", True))
        project.update(pid, lambda q: q.__setitem__("qc", rep))
        return {"score": rep["score"], "issues": len(rep["issues"])}
    return _pjob(pid, "qc", "بررسی کیفیت", run)


@app.post("/projects/{pid}/qc/fix")
def fix_qc(pid: str):
    def run(p, j):
        from . import review
        return review.finalize(p, j)
    return _pjob(pid, "render", "اصلاح و رندر دوباره", run)


@app.post("/projects/{pid}/export-nle")
def export_nle(pid: str, body: dict = Body(default={})):
    path = nle_export.export(project.load(pid), body.get("fmt", "xml"))
    return {"path": str(path)}


@app.post("/projects/{pid}/youtube")
def yt_meta(pid: str, body: dict = Body(default={})):
    return _pjob(pid, "youtube", "فصل‌ها و متن یوتیوب", lambda p, j: smart.youtube_meta(p, j, body.get("use_ai", True)), heavy=False)


@app.post("/projects/{pid}/reels/suggest")
def reels_suggest(pid: str, body: dict = Body(default={})):
    return _pjob(pid, "reels", "پیدا کردن بهترین بخش‌ها برای ریلز",
                 lambda p, j: reels.suggest(p, j, int(body.get("count", 3)), body.get("use_ai", True)), heavy=False)


@app.post("/projects/{pid}/reels/{cid}/render")
def reels_render(pid: str, cid: str):
    return _pjob(pid, "reels_render", "ساخت ریلز", lambda p, j: reels.render_reel(p, cid, j))


@app.post("/projects/{pid}/style/{tid}/apply")
def style_apply(pid: str, tid: str):
    tpl = next((t for t in style_ref.list_templates() if t["id"] == tid), None)
    if not tpl:
        raise UserError("قالب پیدا نشد")
    return project.update(pid, lambda p: style_ref.apply_template(p, tpl))


@app.get("/styles")
def styles():
    return style_ref.list_templates()


@app.post("/styles/analyze")
def styles_analyze(body: dict = Body(...)):
    return job_out(MANAGER.submit("style", "تحلیل ویدیوی نمونه",
                                  lambda j: style_ref.analyze(body["source"], j, body.get("name", ""), body.get("use_ai", True)), heavy=True))


@app.delete("/styles/{tid}")
def styles_delete(tid: str):
    style_ref.delete_template(tid)
    return {"ok": True}


@app.post("/estimate")
def estimate(body: dict = Body(...)):
    kind = body.get("kind")
    if kind == "transcription":
        return {"usd": transcribe.estimate_cost(float(body.get("duration", 0)), body.get("provider", "openai"))}
    if kind == "llm":
        p = project.load(body["project_id"]) if body.get("project_id") else None
        n = 0
        if p and p.get("transcript"):
            n = llm.estimate_tokens(" ".join(w["w"] for w in p["transcript"]["words"])) + 1500
        prov = body.get("provider") or config.get("llm.provider")
        pr = config.get("pricing", {})
        usd = n / 1e6 * float(pr.get("llm_per_mtok_in", {}).get(prov, 0)) + 2500 / 1e6 * float(pr.get("llm_per_mtok_out", {}).get(prov, 0))
        return {"tokens": n, "usd": round(usd, 4)}
    return {"usd": 0}



# ------------------------------------------------------------------ the mohtips method (step by step, timeline)

_COMP: dict = {}


def _mt_view(p: dict) -> dict:
    from .mt import plan as P, steps
    mt = P.ensure(p)
    segs = P.build_segments(mt["plan"], mt["sil"])
    tl = P.TL(segs)
    words = [{"w": w["w"], "s": w["s"], "e": w["e"], "k": tl.kept((w["s"] + w["e"]) / 2)} for w in mt.get("words") or []]
    m = project.master(p)
    from .mt import work
    f = work.face_src(p)
    return {"plan": mt["plan"], "steps": steps.status(p), "segments": segs, "total": round(tl.t_end, 3), "sil": mt["sil"],
            "words": words, "duration": m["probe"]["duration"], "screen": {"path": m["path"], "id": m["id"]},
            "face": {"path": f["path"], "id": f["id"]} if f else None,
            "sync_windows": (mt["steps"].get("sync") or {}).get("windows", []), "verbatim": mt.get("verbatim", {}),
            "pool": mt.get("pool", []), "proxies": work.proxies_ready(p),
            "heights": __import__("vidyar_engine.mt.finish", fromlist=["x"]).allowed_heights(p),
            "screen_h": int(m["probe"].get("height") or 1080), "bg_presets": P.BG_PRESETS}


@app.get("/projects/{pid}/mt")
def mt_get(pid: str):
    return _mt_view(project.load(pid))


@app.put("/projects/{pid}/mt/plan")
def mt_put(pid: str, body: dict = Body(...)):
    from .mt import plan as P

    def f(p):
        mt = P.ensure(p)
        new = body.get("plan") or {}
        for k, v in new.items():
            if k in mt["plan"] or k == "locked":
                mt["plan"][k] = v
        pl = mt["plan"]
        if pl.get("mg_file") and not pl.get("mg_dur"):
            from .ffmpeg_utils import probe
            try:
                pl["mg_dur"] = float(probe(pl["mg_file"]).get("duration") or 0)
            except Exception:
                pl["mg_file"], pl["mg_dur"] = "", 0.0
        P.ensure(p)
    p = project.update(pid, f)
    return _mt_view(p)


@app.post("/projects/{pid}/mt/step/{step}")
def mt_step(pid: str, step: str, body: dict = Body(default={})):
    from .mt import steps
    titles = {"sync": "سینک", "cut": "کات", "aicut": "کات حرفه‌ای با هوش مصنوعی", "enhance": "جذاب‌سازی", "render": "ساخت خروجی"}

    def fn(p, job):
        r = steps.run(step, p, job, body)
        project.save(p, snapshot=step in ("cut", "aicut", "enhance"))
        return r
    return _pjob(pid, f"mt_{step}", titles.get(step, step), fn, heavy=step != "enhance")


@app.post("/projects/{pid}/mt/pool")
def mt_pool(pid: str, body: dict = Body(...)):
    """Images/videos to show over the edit, each with a description: add / update / remove."""
    from .mt import media

    def f(p):
        if body.get("add"):
            media.add_to_pool(p, body["add"])
        for u in body.get("update") or []:
            for it in media.P.ensure(p)["pool"]:
                if it["id"] == u.get("id"):
                    it.update({k: v for k, v in u.items() if k in ("note", "label")})
        if body.get("remove"):
            mt = media.P.ensure(p)
            mt["pool"] = [x for x in mt["pool"] if x["id"] not in body["remove"]]
            mt["plan"]["media"] = [x for x in mt["plan"]["media"] if x["id"] not in body["remove"]]
    return _mt_view(project.update(pid, f))


@app.post("/projects/{pid}/mt/mgseg/{sid}/rebuild")
def mt_mg_rebuild(pid: str, sid: str):
    """Write the scenes of one motion-graphics segment again from what is said there."""
    from . import llm as llm_mod
    from .mt import directives, enhance, plan as P

    def fn(p, job):
        mt = P.ensure(p)
        pl = mt["plan"]
        g = next((x for x in pl.get("mg_segs") or [] if x["id"] == sid), None)
        if not g:
            raise UserError("این بخش موشن‌گرافیک پیدا نشد")
        sents = enhance.sentences(mt, P.TL(P.build_segments(pl, mt["sil"])))
        conf = llm_mod.configured()
        client = llm_mod.LLM() if conf.get("ok") else None
        g["scenes"] = directives.mg_script(client, sents, g["s"], g["e"], (g.get("style") or {}).get("pace", "medium"), p.get("notes") or "")
        project.save(p)
        return {"scenes": len(g["scenes"])}
    return _pjob(pid, "mt_mg", "ساخت دوباره‌ی موشن‌گرافیک", fn, heavy=False)


@app.post("/projects/{pid}/mt/style")
def mt_style(pid: str, body: dict = Body(...)):
    """Apply the style of a reference video (file or link) to a motion-graphics segment (or all)."""
    from . import llm as llm_mod
    from .mt import plan as P, style

    def fn(p, job):
        conf = llm_mod.configured()
        st = style.analyze(p, body["source"], llm_mod.LLM() if conf.get("ok") else None, job)
        pl = P.ensure(p)["plan"]
        for g in pl.get("mg_segs") or []:
            if not body.get("id") or g["id"] == body["id"]:
                g["style"] = st
        P.ensure(p)["style_ref"] = body["source"]
        project.save(p)
        return {k: v for k, v in st.items() if k != "palette"}
    return _pjob(pid, "mt_style", "خواندن سبک ویدیوی نمونه", fn, heavy=False)


@app.post("/projects/{pid}/mt/proxies")
def mt_proxies(pid: str):
    from .mt import work

    def fn(p, job):
        return {w: str(work.make_proxy(p, w, job) or "") for w in ("screen", "face")}
    return _pjob(pid, "mt_proxy", "ساخت نسخه‌ی پیش‌نمایش", fn, heavy=False)


@app.get("/projects/{pid}/mt/estimate")
def mt_estimate(pid: str, h: int = 1080):
    from .mt import finish
    return finish.estimate(project.load(pid), h)


@app.get("/projects/{pid}/mt/frame")
def mt_frame(pid: str, t: float = 0.0, w: int = 960):
    """The exact compositor frame at timeline second t (JPEG)."""
    import hashlib
    import json as _json

    import cv2
    from .mt import plan as P
    from .mt.compose import Comp
    p = project.load(pid)
    mt = P.ensure(p)
    key = hashlib.sha1(_json.dumps([mt["plan"], mt["sil"]], sort_keys=True, default=str).encode()).hexdigest()
    c = _COMP.get(pid)
    if not c or c[0] != key:
        _COMP.clear()
        c = (key, Comp(p, 540, still=True))
        _COMP[pid] = c
    comp = c[1]
    i = max(0, min(comp.tl.nf - 1, int(round(t * P.FPS))))
    img = comp.render_single(i)
    if w and w != img.shape[1]:
        img = cv2.resize(img, (w, int(w * 9 / 16)), interpolation=cv2.INTER_AREA)
    ok, buf = cv2.imencode(".jpg", cv2.cvtColor(img, cv2.COLOR_RGB2BGR), [cv2.IMWRITE_JPEG_QUALITY, 85])
    from fastapi.responses import Response
    return Response(buf.tobytes(), media_type="image/jpeg", headers={"Cache-Control": "no-store"})


@app.get("/projects/{pid}/mt/waveform")
def mt_waveform(pid: str, per_sec: int = 50):
    """Peaks of the screen-recording audio (0..127 per bucket) for the timeline's audio track."""
    import numpy as np
    from .mt import work
    p = project.load(pid)
    path = work.a16(p)
    cache = path.with_name(f"peaks_{per_sec}.json")
    if cache.exists():
        return JSONResponse(content=__import__("json").loads(cache.read_text()))
    x, sr = work.read_wav(path)
    hop = max(1, sr // per_sec)
    n = len(x) // hop
    a = np.abs(x[: n * hop].astype(np.int32)).reshape(n, hop).max(1)
    peaks = np.clip(np.sqrt(a / 32768.0) * 127, 0, 127).astype(int).tolist()
    out = {"per_sec": per_sec, "peaks": peaks}
    cache.write_text(__import__("json").dumps(out))
    return out

# ------------------------------------------------------------------ media & files

@app.get("/media")
def media(path: str):
    p = Path(path)
    if not p.exists() or not p.is_file():
        raise HTTPException(404)
    return FileResponse(str(p))


@app.get("/thumb")
def thumb(path: str, t: float = 0, w: int = 320):
    import hashlib
    key = hashlib.sha1(f"{path}:{t:.2f}:{w}".encode()).hexdigest()[:16]
    dst = config.data_dir() / "thumbs" / f"{key}.jpg"
    if not dst.exists():
        thumbnail(path, t, dst, w)
    if not dst.exists():
        raise HTTPException(404)
    return FileResponse(str(dst), media_type="image/jpeg")


@app.post("/fs/reveal")
def reveal(body: dict = Body(...)):
    path = Path(body["path"])
    if config.IS_WIN:
        subprocess.Popen(["explorer", "/select,", str(path)], **popen_kwargs())
    elif config.IS_MAC:
        subprocess.Popen(["open", "-R", str(path)])
    else:
        subprocess.Popen(["xdg-open", str(path.parent if path.is_file() else path)])
    return {"ok": True}


@app.post("/fs/open")
def open_file(body: dict = Body(...)):
    path = str(body["path"])
    if config.IS_WIN:
        os.startfile(path)  # type: ignore[attr-defined]
    elif config.IS_MAC:
        subprocess.Popen(["open", path])
    else:
        subprocess.Popen(["xdg-open", path])
    return {"ok": True}


@app.post("/fs/exists")
def exists(body: dict = Body(...)):
    return {p: Path(p).exists() for p in body.get("paths", [])}


@app.get("/logs", response_class=PlainTextResponse)
def logs():
    f = config.logs_dir() / "engine.log"
    return f.read_text("utf-8", errors="replace")[-20000:] if f.exists() else ""


def any_json(x: Any) -> Any:
    return x
