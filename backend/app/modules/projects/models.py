from __future__ import annotations

from sqlalchemy import JSON, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base, IdMixin, TimestampMixin

PROJECT_TYPES = ("new_video", "edit_existing", "images_to_video", "text_to_video", "advertisement",
                 "motion_graphics", "medical", "educational", "auto_edit", "custom")
PROJECT_STATUSES = ("draft", "planning", "planned", "producing", "completed", "failed", "archived")
VERSION_KINDS = ("brief", "instructions", "script", "storyboard", "plan", "timeline", "subtitles", "render",
                 "quality_report", "feedback", "provider_choices")


class Project(IdMixin, TimestampMixin, Base):
    __tablename__ = "projects"

    org_id: Mapped[str] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(200))
    project_type: Mapped[str] = mapped_column(String(32), default="new_video")
    mode: Mapped[str] = mapped_column(String(16), default="automatic")  # automatic | professional
    status: Mapped[str] = mapped_column(String(16), default="draft", index=True)
    request_text: Mapped[str] = mapped_column(Text, default="")
    settings: Mapped[dict] = mapped_column(JSON, default=dict)
    brand_kit_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    created_by: Mapped[str | None] = mapped_column(String(36), nullable=True)


class ProjectVersion(IdMixin, TimestampMixin, Base):
    """Project memory: every brief, script, storyboard, plan, timeline, subtitle set, render and QA
    report is an immutable, numbered version. Rollback creates a new version from an old one."""
    __tablename__ = "project_versions"
    __table_args__ = (UniqueConstraint("project_id", "kind", "version_no"),)

    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    org_id: Mapped[str] = mapped_column(String(36), index=True)
    kind: Mapped[str] = mapped_column(String(32), index=True)
    version_no: Mapped[int] = mapped_column(Integer)
    data: Mapped[dict] = mapped_column(JSON, default=dict)
    note: Mapped[str] = mapped_column(String(500), default="")
    created_by: Mapped[str | None] = mapped_column(String(36), nullable=True)
