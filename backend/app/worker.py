"""Celery worker for production: `celery -A app.worker worker -l info` and `celery -A app.worker beat`."""
from __future__ import annotations

from celery import Celery

from app.core.config import get_settings

s = get_settings()
celery_app = Celery("ccs", broker=s.redis_url, backend=s.redis_url)
celery_app.conf.update(task_acks_late=True, worker_prefetch_multiplier=1, task_reject_on_worker_lost=True,
                       beat_schedule={"recover-stalled": {"task": "ccs.recover_stalled", "schedule": 120.0}})


@celery_app.task(name="ccs.run_job", bind=True, max_retries=0)
def run_job_task(self, job_id: str) -> str:
    import app.modules.creative_orchestrator.pipeline  # noqa: F401
    from app.modules.jobs.pipeline import run_job
    return run_job(job_id)


@celery_app.task(name="ccs.recover_stalled")
def recover_stalled_task() -> list[str]:
    from app.core.db import SessionLocal
    from app.modules.jobs.pipeline import recover_stalled
    db = SessionLocal()
    try:
        return recover_stalled(db)  # re-dispatches each recovered job
    finally:
        db.close()
