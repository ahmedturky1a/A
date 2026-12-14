from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.modules.subscriptions.models import Subscription
from app.modules.subscriptions.plans import PLANS, Plan
from app.modules.tenants.deps import TenantContext, require

router = APIRouter(prefix="/subscriptions", tags=["subscriptions"])


class SubscriptionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    plan: str
    status: str
    monthly_credits: int
    period_end: datetime


@router.get("/plans", response_model=list[Plan])
def plans():
    return list(PLANS.values())


@router.get("/current", response_model=SubscriptionOut)
def current(ctx: TenantContext = Depends(require("billing:read")), db: Session = Depends(get_db)):
    return db.scalar(select(Subscription).where(Subscription.org_id == ctx.org.id))
