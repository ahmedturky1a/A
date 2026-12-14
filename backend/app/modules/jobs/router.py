from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.core.errors import Conflict, NotFound
from app.core.pagination import Page, PageParams, page_params, paginate
from app.modules.audit_logs.service import record
from app.modules.jobs.models import TERMINAL, Job, JobEvent
from app.modules.jobs.pipeline import dispatch, prepare_retry
from app.modules.jobs.schemas import JobEventOut, JobOut, RetryIn
from app.modules.tenants.deps import TenantContext, require

router = APIRouter(prefix="/jobs", tags=["jobs"])


def get_job(db: Session, org_id: str, job_id: str) -> Job:
    j = db.scalar(select(Job).where(Job.id == job_id, Job.org_id == org_id))
    if not j:
        raise NotFound("Job not found")
    return j


@router.get("", response_model=Page[JobOut])
def list_jobs(ctx: TenantContext = Depends(require("job:read")), db: Session = Depends(get_db),
              p: PageParams = Depends(page_params), project_id: str | None = Query(None),
              status: str | None = Query(None)):
    stmt = select(Job).where(Job.org_id == ctx.org.id)
    if project_id:
        stmt = stmt.where(Job.project_id == project_id)
    if status:
        stmt = stmt.where(Job.status == status)
    items, total = paginate(db, stmt.order_by(Job.created_at.desc()), p)
    return Page(items=[JobOut.model_validate(i) for i in items], total=total, limit=p.limit, offset=p.offset)


@router.get("/{job_id}", response_model=JobOut)
def job_status(job_id: str, ctx: TenantContext = Depends(require("job:read")), db: Session = Depends(get_db)):
    return get_job(db, ctx.org.id, job_id)


@router.get("/{job_id}/events", response_model=list[JobEventOut])
def job_events(job_id: str, ctx: TenantContext = Depends(require("job:read")), db: Session = Depends(get_db),
               limit: int = Query(200, ge=1, le=1000)):
    get_job(db, ctx.org.id, job_id)
    return db.scalars(select(JobEvent).where(JobEvent.job_id == job_id).order_by(JobEvent.at).limit(limit)).all()


@router.post("/{job_id}/cancel", response_model=JobOut)
def cancel_job(job_id: str, request: Request, ctx: TenantContext = Depends(require("job:write")),
               db: Session = Depends(get_db)):
    j = get_job(db, ctx.org.id, job_id)
    if j.status in TERMINAL:
        raise Conflict(f"Job is already {j.status}")
    j.cancel_requested = True
    if j.status == "queued":
        from app.modules.jobs.pipeline import _settle_credits
        from app.core.db import utcnow
        j.status, j.finished_at, j.message = "cancelled", utcnow(), "Cancelled by the user"
        _settle_credits(db, j)
    record(db, ctx, "job.cancel", "job", j.id, {}, request)
    db.commit()
    return j


@router.post("/{job_id}/retry", response_model=JobOut)
def retry_job(job_id: str, body: RetryIn, request: Request, ctx: TenantContext = Depends(require("job:write")),
              db: Session = Depends(get_db)):
    """Resumes a failed, cancelled or dead-lettered job from where it stopped, or re-runs from a given stage."""
    j = get_job(db, ctx.org.id, job_id)
    if j.status not in ("failed", "cancelled", "dead_letter") and not body.from_stage:
        raise Conflict(f"Job is {j.status}")
    if j.status in ("queued", "running"):
        raise Conflict("Job is still running")
    prepare_retry(db, j, body.from_stage)
    from app.modules.creative_orchestrator.service import reserve_for_job
    reserve_for_job(db, j)
    record(db, ctx, "job.retry", "job", j.id, {"from_stage": body.from_stage}, request)
    db.commit()
    dispatch(j.id)
    return j
