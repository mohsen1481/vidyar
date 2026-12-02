"""Background job manager with progress events, cancellation and a heavy-work queue."""
from __future__ import annotations

import logging
import queue
import threading
import time
import traceback
import uuid
from dataclasses import dataclass, field
from typing import Any, Callable

log = logging.getLogger("vidyar.jobs")


class Cancelled(Exception):
    pass


class UserError(Exception):
    """An error whose message is shown to the user as-is (Persian)."""


@dataclass
class Job:
    id: str
    kind: str
    title: str
    project_id: str | None = None
    status: str = "queued"  # queued | running | done | error | cancelled
    progress: float = 0.0
    message: str = ""
    result: Any = None
    error: str | None = None
    created: float = field(default_factory=time.time)
    started: float | None = None
    finished: float | None = None
    _cancel: threading.Event = field(default_factory=threading.Event, repr=False)
    _procs: list = field(default_factory=list, repr=False)

    def to_dict(self) -> dict:
        return {
            "id": self.id, "kind": self.kind, "title": self.title, "project_id": self.project_id,
            "status": self.status, "progress": round(self.progress, 4), "message": self.message,
            "result": self.result, "error": self.error, "created": self.created,
            "started": self.started, "finished": self.finished,
        }

    # helpers used by workers
    def update(self, progress: float | None = None, message: str | None = None) -> None:
        if self._cancel.is_set():
            raise Cancelled()
        if progress is not None:
            self.progress = max(0.0, min(1.0, progress))
        if message is not None:
            self.message = message
        MANAGER.emit(self)

    def check(self) -> None:
        if self._cancel.is_set():
            raise Cancelled()

    @property
    def cancelled(self) -> bool:
        return self._cancel.is_set()

    def sub(self, start: float, end: float) -> "SubProgress":
        return SubProgress(self, start, end)

    def register_proc(self, proc) -> None:
        self._procs.append(proc)

    def cancel(self) -> None:
        self._cancel.set()
        for p in self._procs:
            try:
                p.kill()
            except Exception:
                pass


class SubProgress:
    """Maps 0..1 progress of a step into a slice of the parent job."""

    def __init__(self, job: Job, start: float, end: float):
        self.job, self.start, self.end = job, start, end

    def update(self, progress: float | None = None, message: str | None = None) -> None:
        p = None if progress is None else self.start + (self.end - self.start) * max(0.0, min(1.0, progress))
        self.job.update(p, message)

    def check(self) -> None:
        self.job.check()

    def sub(self, a: float, b: float) -> "SubProgress":
        span = self.end - self.start
        return SubProgress(self.job, self.start + span * a, self.start + span * b)

    def register_proc(self, proc) -> None:
        self.job.register_proc(proc)

    @property
    def cancelled(self) -> bool:
        return self.job.cancelled


class JobManager:
    def __init__(self) -> None:
        self.jobs: dict[str, Job] = {}
        self._lock = threading.Lock()
        self._subscribers: list[queue.Queue] = []
        self._heavy: queue.Queue = queue.Queue()
        threading.Thread(target=self._heavy_worker, daemon=True, name="heavy-worker").start()

    # events
    def subscribe(self) -> queue.Queue:
        q: queue.Queue = queue.Queue(maxsize=1000)
        with self._lock:
            self._subscribers.append(q)
        return q

    def unsubscribe(self, q: queue.Queue) -> None:
        with self._lock:
            if q in self._subscribers:
                self._subscribers.remove(q)

    def emit(self, job: Job) -> None:
        data = job.to_dict()
        with self._lock:
            subs = list(self._subscribers)
        for q in subs:
            try:
                q.put_nowait(data)
            except queue.Full:
                pass

    # submission
    def submit(self, kind: str, title: str, fn: Callable[[Job], Any], project_id: str | None = None,
               heavy: bool = False) -> Job:
        job = Job(id=uuid.uuid4().hex[:12], kind=kind, title=title, project_id=project_id)
        with self._lock:
            self.jobs[job.id] = job
            # keep memory bounded
            if len(self.jobs) > 300:
                for jid in sorted(self.jobs, key=lambda k: self.jobs[k].created)[:50]:
                    if self.jobs[jid].status in ("done", "error", "cancelled"):
                        self.jobs.pop(jid, None)
        self.emit(job)
        if heavy:
            self._heavy.put((job, fn))
        else:
            threading.Thread(target=self._run, args=(job, fn), daemon=True, name=f"job-{kind}").start()
        return job

    def _heavy_worker(self) -> None:
        while True:
            job, fn = self._heavy.get()
            if job.cancelled:
                job.status = "cancelled"
                job.finished = time.time()
                self.emit(job)
                continue
            self._run(job, fn)

    def _run(self, job: Job, fn: Callable[[Job], Any]) -> None:
        job.status = "running"
        job.started = time.time()
        self.emit(job)
        try:
            job.result = fn(job)
            job.status = "done"
            job.progress = 1.0
        except Cancelled:
            job.status = "cancelled"
            job.message = "لغو شد"
        except UserError as e:
            job.status = "error"
            job.error = str(e)
        except Exception as e:  # noqa: BLE001
            log.error("job %s failed: %s", job.kind, traceback.format_exc())
            job.status = "error"
            job.error = f"{type(e).__name__}: {e}"
        job.finished = time.time()
        self.emit(job)

    def get(self, job_id: str) -> Job | None:
        return self.jobs.get(job_id)

    def cancel(self, job_id: str) -> bool:
        job = self.jobs.get(job_id)
        if not job:
            return False
        job.cancel()
        if job.status == "queued":
            job.status = "cancelled"
            self.emit(job)
        return True

    def list(self) -> list[dict]:
        return [j.to_dict() for j in sorted(self.jobs.values(), key=lambda j: j.created, reverse=True)]


MANAGER = JobManager()
