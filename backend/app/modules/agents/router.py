from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.modules.agents.models import AgentRun
from app.modules.agents.registry import AGENTS
from app.modules.tenants.deps import TenantContext, get_current_user, require

router = APIRouter(prefix="/agents", tags=["agents"])


@router.get("")
def list_agents(_user=Depends(get_current_user)):
    return [a.to_dict() for a in AGENTS]


@router.get("/runs")
def agent_runs(ctx: TenantContext = Depends(require("job:read")), db: Session = Depends(get_db),
               job_id: str | None = Query(None), project_id: str | None = Query(None)):
    stmt = select(AgentRun).where(AgentRun.org_id == ctx.org.id)
    if job_id:
        stmt = stmt.where(AgentRun.job_id == job_id)
    if project_id:
        stmt = stmt.where(AgentRun.project_id == project_id)
    rows = db.scalars(stmt.order_by(AgentRun.created_at).limit(500)).all()
    return [{"agent": r.agent, "stage": r.stage, "status": r.status, "summary": r.summary, "output": r.output,
             "seconds": r.seconds, "at": r.created_at} for r in rows]
