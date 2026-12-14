from __future__ import annotations

from sqlalchemy import JSON, ForeignKey, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base, IdMixin, TimestampMixin

ORG_KINDS = ("individual", "doctor", "clinic", "hospital", "restaurant", "company", "agency", "creator")
ROLES = ("viewer", "editor", "admin", "owner")


class Organization(IdMixin, TimestampMixin, Base):
    """A tenant. Every tenant-owned row carries org_id and every query filters on it."""
    __tablename__ = "organizations"

    name: Mapped[str] = mapped_column(String(200))
    kind: Mapped[str] = mapped_column(String(32), default="individual")
    settings: Mapped[dict] = mapped_column(JSON, default=dict)


class Membership(IdMixin, TimestampMixin, Base):
    __tablename__ = "memberships"
    __table_args__ = (UniqueConstraint("org_id", "user_id"),)

    org_id: Mapped[str] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"), index=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    role: Mapped[str] = mapped_column(String(16), default="viewer")
