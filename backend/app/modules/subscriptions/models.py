from __future__ import annotations

from datetime import datetime

from sqlalchemy import DateTime, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base, IdMixin, TimestampMixin


class Subscription(IdMixin, TimestampMixin, Base):
    __tablename__ = "subscriptions"

    org_id: Mapped[str] = mapped_column(String(36), unique=True, index=True)
    plan: Mapped[str] = mapped_column(String(32), default="free")
    status: Mapped[str] = mapped_column(String(16), default="active")  # active | past_due | cancelled
    monthly_credits: Mapped[int] = mapped_column(Integer, default=0)
    period_end: Mapped[datetime] = mapped_column(DateTime(timezone=True))
