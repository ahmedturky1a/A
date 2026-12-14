from __future__ import annotations

import logging

from sqlalchemy.orm import Session

from app.modules.notifications.models import Notification, OutboundEmail

log = logging.getLogger("ccs.notifications")


def notify(db: Session, *, org_id: str, user_id: str | None, kind: str, title: str, body: str = "",
           data: dict | None = None) -> Notification:
    n = Notification(org_id=org_id, user_id=user_id, kind=kind, title=title, body=body, data=data or {})
    db.add(n)
    return n


def queue_email(db: Session, *, to: str, subject: str, body: str) -> OutboundEmail:
    e = OutboundEmail(to=to, subject=subject, body=body)
    db.add(e)
    log.info("email queued to=%s subject=%s", to, subject)
    return e
