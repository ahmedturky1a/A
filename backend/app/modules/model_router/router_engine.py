"""Chooses a provider/model for each task and falls back when one fails, without overspending.

Ranking: score = w_quality*quality + w_speed*speed + w_cost*(1 - cost/max_cost), weights from the project's
production tier. Only implemented, configured models that support the task (duration, aspect, language) and
fit the remaining budget are candidates. Transient errors are retried once on the same model, then the next
candidate is tried. A refusal of the content itself is not retried elsewhere."""
from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Callable

from sqlalchemy.orm import Session

from app.core.errors import AppError, BudgetExceeded
from app.modules.billing.service import PRODUCTION_TIERS
from app.modules.model_router.models import ProviderCall
from app.modules.providers.base import (ModelSpec, ProviderAdapter, ProviderDeclined, ProviderError, ProviderRejected, ProviderResult,
                                        ProviderTask, ProviderTransient)
from app.modules.providers.registry import providers


@dataclass
class Candidate:
    provider: ProviderAdapter
    model: ModelSpec
    estimate: int
    score: float

    def describe(self) -> dict:
        return {"provider": self.provider.id, "model": self.model.id, "estimate_credits": self.estimate,
                "score": round(self.score, 3), "quality": self.model.quality}


def candidates(task: ProviderTask, tier: str = "balanced", budget_left: int | None = None,
               prefer: str | None = None, exclude: set[str] | None = None) -> list[Candidate]:
    w = PRODUCTION_TIERS.get(tier, PRODUCTION_TIERS["balanced"])["router_weights"]
    pool: list[tuple[ProviderAdapter, ModelSpec, int]] = []
    for p in providers().values():
        if not p.implemented or not p.is_configured() or (exclude and p.id in exclude):
            continue
        for m in p.models:
            if p.supports(m, task) and (task.model is None or task.model == m.id or prefer):
                est = p.estimate(m, task)
                if budget_left is not None and est > budget_left:
                    continue
                pool.append((p, m, est))
    if not pool:
        return []
    max_cost = max(e for _, _, e in pool) or 1
    out = [Candidate(p, m, e, w["quality"] * m.quality + w["speed"] * m.speed + w["cost"] * (1 - e / max_cost)
                     + (1.0 if prefer and p.id == prefer else 0)) for p, m, e in pool]
    return sorted(out, key=lambda c: c.score, reverse=True)


def execute(db: Session, task: ProviderTask, *, org_id: str, tier: str = "balanced", budget_left: int | None = None,
            job_id: str | None = None, project_id: str | None = None, prefer: str | None = None,
            progress: Callable[[float, str], None] | None = None, on_cost: Callable[[int], None] | None = None,
            ) -> ProviderResult:
    cands = candidates(task, tier, budget_left, prefer)
    if not cands:
        any_cands = candidates(task, tier, None, prefer)
        if any_cands:
            raise BudgetExceeded("No provider for this step fits the remaining budget",
                                 details={"capability": task.capability, "cheapest": min(c.estimate for c in any_cands)})
        raise AppError(f"No connected provider can do {task.capability}", code="no_provider",
                       details={"capability": task.capability, "language": task.language})
    errors = []
    for c in cands:
        for attempt in range(2):
            t0 = time.monotonic()
            try:
                t = ProviderTask(**{**task.__dict__, "model": c.model.id})
                res = c.provider.run(t, progress)
                db.add(ProviderCall(org_id=org_id, job_id=job_id, project_id=project_id, capability=task.capability,
                                    provider=res.provider, model=res.model, status="ok", credits=res.credits,
                                    seconds=round(time.monotonic() - t0, 3), usage=res.usage))
                db.commit()
                if on_cost and res.credits:
                    on_cost(res.credits)
                res.usage = {**res.usage, "router": {"chosen": c.describe(), "fallbacks_tried": errors}}
                return res
            except ProviderError as e:
                db.add(ProviderCall(org_id=org_id, job_id=job_id, project_id=project_id, capability=task.capability,
                                    provider=c.provider.id, model=c.model.id, status="error",
                                    seconds=round(time.monotonic() - t0, 3), error=str(e)[:500]))
                db.commit()
                errors.append({"provider": c.provider.id, "model": c.model.id, "error": str(e)[:200]})
                if isinstance(e, ProviderDeclined):
                    raise AppError(str(e), code="declined", status_code=422,
                                   details={"provider": c.provider.id, **(e.details or {})}) from e
                if isinstance(e, ProviderRejected):
                    raise AppError(str(e), code="provider_rejected", details=errors) from e
                if isinstance(e, ProviderTransient) and attempt == 0:
                    time.sleep(1.5)
                    continue
                break
    from app.modules.jobs.pipeline import RetryableError
    raise RetryableError(f"All providers failed for {task.capability}: {errors}")
