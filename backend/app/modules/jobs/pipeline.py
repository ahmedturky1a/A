"""Persistent, resumable stage pipelines.

A pipeline is an ordered list of stages. Each stage function gets a StageContext and returns a dict that is
saved in job.state[stage]; a resumed or retried job skips stages already marked succeeded and reuses their
saved output, so nothing that already worked (or was already paid for) is redone."""
from __future__ import annotations

import logging
import threading
import time
import traceback
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any, Callable

from sqlalchemy.orm.attributes import flag_modified
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.db import SessionLocal, utcnow
from app.core.errors import AppError
from app.modules.jobs.models import TERMINAL, Job, JobEvent

log = logging.getLogger("ccs.jobs")


class JobCancelled(Exception):
    pass


class JobTimedOut(Exception):
    pass


class RetryableError(Exception):
    """Raise for transient failures (provider 5xx, rate limit, network). Other errors fail the stage at once."""


@dataclass
class Stage:
    name: str
    label: str
    weight: float
    fn: Callable[["StageContext"], dict | None]
    retries: int = 2


@dataclass
class Pipeline:
    kind: str
    stages: list[Stage]

    def stage_names(self) -> list[str]:
        return [s.name for s in self.stages]


PIPELINES: dict[str, Pipeline] = {}


def register(p: Pipeline) -> Pipeline:
    PIPELINES[p.kind] = p
    return p


@dataclass
class StageContext:
    db: Session
    job: Job
    stage: Stage
    _start: float = field(default_factory=time.monotonic)
    _last_flush: float = 0.0

    @property
    def params(self) -> dict:
        return self.job.params

    def output_of(self, stage: str) -> dict:
        return (self.job.state or {}).get(stage) or {}

    def log(self, message: str, level: str = "info", **data: Any) -> None:
        self.db.add(JobEvent(job_id=self.job.id, org_id=self.job.org_id, level=level, stage=self.stage.name,
                             message=message[:2000], data=data))
        self.db.commit()

    def progress(self, fraction: float, message: str = "") -> None:
        """Called often during long work; persists progress and checks for cancel/timeout."""
        self.check()
        pipe = PIPELINES[self.job.kind]
        done = sum(s.weight for s in pipe.stages if _stage(self.job, s.name)["status"] in ("succeeded", "skipped"))
        total = sum(s.weight for s in pipe.stages) or 1
        self.job.progress = round(min(0.999, (done + self.stage.weight * max(0.0, min(1.0, fraction))) / total), 4)
        st = _stage(self.job, self.stage.name)
        st["progress"] = round(fraction, 4)
        if message:
            self.job.message = message[:300]
        _touch(self.job)
        now = time.monotonic()
        if now - self._last_flush > 0.5 or fraction >= 1:
            self.job.heartbeat_at = utcnow()
            self.db.commit()
            self._last_flush = now

    def check(self) -> None:
        self.db.refresh(self.job, attribute_names=["cancel_requested"])
        if self.job.cancel_requested:
            raise JobCancelled()
        if self.job.started_at and (utcnow() - _aware(self.job.started_at)).total_seconds() > self.job.timeout_seconds:
            raise JobTimedOut()


def _aware(dt):
    from datetime import timezone
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _touch(job: Job) -> None:
    # stage dicts are edited in place, which SQLAlchemy cannot see on a JSON column: mark it changed
    job.stages = [dict(s) for s in job.stages]
    flag_modified(job, "stages")


def _stage(job: Job, name: str) -> dict:
    for s in job.stages:
        if s["name"] == name:
            return s
    raise KeyError(name)


def new_stages(kind: str, skip: list[str] | None = None) -> list[dict]:
    skip = set(skip or [])
    return [{"name": s.name, "label": s.label, "status": "skipped" if s.name in skip else "pending", "progress": 0.0,
             "attempts": 0, "started_at": None, "finished_at": None, "error": None}
            for s in PIPELINES[kind].stages]


