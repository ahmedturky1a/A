"""Platform administration (superadmins only): tenants, provider health, stuck and dead-lettered jobs."""
from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.modules.jobs.models import Job
from app.modules.jobs.pipeline import recover_stalled
from app.modules.organizations.models import Organization
from app.modules.providers.registry import providers
from app.modules.tenants.deps import require_superadmin

router = APIRouter(prefix="/admin", tags=["admin"], dependencies=[Depends(require_superadmin)])


@router.get("/overview")
def overview(db: Session = Depends(get_db)):
    jobs = dict(db.execute(select(Job.status, func.count()).group_by(Job.status)).all())
    return {"organizations": db.scalar(select(func.count()).select_from(Organization)), "jobs": jobs,
            "providers": [p.status() for p in providers().values()]}


@router.get("/dead-letters")
def dead_letters(db: Session = Depends(get_db)):
    rows = db.scalars(select(Job).where(Job.status == "dead_letter").order_by(Job.updated_at.desc()).limit(100))
    return [{"id": j.id, "org_id": j.org_id, "kind": j.kind, "stage": j.stage, "error": j.error} for j in rows]


@router.post("/recover-stalled")
def recover(db: Session = Depends(get_db)):
    return {"requeued": recover_stalled(db)}
