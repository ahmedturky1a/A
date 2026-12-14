"""Starting, costing and revising productions."""
from __future__ import annotations

from sqlalchemy.orm import Session

from app.core.errors import AppError
from app.modules.billing.service import charge, ensure_affordable
from app.modules.creative_orchestrator import pipeline as _pipeline  # noqa: F401  (registers the pipelines)
from app.modules.creative_orchestrator import planner
from app.modules.creative_orchestrator.schemas import CreativePlan
from app.modules.jobs.models import Job
from app.modules.jobs.pipeline import PIPELINES, create_job, new_stages
from app.modules.projects.models import Project
from app.modules.projects.schemas import ProductionSettings
from app.modules.projects.service import latest_version


def reserve_for_job(db: Session, job: Job) -> None:
    """Holds the estimated credits before work starts; what is not spent is refunded when the job ends."""
    need = max(0, (job.cost_estimate_credits or 0) - (job.reserved_credits or 0) + (job.cost_credits or 0))
    if need <= 0:
        return
    budget = (job.params.get("settings") or {}).get("budget_credits")
    ensure_affordable(db, job.org_id, need, budget_credits=budget)
    charge(db, job.org_id, need, "job_reservation", job_id=job.id)
    job.reserved_credits = (job.reserved_credits or 0) + need


def approved_plan(db: Session, project: Project) -> dict | None:
    v = latest_version(db, project.id, "plan")
    if v is None or not (v.data or {}).get("_approved"):
        return None
    return {k: val for k, val in v.data.items() if not k.startswith("_")}


def start_production(db: Session, project: Project, *, user_id: str | None, use_approved_plan: bool = True,
                     instructions: str = "") -> Job:
    s = ProductionSettings.model_validate(project.settings or {})
    plan = approved_plan(db, project) if use_approved_plan else None
    if project.mode == "professional" and plan is None and use_approved_plan:
        raise AppError("Professional mode needs an approved plan first", code="plan_not_approved")
    est = planner.estimate(CreativePlan.model_validate(plan), s)["credits"] if plan else \
        planner.estimate(planner.rule_based_plan(project, s, {"assets": []}), s)["credits"] + 10
    params = {"settings": s.model_dump(), "approved_plan": plan, "instructions": instructions}
    job = create_job(db, org_id=project.org_id, kind="produce", params=params, project_id=project.id,
                     user_id=user_id, estimate_credits=est, timeout_seconds=max(1800, int(s.duration_seconds * 60)))
    reserve_for_job(db, job)
    return job


def start_render(db: Session, project: Project, *, user_id: str | None) -> Job:
    if latest_version(db, project.id, "timeline") is None:
        raise AppError("Save a timeline before rendering", code="no_timeline")
    s = ProductionSettings.model_validate(project.settings or {})
    job = create_job(db, org_id=project.org_id, kind="render", params={"settings": s.model_dump()},
                     project_id=project.id, user_id=user_id, estimate_credits=5)
    reserve_for_job(db, job)
    return job


def revise(db: Session, project: Project, base: Job, *, from_stage: str, settings_patch: dict,
           instructions: str, user_id: str | None) -> Job:
    """New job that reuses every stage before `from_stage` from an earlier job (e.g. change the music
    without re-planning or regenerating scenes)."""
    if base.project_id != project.id or base.kind != "produce":
        raise AppError("Pick a production job of this project", code="invalid_base_job")
    names = [s.name for s in PIPELINES["produce"].stages]
    if from_stage not in names:
        raise AppError("Unknown stage", code="invalid_value", details=names)
    cut = names.index(from_stage)
    reuse = names[:cut]
    missing = [n for n in reuse if n not in (base.state or {})]
    if missing:
        raise AppError("The earlier job did not finish these stages", code="cannot_reuse", details=missing)
    merged = {**(project.settings or {}), **settings_patch}
    s = ProductionSettings.model_validate(merged)
    project.settings = s.model_dump()
    params = {**base.params, "settings": s.model_dump(), "instructions": instructions or base.params.get("instructions", ""),
              "revision_of": base.id, "music_seed": int(base.params.get("music_seed", 7)) + 1}
    job = create_job(db, org_id=project.org_id, kind="produce", params=params, project_id=project.id, user_id=user_id,
                     skip=reuse, estimate_credits=max(5, base.cost_estimate_credits // 2))
    job.state = {k: v for k, v in (base.state or {}).items() if k in reuse}
    job.stages = [{**st, "status": "skipped", "progress": 1.0} if st["name"] in reuse else st
                  for st in new_stages("produce", reuse)]
    reserve_for_job(db, job)
    return job
