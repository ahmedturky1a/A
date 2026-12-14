from __future__ import annotations

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.modules.model_router.models import ProviderCall
from app.modules.model_router.router_engine import candidates
from app.modules.providers.base import CAPABILITIES, ProviderTask
from app.modules.providers.registry import providers
from app.modules.tenants.deps import TenantContext, require
from app.modules.video_processing.engine import available

router = APIRouter(tags=["providers"])


@router.get("/providers")
def list_providers(ctx: TenantContext = Depends(require("provider:read"))):
    return {"capabilities": CAPABILITIES, "providers": [p.status() for p in providers().values()],
            "local_engine": available()}


class RouteIn(BaseModel):
    capability: str
    duration: float = 5
    aspect: str = "16:9"
    language: str = "ar"
    tier: str = "balanced"
    budget_credits: int | None = None


@router.post("/model-router/preview")
def preview_route(body: RouteIn, ctx: TenantContext = Depends(require("project:read"))):
    """Shows which provider/model would be chosen and in what fallback order, without running anything."""
    t = ProviderTask(capability=body.capability, duration=body.duration, aspect=body.aspect, language=body.language)
    return [c.describe() for c in candidates(t, body.tier, body.budget_credits)]


@router.get("/providers/usage")
def provider_usage(ctx: TenantContext = Depends(require("provider:read")), db: Session = Depends(get_db)):
    rows = db.execute(select(ProviderCall.provider, ProviderCall.status, func.count(), func.sum(ProviderCall.credits),
                             func.avg(ProviderCall.seconds)).where(ProviderCall.org_id == ctx.org.id)
                      .group_by(ProviderCall.provider, ProviderCall.status)).all()
    return [{"provider": p, "status": s, "calls": n, "credits": int(c or 0), "avg_seconds": round(a or 0, 2)}
            for p, s, n, c, a in rows]
