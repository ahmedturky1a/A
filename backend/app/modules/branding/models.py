from __future__ import annotations

from sqlalchemy import JSON, ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base, IdMixin, TimestampMixin

LOCKABLE = ("logo_asset_id", "colors", "fonts", "fixed_texts")


class BrandKit(IdMixin, TimestampMixin, Base):
    """The client's identity. Fields listed in `locked` can only change through an approved change request."""
    __tablename__ = "brand_kits"

    org_id: Mapped[str] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(120))
    logo_asset_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    colors: Mapped[dict] = mapped_column(JSON, default=dict)      # primary, secondary, accent, text
    fonts: Mapped[dict] = mapped_column(JSON, default=dict)       # title, body (font family names)
    fixed_texts: Mapped[dict] = mapped_column(JSON, default=dict) # e.g. slogan, legal line
    watermark: Mapped[dict] = mapped_column(JSON, default=dict)   # position, opacity, scale
    intro_asset_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    outro_asset_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    lower_third: Mapped[dict] = mapped_column(JSON, default=dict) # box_color, text_color
    subtitle_style: Mapped[dict] = mapped_column(JSON, default=dict)
    rules: Mapped[list] = mapped_column(JSON, default=list)       # free-text rules given to Claude
    locked: Mapped[list] = mapped_column(JSON, default=lambda: list(LOCKABLE))
    version: Mapped[int] = mapped_column(default=1)


class BrandChangeRequest(IdMixin, TimestampMixin, Base):
    __tablename__ = "brand_change_requests"

    org_id: Mapped[str] = mapped_column(String(36), index=True)
    brand_kit_id: Mapped[str] = mapped_column(ForeignKey("brand_kits.id", ondelete="CASCADE"), index=True)
    changes: Mapped[dict] = mapped_column(JSON, default=dict)
    status: Mapped[str] = mapped_column(String(16), default="pending")  # pending | approved | rejected
    requested_by: Mapped[str | None] = mapped_column(String(36), nullable=True)
    decided_by: Mapped[str | None] = mapped_column(String(36), nullable=True)
    reason: Mapped[str] = mapped_column(String(300), default="")
