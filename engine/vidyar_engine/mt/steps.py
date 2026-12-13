"""Runs one step of the method on a project; later steps are marked stale when an earlier one is re-run."""
from __future__ import annotations

import time

from ..jobs import UserError
from . import plan as P

ORDER = ["sync", "cut", "aicut", "enhance", "render"]
NEEDS = {"cut": "sync", "aicut": "cut", "enhance": "cut", "render": "cut"}


def status(p: dict) -> dict:
    mt = P.ensure(p)
    st = mt["steps"]
    out = {}
    for k in ORDER:
        s = st.get(k) or {}
        out[k] = {"done": bool(s.get("done")), "stale": bool(s.get("stale")), "at": s.get("at"), "report": s.get("report")}
    return out


def run(step: str, p: dict, job, opts: dict | None = None) -> dict:
    opts = opts or {}
    mt = P.ensure(p)
    if step not in ORDER:
        raise UserError("مرحله‌ی ناشناخته")
    need = NEEDS.get(step)
    if need and not (mt["steps"].get(need) or {}).get("done"):
        names = {"sync": "سینک", "cut": "کات"}
        raise UserError(f"اول مرحله‌ی «{names[need]}» را انجام دهید.")
    if step == "sync":
        from . import sync
        r = sync.run_step(p, job)
    elif step == "cut":
        from . import cut
        r = cut.run_step(p, job, opts)
    elif step == "aicut":
        from . import aicut
        r = aicut.run_step(p, job, opts)
    elif step == "enhance":
        from . import enhance
        r = enhance.run_step(p, job, opts)
    else:
        from . import finish
        r = finish.run_step(p, job, opts)
    if step in ("cut", "aicut") and (mt["steps"].get("sync") or {}).get("done"):
        try:   # every kept piece checked for sync with the new cuts
            from .sync import verify_segments
            r["sync_check"] = verify_segments(p, job)
        except Exception as e:  # noqa: BLE001
            r["sync_check"] = {"error": str(e)[:120]}
    s = mt["steps"].setdefault(step, {})
    s["done"], s["stale"], s["at"] = True, False, time.time()
    # re-running an earlier step makes the later ones out of date (their result is kept, shown as "to redo")
    for later in ORDER[ORDER.index(step) + 1:]:
        if later in mt["steps"] and step != "render":
            if not (step == "aicut" and later == "enhance"):
                mt["steps"][later]["stale"] = True
    return r
