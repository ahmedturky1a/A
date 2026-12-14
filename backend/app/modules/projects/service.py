from __future__ import annotations

from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.errors import NotFound
from app.modules.projects.models import Project, ProjectVersion


def get_project(db: Session, org_id: str, project_id: str) -> Project:
    p = db.scalar(select(Project).where(Project.id == project_id, Project.org_id == org_id))
    if not p or p.status == "archived":
        raise NotFound("Project not found")
    return p


def add_version(db: Session, project: Project, kind: str, data: dict[str, Any], *, note: str = "",
                user_id: str | None = None) -> ProjectVersion:
    n = db.scalar(select(func.coalesce(func.max(ProjectVersion.version_no), 0))
                  .where(ProjectVersion.project_id == project.id, ProjectVersion.kind == kind)) or 0
    v = ProjectVersion(project_id=project.id, org_id=project.org_id, kind=kind, version_no=n + 1, data=data,
                       note=note, created_by=user_id)
    db.add(v)
    db.flush()
    return v


def latest_version(db: Session, project_id: str, kind: str) -> ProjectVersion | None:
    return db.scalar(select(ProjectVersion).where(ProjectVersion.project_id == project_id,
                                                  ProjectVersion.kind == kind)
                     .order_by(ProjectVersion.version_no.desc()).limit(1))
