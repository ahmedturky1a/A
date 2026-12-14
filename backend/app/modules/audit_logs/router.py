from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.core.pagination import Page, PageParams, page_params, paginate
from app.modules.audit_logs.models import AuditLog
from app.modules.tenants.deps import TenantContext, require

router = APIRouter(prefix="/audit-logs", tags=["audit_logs"])


class AuditOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    user_id: str | None
    action: str
    target_type: str
    target_id: str
    meta: dict
    created_at: datetime


@router.get("", response_model=Page[AuditOut])
def list_logs(ctx: TenantContext = Depends(require("audit:read")), db: Session = Depends(get_db),
              p: PageParams = Depends(page_params)):
    stmt = select(AuditLog).where(AuditLog.org_id == ctx.org.id).order_by(AuditLog.created_at.desc())
    items, total = paginate(db, stmt, p)
    return Page(items=[AuditOut.model_validate(i) for i in items], total=total, limit=p.limit, offset=p.offset)
