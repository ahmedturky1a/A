from __future__ import annotations

from typing import Any

from fastapi import Request
from sqlalchemy.orm import Session

from app.modules.audit_logs.models import AuditLog

_SECRET_KEYS = {"password", "token", "api_key", "secret", "refresh_token"}


def _scrub(meta: dict | None) -> dict:
    return {k: ("***" if any(s in k.lower() for s in _SECRET_KEYS) else v) for k, v in (meta or {}).items()}


def record(db: Session, ctx: Any, action: str, target_type: str = "", target_id: str = "",
           meta: dict | None = None, request: Request | None = None, *, org_id: str | None = None,
           user_id: str | None = None) -> None:
    ip = ""
    if request is not None and request.client:
        ip = request.client.host
    db.add(AuditLog(org_id=org_id or (ctx.org.id if ctx else None), user_id=user_id or (ctx.user.id if ctx else None),
                    action=action, target_type=target_type, target_id=str(target_id or ""), meta=_scrub(meta), ip=ip))
