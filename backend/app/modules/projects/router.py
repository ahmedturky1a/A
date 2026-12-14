from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.core.errors import NotFound
from app.core.pagination import Page, PageParams, page_params, paginate
from app.modules.audit_logs.service import record
from app.modules.media.models import MediaAsset
from app.modules.media.schemas import MediaOut
from app.modules.projects.models import Project, ProjectVersion
from app.modules.projects.schemas import (FeedbackIn, ProjectCreate, ProjectMemoryOut, ProjectOut, ProjectUpdate,
                                          VersionCreate, VersionOut)
from app.modules.projects.service import add_version, get_project
from app.modules.tenants.deps import TenantContext, require

router = APIRouter(prefix="/projects", tags=["projects"])


@router.post("", response_model=ProjectOut, status_code=201)
def create_project(body: ProjectCreate, request: Request, ctx: TenantContext = Depends(require("project:write")),
                   db: Session = Depends(get_db)):
    p = Project(org_id=ctx.org.id, name=body.name, project_type=body.project_type, mode=body.mode,
                request_text=body.request_text, settings=body.settings.model_dump(), brand_kit_id=body.brand_kit_id,
                created_by=ctx.user.id)
    db.add(p)
    db.flush()
    if body.request_text:
        add_version(db, p, "instructions", {"text": body.request_text}, note="initial request", user_id=ctx.user.id)
    record(db, ctx, "project.create", "project", p.id, {"type": p.project_type}, request)
    db.commit()
    return p


@router.get("", response_model=Page[ProjectOut])
def list_projects(ctx: TenantContext = Depends(require("project:read")), db: Session = Depends(get_db),
                  p: PageParams = Depends(page_params), status: str | None = Query(default=None)):
    stmt = select(Project).where(Project.org_id == ctx.org.id, Project.status != "archived")
    if status:
        stmt = stmt.where(Project.status == status)
    items, total = paginate(db, stmt.order_by(Project.updated_at.desc()), p)
    return Page(items=[ProjectOut.model_validate(i) for i in items], total=total, limit=p.limit, offset=p.offset)


@router.get("/{project_id}", response_model=ProjectOut)
def get_one(project_id: str, ctx: TenantContext = Depends(require("project:read")), db: Session = Depends(get_db)):
    return get_project(db, ctx.org.id, project_id)


@router.patch("/{project_id}", response_model=ProjectOut)
def update_project(project_id: str, body: ProjectUpdate, ctx: TenantContext = Depends(require("project:write")),
                   db: Session = Depends(get_db)):
    p = get_project(db, ctx.org.id, project_id)
    data = body.model_dump(exclude_none=True)
    if "settings" in data:
        p.settings = {**(p.settings or {}), **data.pop("settings")}
    if "request_text" in data and data["request_text"] != p.request_text:
        add_version(db, p, "instructions", {"text": data["request_text"]}, user_id=ctx.user.id)
    for k, v in data.items():
        setattr(p, k, v)
    db.commit()
    return p


@router.delete("/{project_id}", status_code=204)
def archive_project(project_id: str, request: Request, ctx: TenantContext = Depends(require("project:write")),
                    db: Session = Depends(get_db)):
    p = get_project(db, ctx.org.id, project_id)
    p.status = "archived"
    record(db, ctx, "project.archive", "project", p.id, {}, request)
    db.commit()


@router.get("/{project_id}/memory", response_model=ProjectMemoryOut)
def memory(project_id: str, ctx: TenantContext = Depends(require("project:read")), db: Session = Depends(get_db)):
    p = get_project(db, ctx.org.id, project_id)
    counts = dict(db.execute(select(ProjectVersion.kind, func.count()).where(ProjectVersion.project_id == p.id)
                             .group_by(ProjectVersion.kind)).all())
    latest = {}
    for kind in counts:
        v = db.scalar(select(ProjectVersion).where(ProjectVersion.project_id == p.id, ProjectVersion.kind == kind)
                      .order_by(ProjectVersion.version_no.desc()).limit(1))
        latest[kind] = VersionOut.model_validate(v)
    media = db.execute(select(MediaAsset.id, MediaAsset.kind).where(MediaAsset.org_id == ctx.org.id,
                                                                     MediaAsset.project_id == p.id,
                                                                     MediaAsset.status == "ready")).all()
    return ProjectMemoryOut(project=ProjectOut.model_validate(p), latest=latest, version_counts=counts,
                            media_asset_ids=[m for m, k in media if k != "deliverable"],
                            deliverable_ids=[m for m, k in media if k == "deliverable"])


@router.get("/{project_id}/versions", response_model=list[VersionOut])
def versions(project_id: str, kind: str | None = None, ctx: TenantContext = Depends(require("project:read")),
             db: Session = Depends(get_db)):
    p = get_project(db, ctx.org.id, project_id)
    stmt = select(ProjectVersion).where(ProjectVersion.project_id == p.id)
    if kind:
        stmt = stmt.where(ProjectVersion.kind == kind)
    return db.scalars(stmt.order_by(ProjectVersion.kind, ProjectVersion.version_no.desc())).all()


@router.post("/{project_id}/versions", response_model=VersionOut, status_code=201)
def create_version(project_id: str, body: VersionCreate, ctx: TenantContext = Depends(require("project:write")),
                   db: Session = Depends(get_db)):
    p = get_project(db, ctx.org.id, project_id)
    if body.kind == "timeline":
        from app.modules.timeline.schemas import Timeline

        Timeline.model_validate(body.data)  # reject malformed timelines up front
    v = add_version(db, p, body.kind, body.data, note=body.note, user_id=ctx.user.id)
    db.commit()
    return v


@router.post("/{project_id}/versions/{version_id}/restore", response_model=VersionOut, status_code=201)
def restore_version(project_id: str, version_id: str, ctx: TenantContext = Depends(require("project:write")),
                    db: Session = Depends(get_db)):
    p = get_project(db, ctx.org.id, project_id)
    old = db.scalar(select(ProjectVersion).where(ProjectVersion.id == version_id, ProjectVersion.project_id == p.id))
    if not old:
        raise NotFound("Version not found")
    v = add_version(db, p, old.kind, old.data, note=f"restored from v{old.version_no}", user_id=ctx.user.id)
    db.commit()
    return v


@router.post("/{project_id}/feedback", response_model=VersionOut, status_code=201)
def feedback(project_id: str, body: FeedbackIn, ctx: TenantContext = Depends(require("project:write")),
             db: Session = Depends(get_db)):
    p = get_project(db, ctx.org.id, project_id)
    v = add_version(db, p, "feedback", body.model_dump(), user_id=ctx.user.id)
    db.commit()
    return v


@router.get("/{project_id}/deliverables", response_model=list[MediaOut])
def deliverables(project_id: str, ctx: TenantContext = Depends(require("project:read")),
                 db: Session = Depends(get_db)):
    p = get_project(db, ctx.org.id, project_id)
    return db.scalars(select(MediaAsset).where(MediaAsset.org_id == ctx.org.id, MediaAsset.project_id == p.id,
                                               MediaAsset.kind == "deliverable", MediaAsset.status == "ready")
                      .order_by(MediaAsset.created_at.desc())).all()
