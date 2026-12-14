from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict


class StageOut(BaseModel):
    name: str
    label: str
    status: str
    progress: float
    attempts: int
    started_at: str | None = None
    finished_at: str | None = None
    error: str | None = None


class JobOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    project_id: str | None
    kind: str
    status: str
    stage: str | None
    stages: list[StageOut]
    progress: float
    message: str
    result: dict
    error: dict | None
    retry_count: int
    cost_estimate_credits: int
    cost_credits: int
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None


class JobEventOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    at: datetime
    level: str
    stage: str | None
    message: str
    data: dict


class RetryIn(BaseModel):
    from_stage: str | None = None
