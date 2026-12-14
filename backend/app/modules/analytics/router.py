"""Dashboard numbers for one organisation, all computed from stored data."""
from __future__ import annotations

from datetime import timedelta

from fastapi import APIRouter, Depends
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.db import get_db, utcnow
from app.modules.billing.models import CreditEntry
from app.modules.billing.service import USD_PER_CREDIT, balance
from app.modules.jobs.models import Job
from app.modules.media.models import MediaAsset
from app.modules.projects.models import Project, ProjectVersion
from app.modules.tenants.deps import TenantContext, require

router = APIRouter(prefix="/analytics", tags=["analytics"])


@router.get("/dashboard")
def dashboard(ctx: TenantContext = Depends(require("project:read")), db: Session = Depends(get_db)):
    org = ctx.org.id
    by_status = dict(db.execute(select(Project.status, func.count()).where(Project.org_id == org)
                                .group_by(Project.status)).all())
    recent = db.scalars(select(Project).where(Project.org_id == org, Project.status != "archived")
                        .order_by(Project.updated_at.desc()).limit(6)).all()
    masters = [v.data.get("master_asset_id") for v in db.scalars(
        select(ProjectVersion).where(ProjectVersion.org_id == org, ProjectVersion.kind == "render"))]
    minutes = 0.0
    if masters:
        minutes = (db.scalar(select(func.coalesce(func.sum(MediaAsset.duration_seconds), 0))
                             .where(MediaAsset.org_id == org, MediaAsset.id.in_([m for m in masters if m]))) or 0) / 60
    storage = db.scalar(select(func.coalesce(func.sum(MediaAsset.size_bytes), 0)).where(MediaAsset.org_id == org)) or 0
    since = utcnow() - timedelta(days=30)
    spent = -(db.scalar(select(func.coalesce(func.sum(CreditEntry.delta), 0))
                        .where(CreditEntry.org_id == org, CreditEntry.delta < 0, CreditEntry.created_at >= since)) or 0)
    refunded = db.scalar(select(func.coalesce(func.sum(CreditEntry.delta), 0))
                         .where(CreditEntry.org_id == org, CreditEntry.delta > 0, CreditEntry.created_at >= since,
                                CreditEntry.reason != "signup_grant")) or 0
    jobs = dict(db.execute(select(Job.status, func.count()).where(Job.org_id == org).group_by(Job.status)).all())
    used = max(0, spent - refunded)
    return {
        "projects": {"total": sum(by_status.values()), "by_status": by_status,
                     "in_progress": sum(by_status.get(k, 0) for k in ("planning", "planned", "producing")),
                     "completed": by_status.get("completed", 0)},
        "recent_projects": [{"id": p.id, "name": p.name, "status": p.status, "project_type": p.project_type,
                             "updated_at": p.updated_at} for p in recent],
        "production_minutes": round(minutes, 2),
        "storage_bytes": int(storage),
        "credits": {"balance": balance(db, org), "used_30d": int(used), "cost_usd_30d": round(used * USD_PER_CREDIT, 2)},
        "jobs": jobs,
    }
