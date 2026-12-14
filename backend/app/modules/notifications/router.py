from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.core.db import get_db, utcnow
from app.core.errors import NotFound
from app.core.pagination import Page, PageParams, page_params, paginate
from app.modules.notifications.models import Notification
from app.modules.tenants.deps import TenantContext, require

router = APIRouter(prefix="/notifications", tags=["notifications"])


class NotificationOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    kind: str
    title: str
    body: str
    data: dict
    read_at: datetime | None
    created_at: datetime


def _mine(ctx: TenantContext):
    return select(Notification).where(Notification.org_id == ctx.org.id,
                                      or_(Notification.user_id == ctx.user.id, Notification.user_id.is_(None)))


@router.get("", response_model=Page[NotificationOut])
def list_notifications(ctx: TenantContext = Depends(require("project:read")), db: Session = Depends(get_db),
                       p: PageParams = Depends(page_params)):
    items, total = paginate(db, _mine(ctx).order_by(Notification.created_at.desc()), p)
    return Page(items=[NotificationOut.model_validate(i) for i in items], total=total, limit=p.limit, offset=p.offset)


@router.post("/{notification_id}/read", response_model=NotificationOut)
def mark_read(notification_id: str, ctx: TenantContext = Depends(require("project:read")),
              db: Session = Depends(get_db)):
    n = db.scalar(_mine(ctx).where(Notification.id == notification_id))
    if not n:
        raise NotFound("Notification not found")
    n.read_at = utcnow()
    db.commit()
    return n
