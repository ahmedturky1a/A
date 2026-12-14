from __future__ import annotations

from datetime import timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.db import utcnow
from app.core.errors import BudgetExceeded
from app.modules.billing.models import CreditEntry
from app.modules.subscriptions.models import Subscription
from app.modules.subscriptions.plans import PLANS

# Production tiers trade cost for quality. "economy" and "balanced" come from the spec; the rest of
# section 20 was cut off, so "premium" and the multipliers are defaults to revisit.
PRODUCTION_TIERS = {
    "economy": {"cost_multiplier": 1.0, "router_weights": {"quality": 0.2, "cost": 0.6, "speed": 0.2}},
    "balanced": {"cost_multiplier": 1.5, "router_weights": {"quality": 0.45, "cost": 0.35, "speed": 0.2}},
    "premium": {"cost_multiplier": 3.0, "router_weights": {"quality": 0.75, "cost": 0.1, "speed": 0.15}},
}

USD_PER_CREDIT = 0.01


def usd_to_credits(usd: float) -> int:
    return max(0, int(round(usd / USD_PER_CREDIT)))


def open_subscription(db: Session, org_id: str, plan: str = "free") -> Subscription:
    p = PLANS[plan]
    sub = Subscription(org_id=org_id, plan=plan, monthly_credits=p.monthly_credits,
                       period_end=utcnow() + timedelta(days=30))
    db.add(sub)
    db.add(CreditEntry(org_id=org_id, delta=get_settings().signup_credits, reason="signup_grant"))
    return sub


def balance(db: Session, org_id: str) -> int:
    return int(db.scalar(select(func.coalesce(func.sum(CreditEntry.delta), 0)).where(CreditEntry.org_id == org_id)))


def ensure_affordable(db: Session, org_id: str, credits: int, *, budget_credits: int | None = None) -> None:
    bal = balance(db, org_id)
    if credits > bal:
        raise BudgetExceeded(f"This needs {credits} credits and the balance is {bal}",
                             details={"needed": credits, "balance": bal})
    if budget_credits is not None and credits > budget_credits:
        raise BudgetExceeded(f"This needs {credits} credits, above the project budget of {budget_credits}",
                             details={"needed": credits, "budget": budget_credits})


def charge(db: Session, org_id: str, credits: int, reason: str, *, job_id: str | None = None,
           meta: dict | None = None) -> None:
    if credits <= 0:
        return
    ensure_affordable(db, org_id, credits)
    db.add(CreditEntry(org_id=org_id, delta=-credits, reason=reason, job_id=job_id, meta=meta or {}))


def refund(db: Session, org_id: str, credits: int, reason: str, *, job_id: str | None = None) -> None:
    if credits > 0:
        db.add(CreditEntry(org_id=org_id, delta=credits, reason=reason, job_id=job_id))
