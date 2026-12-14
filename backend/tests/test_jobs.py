from __future__ import annotations

import pytest


@pytest.fixture()
def pipe(user, monkeypatch):
    from app.modules.jobs import pipeline as P
    monkeypatch.setattr(P.time, "sleep", lambda s: None)
    calls = {"a": 0, "b": 0, "c": 0, "mode": "ok"}

    def a(ctx):
        calls["a"] += 1
        return {"value": 41}

    def b(ctx):
        calls["b"] += 1
        if calls["mode"] == "flaky" and calls["b"] < 3:
            raise P.RetryableError("provider 503")
        if calls["mode"] == "down":
            raise P.RetryableError("provider down")
        if calls["mode"] == "bug":
            raise ValueError("boom")
        return {"value": ctx.output_of("a")["value"] + 1}

    def c(ctx):
        calls["c"] += 1
        return {"answer": ctx.output_of("b")["value"]}

    P.register(P.Pipeline("t", [P.Stage("a", "A", 1, a), P.Stage("b", "B", 1, b), P.Stage("c", "C", 1, c)]))
    from app.core.db import SessionLocal
    calls["org"] = user.org_id
    yield P, calls, SessionLocal
    P.PIPELINES.pop("t", None)


def _job(P, SessionLocal, org):
    db = SessionLocal()
    j = P.create_job(db, org_id=org, kind="t", params={})
    db.commit()
    jid = j.id
    db.close()
    return jid


def _get(SessionLocal, jid):
    from app.modules.jobs.models import Job
    db = SessionLocal()
    j = db.get(Job, jid)
    db.expunge(j)
    db.close()
    return j


def test_runs_and_keeps_stage_outputs(pipe):
    P, calls, SL = pipe
    jid = _job(P, SL, calls["org"])
    assert P.run_job(jid) == "succeeded"
    j = _get(SL, jid)
    assert [s["status"] for s in j.stages] == ["succeeded"] * 3
    assert j.state["c"] == {"answer": 42} and j.progress == 1.0
    assert P.run_job(jid) == "succeeded" and calls["a"] == 1     # finished jobs are not re-run


def test_transient_errors_retry_then_dead_letter(pipe):
    P, calls, SL = pipe
    calls["mode"] = "flaky"
    jid = _job(P, SL, calls["org"])
    assert P.run_job(jid) == "succeeded"
    assert _get(SL, jid).retry_count == 2
    calls.update(mode="down", b=0)
    jid = _job(P, SL, calls["org"])
    assert P.run_job(jid) == "dead_letter"
    j = _get(SL, jid)
    assert j.error["code"] == "retries_exhausted" and j.error["stage"] == "b"


def test_failure_then_resume_skips_finished_stages(pipe):
    P, calls, SL = pipe
    calls["mode"] = "bug"
    jid = _job(P, SL, calls["org"])
    assert P.run_job(jid) == "failed"
    j = _get(SL, jid)
    assert [s["status"] for s in j.stages] == ["succeeded", "failed", "pending"]
    calls["mode"] = "ok"
    db = SL()
    from app.modules.jobs.models import Job
    P.prepare_retry(db, db.get(Job, jid))
    db.commit()
    db.close()
    assert P.run_job(jid) == "succeeded"
    assert calls["a"] == 1 and calls["c"] == 1    # stage a was not repeated
    # re-run from a chosen stage keeps everything before it
    db = SL()
    P.prepare_retry(db, db.get(Job, jid), from_stage="c")
    db.commit()
    db.close()
    assert P.run_job(jid) == "succeeded" and calls["b"] == 2 and calls["c"] == 2


def test_cancel_and_recover_after_worker_stop(pipe):
    P, calls, SL = pipe
    from app.modules.jobs.models import Job
    jid = _job(P, SL, calls["org"])
    db = SL()
    db.get(Job, jid).cancel_requested = True
    db.commit()
    db.close()
    assert P.run_job(jid) == "cancelled"
    # a job left "running" by a dead worker is picked up again
    jid = _job(P, SL, calls["org"])
    db = SL()
    j = db.get(Job, jid)
    j.status = "running"
    j.stages = [{**s, "status": "succeeded"} if s["name"] == "a" else s for s in j.stages]
    j.state = {"a": {"value": 1}}
    db.commit()
    from app.core.config import get_settings
    assert get_settings().job_executor == "sync"
    assert P.recover_stalled(db, 0) == [jid]
    db.close()
    j = _get(SL, jid)
    assert j.status == "succeeded" and j.state["c"] == {"answer": 2}


def test_credits_reserved_and_unused_refunded(user):
    from app.modules.billing import service as B
    from app.core.db import SessionLocal
    from app.modules.jobs import pipeline as P
    db = SessionLocal()
    start = B.balance(db, user.org_id)
    p = user.post("/projects", json={"name": "c", "project_type": "motion_graphics", "request_text": "Hello there",
                                     "settings": {"duration_seconds": 4, "quality": "720p", "voiceover": False,
                                                  "music": False, "subtitles": False, "platforms": ["web"],
                                                  "language": "en", "budget_credits": 5000}}).json()
    job = user.post(f"/projects/{p['id']}/produce", json={"use_approved_plan": False}).json()
    job = user.get(f"/jobs/{job['id']}").json()
    assert job["status"] == "succeeded", job["error"]
    db.expire_all()
    spent = start - B.balance(db, user.org_id)
    assert spent == job["cost_credits"] and spent < job["cost_estimate_credits"] + 1
    db.close()
