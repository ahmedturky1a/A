"""Endpoints that drive a production: analyse → plan → approve → produce → revise, plus the editable
timeline for professional mode."""
from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, BackgroundTasks, Depends, Header, Request
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.db import get_db
from app.core.errors import AppError, NotFound
from app.modules.agents.registry import select_agents
from app.modules.audit_logs.service import record
from app.modules.creative_orchestrator import planner, service
from app.modules.creative_orchestrator.schemas import CreativePlan, PlanOut, PlanRequest, ProduceIn, ReviseIn
from app.modules.jobs.models import Job
from app.modules.jobs.pipeline import dispatch
from app.modules.jobs.schemas import JobOut
from app.modules.projects.schemas import ProductionSettings, VersionOut
from app.modules.projects.service import add_version, get_project, latest_version
from app.modules.tenants.deps import TenantContext, require
from app.modules.timeline.schemas import Timeline
from app.modules.uploads.idempotency import idempotent

router = APIRouter(prefix="/projects", tags=["production"])


def _brand(db, project):
    from app.modules.branding.models import BrandKit
    if not project.brand_kit_id:
        return None
    b = db.get(BrandKit, project.brand_kit_id)
    return b if b is not None and b.org_id == project.org_id else None


@router.post("/{project_id}/analyze")
def analyze(project_id: str, ctx: TenantContext = Depends(require("project:write")), db: Session = Depends(get_db)):
    p = get_project(db, ctx.org.id, project_id)
    media = planner.project_media(db, p)
    a = planner.analyze_media(media, Path(get_settings().work_dir) / "analysis" / p.id)
    return {"assets": a["assets"]}


@router.post("/{project_id}/plan", response_model=PlanOut)
def plan(project_id: str, body: PlanRequest, request: Request,
         ctx: TenantContext = Depends(require("project:write")), db: Session = Depends(get_db)):
    """Writes a plan and its cost estimate without spending production credits (planning tokens are charged)."""
    p = get_project(db, ctx.org.id, project_id)
    s = ProductionSettings.model_validate(p.settings or {})
    media = planner.project_media(db, p)
    analysis = planner.analyze_media(media, Path(get_settings().work_dir) / "analysis" / p.id)
    spent = {"credits": 0}

    def on_cost(c: int) -> None:
        spent["credits"] += c

    brand = _brand(db, p)
    cp, source, skills = planner.make_plan(db, p, s, analysis, brand=brand, instructions=body.instructions,
                                           on_cost=on_cost)
    if spent["credits"]:
        from app.modules.billing.service import charge
        charge(db, p.org_id, spent["credits"], "planning", meta={"project_id": p.id})
    est = planner.estimate(cp, s)
    v = add_version(db, p, "plan", {**cp.model_dump(), "_source": source, "_estimate": est},
                    note=f"source: {source}", user_id=ctx.user.id)
    p.status = "planned"
    record(db, ctx, "project.plan", "project", p.id, {"source": source}, request)
    db.commit()
    agents = select_agents(p.project_type, planner.flags_for(p, s, media, brand))
    return PlanOut(version_no=v.version_no, source=source, plan=cp, estimate=est, agents=agents, skills=skills)


@router.put("/{project_id}/plan", response_model=VersionOut, status_code=201)
def edit_plan(project_id: str, body: CreativePlan, ctx: TenantContext = Depends(require("project:write")),
              db: Session = Depends(get_db)):
    """The client edits scenes, text or narration before approving (professional mode)."""
    p = get_project(db, ctx.org.id, project_id)
    s = ProductionSettings.model_validate(p.settings or {})
    media = planner.project_media(db, p)
    analysis = {"assets": [{"asset_id": m.id, "kind": m.kind, "duration": m.duration_seconds} for m in media]}
    cp = planner.normalize_plan(body, s, analysis)
    v = add_version(db, p, "plan", {**cp.model_dump(), "_source": "client", "_estimate": planner.estimate(cp, s)},
                    note="edited by client", user_id=ctx.user.id)
    db.commit()
    return v