def create_job(db: Session, *, org_id: str, kind: str, params: dict, project_id: str | None = None,
               user_id: str | None = None, skip: list[str] | None = None, estimate_credits: int = 0,
               timeout_seconds: int | None = None) -> Job:
    if kind not in PIPELINES:
        raise AppError(f"Unknown job kind {kind}", code="invalid_job_kind")
    job = Job(org_id=org_id, project_id=project_id, kind=kind, params=params, stages=new_stages(kind, skip),
              created_by=user_id, cost_estimate_credits=estimate_credits,
              timeout_seconds=timeout_seconds or 3600, state={})
    db.add(job)
    db.flush()
    db.add(JobEvent(job_id=job.id, org_id=org_id, message="Job queued", data={"kind": kind}))
    return job


# ------------------------------------------------------------------ execution
def run_job(job_id: str) -> str:
    """Runs (or resumes) a job to the end. Safe to call twice: a finished job is left alone,
    a job already running elsewhere is not started a second time."""
    db = SessionLocal()
    try:
        job = db.get(Job, job_id)
        if job is None or job.status in TERMINAL:
            return job.status if job else "missing"
        if job.status == "running" and job.heartbeat_at and \
                (utcnow() - _aware(job.heartbeat_at)) < timedelta(seconds=120):
            return "already_running"
        pipe = PIPELINES[job.kind]
        job.status = "running"
        job.started_at = job.started_at or utcnow()
        job.heartbeat_at = utcnow()
        job.error = None
        db.commit()
        for stage in pipe.stages:
            st = _stage(job, stage.name)
            if st["status"] in ("succeeded", "skipped"):
                continue
            ok = _run_stage(db, job, stage)
            if not ok:
                return job.status
        job.status = "succeeded"
        job.stage = None
        job.progress = 1.0
        job.message = "Completed"
        job.finished_at = utcnow()
        _settle_credits(db, job)
        db.add(JobEvent(job_id=job.id, org_id=job.org_id, message="Job completed"))
        db.commit()
        _notify(db, job, "Your video is ready" if job.kind == "produce" else "Job completed")
        return job.status
    except Exception:  # noqa: BLE001 - last line of defence; the job must never stay "running" forever
        log.exception("job %s crashed", job_id)
        db.rollback()
        job = db.get(Job, job_id)
        if job and job.status not in TERMINAL:
            job.status = "failed"
            job.error = {"code": "internal_error", "message": "The job stopped unexpectedly",
                         "details": traceback.format_exc()[-1500:]}
            job.finished_at = utcnow()
            db.commit()
        return "failed"
    finally:
        db.close()


def _run_stage(db: Session, job: Job, stage: Stage) -> bool:
    st = _stage(job, stage.name)
    while True:
        st["status"], st["started_at"], st["error"] = "running", utcnow().isoformat(), None
        st["attempts"] += 1
        job.stage = stage.name
        job.message = stage.label
        _touch(job)
        db.add(JobEvent(job_id=job.id, org_id=job.org_id, stage=stage.name,
                        message=f"{stage.label} started (attempt {st['attempts']})"))
        db.commit()
        ctx = StageContext(db=db, job=job, stage=stage)
        try:
            ctx.check()
            out = stage.fn(ctx) or {}
            st = _stage(job, stage.name)
            st.update(status="succeeded", progress=1.0, finished_at=utcnow().isoformat())
            job.state = {**(job.state or {}), stage.name: out}
            ctx.progress(1.0)
            _touch(job)
            db.add(JobEvent(job_id=job.id, org_id=job.org_id, stage=stage.name, message=f"{stage.label} finished"))
            db.commit()
            return True
        except JobCancelled:
            db.rollback()
            _finish(db, job, stage, "cancelled", {"code": "cancelled", "message": "Cancelled by the user"})
            return False
        except JobTimedOut:
            db.rollback()
            _finish(db, job, stage, "failed", {"code": "timeout", "message": "The job ran past its time limit"})
            return False
        except RetryableError as e:
            db.rollback()
            st = _stage(job, stage.name)
            if st["attempts"] <= stage.retries:
                job.retry_count += 1
                st["error"] = str(e)[:500]
                db.add(JobEvent(job_id=job.id, org_id=job.org_id, level="warn", stage=stage.name,
                                message=f"Temporary failure, retrying: {e}"))
                db.commit()
                time.sleep(min(30, 2 ** st["attempts"]))
                continue
            _finish(db, job, stage, "dead_letter", {"code": "retries_exhausted", "message": str(e)[:500]})
            return False
        except AppError as e:
            db.rollback()
            _finish(db, job, stage, "failed", {"code": e.code, "message": e.message, "details": e.details})
            return False
        except Exception as e:  # noqa: BLE001
            db.rollback()
            log.exception("stage %s failed", stage.name)
            _finish(db, job, stage, "failed", {"code": "stage_error", "message": str(e)[:500],
                                               "details": traceback.format_exc()[-1500:]})
            return False


