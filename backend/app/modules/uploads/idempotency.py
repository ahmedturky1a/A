"""Idempotency keys: a retried POST with the same Idempotency-Key returns the first response
instead of creating a second upload or a second (paid) production job."""
from __future__ import annotations

import hashlib
import json
from typing import Any, Callable

from sqlalchemy import JSON, String, UniqueConstraint, select
from sqlalchemy.orm import Mapped, Session, mapped_column

from app.core.db import Base, IdMixin, TimestampMixin
from app.core.errors import Conflict


class IdempotencyRecord(IdMixin, TimestampMixin, Base):
    __tablename__ = "idempotency_records"
    __table_args__ = (UniqueConstraint("org_id", "key", "endpoint"),)

    org_id: Mapped[str] = mapped_column(String(36))
    key: Mapped[str] = mapped_column(String(200))
    endpoint: Mapped[str] = mapped_column(String(100))
    request_hash: Mapped[str] = mapped_column(String(64))
    response: Mapped[dict] = mapped_column(JSON)


def idempotent(db: Session, org_id: str, key: str | None, endpoint: str, request_body: Any,
               fn: Callable[[], dict]) -> dict:
    if not key:
        out = fn()
        db.commit()
        return out
    h = hashlib.sha256(json.dumps(request_body, sort_keys=True, default=str).encode()).hexdigest()
    prev = db.scalar(select(IdempotencyRecord).where(IdempotencyRecord.org_id == org_id,
                                                     IdempotencyRecord.key == key,
                                                     IdempotencyRecord.endpoint == endpoint))
    if prev:
        if prev.request_hash != h:
            raise Conflict("This Idempotency-Key was used with a different request", code="idempotency_mismatch")
        return prev.response
    out = fn()
    db.add(IdempotencyRecord(org_id=org_id, key=key, endpoint=endpoint, request_hash=h, response=out))
    db.commit()
    return out