@router.post("/{project_id}/plan/approve", response_model=VersionOut, status_code=201)
def approve_plan(project_id: str, request: Request, ctx: TenantContext = Depends(require("project:write")),
                 db: Session = Depends(get_db)):
    p = get_project(db, ctx.org.id, project_id)
    v = latest_version(db, p.id, "plan")
    if v is None:
        raise AppError("Write a plan first", code="no_plan")
    nv = add_version(db, p, "plan", {**v.data, "_approved": True, "_approved_by": ctx.user.id},
                     note=f"approved v{v.version_no}", user_id=ctx.user.id)
    record(db, ctx, "project.plan_approved", "project", p.id, {"version": nv.version_no}, request)
    db.commit()
    return nv


@router.post("/{project_id}/produce", response_model=JobOut, status_code=202)
def produce(project_id: str, body: ProduceIn, request: Request, background: BackgroundTasks,
            idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
            ctx: TenantContext = Depends(require("job:write")), db: Session = Depends(get_db)):
    p = get_project(db, ctx.org.id, project_id)

    def run() -> dict:
        job = service.start_production(db, p, user_id=ctx.user.id, use_approved_plan=body.use_approved_plan)
        record(db, ctx, "project.produce", "job", job.id, {"estimate": job.cost_estimate_credits}, request)
        db.flush()
        return {"job_id": job.id}

    out = idempotent(db, ctx.org.id, idempotency_key, f"produce:{p.id}", body.model_dump(), run)
    job = db.get(Job, out["job_id"])
    if job.status == "queued":
        background.add_task(dispatch, job.id)
    return job


@router.post("/{project_id}/revise", response_model=JobOut, status_code=202)
def revise(project_id: str, body: ReviseIn, request: Request, background: BackgroundTasks,
           ctx: TenantContext = Depends(require("job:write")), db: Session = Depends(get_db)):
    """Change the music, subtitles, settings or instructions and re-run only from the stage that changes."""
    from sqlalchemy import select
    p = get_project(db, ctx.org.id, project_id)
    if body.base_job_id:
        base = db.scalar(select(Job).where(Job.id == body.base_job_id, Job.org_id == ctx.org.id))
    else:
        base = db.scalar(select(Job).where(Job.project_id == p.id, Job.org_id == ctx.org.id, Job.kind == "produce",
                                           Job.status == "succeeded").order_by(Job.created_at.desc()).limit(1))
    if base is None:
        raise NotFound("No finished production to revise")
    job = service.revise(db, p, base, from_stage=body.from_stage, settings_patch=body.settings_patch,
                         instructions=body.instructions, user_id=ctx.user.id)
    record(db, ctx, "project.revise", "job", job.id, {"from_stage": body.from_stage}, request)
    db.commit()
    background.add_task(dispatch, job.id)
    return job


@router.get("/{project_id}/timeline", response_model=VersionOut)
def get_timeline(project_id: str, ctx: TenantContext = Depends(require("project:read")),
                 db: Session = Depends(get_db)):
    p = get_project(db, ctx.org.id, project_id)
    v = latest_version(db, p.id, "timeline")
    if v is None:
        raise NotFound("No timeline yet")
    return v


@router.put("/{project_id}/timeline", response_model=VersionOut, status_code=201)
def save_timeline(project_id: str, body: Timeline, ctx: TenantContext = Depends(require("project:write")),
                  db: Session = Depends(get_db)):
    p = get_project(db, ctx.org.id, project_id)
    from app.modules.media.service import get_asset
    for aid in body.asset_ids():
        get_asset(db, ctx.org.id, aid)  # every clip must point at this organisation's media
    v = add_version(db, p, "timeline", body.model_dump(), note="edited by client", user_id=ctx.user.id)
    db.commit()
    return v


@router.post("/{project_id}/render", response_model=JobOut, status_code=202)
def render(project_id: str, request: Request, background: BackgroundTasks,
           ctx: TenantContext = Depends(require("job:write")), db: Session = Depends(get_db)):
    p = get_project(db, ctx.org.id, project_id)
    job = service.start_render(db, p, user_id=ctx.user.id)
    record(db, ctx, "project.render", "job", job.id, {}, request)
    db.commit()
    background.add_task(dispatch, job.id)
    return job
