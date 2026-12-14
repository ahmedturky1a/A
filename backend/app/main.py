"""FastAPI application: every module's router under /api/v1, structured errors, request ids."""
from __future__ import annotations

import logging
import uuid
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware

from app.core.config import get_settings
from app.core.db import SessionLocal, init_db
from app.core.errors import install_error_handlers

log = logging.getLogger("ccs")


def _routers():
    from app.modules.admin.router import router as admin
    from app.modules.agents.router import router as agents
    from app.modules.analytics.router import router as analytics
    from app.modules.audit_logs.router import router as audit
    from app.modules.authentication.router import router as auth
    from app.modules.billing.router import router as billing
    from app.modules.branding.router import router as branding
    from app.modules.creative_orchestrator.router import router as production
    from app.modules.jobs.router import router as jobs
    from app.modules.media.router import router as media
    from app.modules.model_router.router import router as model_router
    from app.modules.notifications.router import router as notifications
    from app.modules.organizations.router import router as orgs
    from app.modules.projects.router import router as projects
    from app.modules.skills.router import router as skills
    from app.modules.storage.router import router as storage
    from app.modules.subscriptions.router import router as subscriptions
    from app.modules.uploads.router import router as uploads
    from app.modules.users.router import router as users
    return [auth, users, orgs, subscriptions, billing, projects, production, media, uploads, storage, jobs,
            model_router, agents, skills, branding, notifications, audit, analytics, admin]


@asynccontextmanager
async def lifespan(app: FastAPI):
    import app.modules.creative_orchestrator.pipeline  # noqa: F401 - registers the production pipelines
    s = get_settings()
    if s.auto_create_tables:
        init_db()
    if s.job_executor != "celery":
        # in-process workers: pick up jobs left running by a previous process
        from app.modules.jobs.pipeline import recover_stalled
        db = SessionLocal()
        try:
            recover_stalled(db, stale_after_seconds=0)
        finally:
            db.close()
    yield


def create_app() -> FastAPI:
    s = get_settings()
    if s.env == "production":
        import os
        missing = [k for k in ("CCS_JWT_SECRET", "CCS_DATABASE_URL") if not os.environ.get(k)]
        if missing:
            raise RuntimeError(f"Set {', '.join(missing)} before starting in production")
    app = FastAPI(title="Claude Creative Studio API", version="1.0.0", lifespan=lifespan,
                  openapi_url=f"{s.api_prefix}/openapi.json", docs_url=f"{s.api_prefix}/docs")
    app.add_middleware(CORSMiddleware, allow_origins=s.cors_origins, allow_credentials=False,
                       allow_methods=["*"], allow_headers=["*"])

    @app.middleware("http")
    async def request_id(request: Request, call_next):
        rid = request.headers.get("X-Request-Id") or uuid.uuid4().hex
        request.state.request_id = rid
        response = await call_next(request)
        response.headers["X-Request-Id"] = rid
        return response

    install_error_handlers(app)
    for r in _routers():
        app.include_router(r, prefix=s.api_prefix)

    @app.get("/health")
    def health():
        return {"status": "ok"}

    @app.get(f"{s.api_prefix}/health")
    def health_v1():
        from app.modules.providers.registry import providers
        return {"status": "ok", "env": s.env, "executor": s.job_executor,
                "providers": {p.id: p.is_configured() for p in providers().values() if p.implemented}}

    return app


app = create_app()