def _finish(db: Session, job: Job, stage: Stage, status: str, error: dict) -> None:
    db.refresh(job)
    st = _stage(job, stage.name)
    st.update(status="cancelled" if status == "cancelled" else "failed", error=error.get("message"),
              finished_at=utcnow().isoformat())
    _touch(job)
    job.status = status
    job.error = {**error, "stage": stage.name}
    job.message = error.get("message", "")[:300]
    job.finished_at = utcnow()
    _settle_credits(db, job)
    db.add(JobEvent(job_id=job.id, org_id=job.org_id, level="error" if status != "cancelled" else "info",
                    stage=stage.name, message=f"{stage.label}: {error.get('message')}", data={"status": status}))
    db.commit()
    if status != "cancelled":
        _notify(db, job, "A job needs attention")


def _settle_credits(db: Session, job: Job) -> None:
    """Credits are reserved when the job starts; what wasn't spent goes back."""
    from app.modules.billing.service import refund
    unused = max(0, job.reserved_credits - job.cost_credits)
    if unused:
        refund(db, job.org_id, unused, "job_unused_reservation", job_id=job.id)
        job.reserved_credits = job.cost_credits


def _notify(db: Session, job: Job, title: str) -> None:
    from app.modules.notifications.service import notify
    notify(db, org_id=job.org_id, user_id=job.created_by, kind=f"job_{job.status}", title=title,
           body=job.message, data={"job_id": job.id, "project_id": job.project_id})
    db.commit()


# ------------------------------------------------------------------ dispatch
_pool: ThreadPoolExecutor | None = None
_pool_lock = threading.Lock()


def dispatch(job_id: str) -> None:
    """Hands the job to the worker: Celery in production, a local thread pool in development and tests."""
    if get_settings().job_executor == "celery":
        from app.worker import run_job_task
        run_job_task.delay(job_id)
        return
    if get_settings().job_executor == "sync":
        run_job(job_id)
        return
    global _pool
    with _pool_lock:
        if _pool is None:
            _pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="ccs-job")
    _pool.submit(run_job, job_id)


def recover_stalled(db: Session, stale_after_seconds: int = 300) -> list[str]:
    """Startup/beat task: jobs whose worker died mid-run are resumed from their last finished stage."""
    cutoff = utcnow() - timedelta(seconds=stale_after_seconds)
    out = []
    for job in db.query(Job).filter(Job.status.in_(("running", "queued"))).all():
        hb = _aware(job.heartbeat_at) if job.heartbeat_at else _aware(job.created_at)
        if hb < cutoff:
            job.status = "queued"
            for st in job.stages:
                if st["status"] == "running":
                    st["status"] = "pending"
            _touch(job)
            db.add(JobEvent(job_id=job.id, org_id=job.org_id, level="warn", message="Recovered after a worker stop"))
            out.append(job.id)
    db.commit()
    for jid in out:
        dispatch(jid)
    return out


def prepare_retry(db: Session, job: Job, from_stage: str | None = None) -> Job:
    """Re-opens a failed/cancelled/dead-lettered job. Stages that succeeded keep their results, unless
    from_stage is given: then that stage and everything after it runs again (e.g. new music, same edit)."""
    names = PIPELINES[job.kind].stage_names()
    if from_stage and from_stage not in names:
        raise AppError("Unknown stage", code="invalid_stage", details=names)
    rerun = set(names[names.index(from_stage):]) if from_stage else set()
    for st in job.stages:
        if st["status"] in ("failed", "cancelled", "running") or st["name"] in rerun:
            if st["status"] != "skipped":
                st.update(status="pending", progress=0.0, error=None, attempts=0)
    if rerun:
        job.state = {k: v for k, v in (job.state or {}).items() if k not in rerun}
    _touch(job)
    job.status, job.error, job.finished_at, job.cancel_requested = "queued", None, None, False
    job.started_at = None
    db.add(JobEvent(job_id=job.id, org_id=job.org_id, message=f"Retry requested{' from ' + from_stage if from_stage else ''}"))
    return job
