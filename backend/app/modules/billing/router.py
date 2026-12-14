from __future__ import annotations

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.modules.billing.models import CreditEntry
from app.modules.billing.service import PRODUCTION_TIERS, USD_PER_CREDIT, balance
from app.modules.tenants.deps import TenantContext, require

router = APIRouter(prefix="/billing", tags=["billing"])


class UsageOut(BaseModel):
    credit_balance: int
    credits_used: int
    estimated_cost_usd: float
    render_seconds: float
    storage_bytes: int
    jobs_succeeded: int
    jobs_failed: int


@router.get("/usage", response_model=UsageOut)
def usage(ctx: TenantContext = Depends(require("billing:read")), db: Session = Depends(get_db)):
    from app.modules.jobs.models import Job
    from app.modules.media.models import MediaAsset

    used = -int(db.scalar(select(func.coalesce(func.sum(CreditEntry.delta), 0))
                          .where(CreditEntry.org_id == ctx.org.id, CreditEntry.delta < 0)))
    storage = int(db.scalar(select(func.coalesce(func.sum(MediaAsset.size_bytes), 0))
                            .where(MediaAsset.org_id == ctx.org.id)))
    seconds = float(db.scalar(select(func.coalesce(func.sum(MediaAsset.duration_seconds), 0.0))
                              .where(MediaAsset.org_id == ctx.org.id, MediaAsset.kind == "deliverable")))
    ok = db.scalar(select(func.count()).select_from(Job).where(Job.org_id == ctx.org.id, Job.status == "succeeded"))
    bad = db.scalar(select(func.count()).select_from(Job).where(Job.org_id == ctx.org.id,
                                                              Job.status.in_(["failed", "dead_letter"])))
    return UsageOut(credit_balance=balance(db, ctx.org.id), credits_used=used,
                    estimated_cost_usd=round(used * USD_PER_CREDIT, 2), render_seconds=seconds,
                    storage_bytes=storage, jobs_succeeded=ok or 0, jobs_failed=bad or 0)


@router.get("/tiers")
def tiers():
    return PRODUCTION_TIERS
