from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.modules.projects.models import PROJECT_TYPES, VERSION_KINDS

ProjectType = Literal[PROJECT_TYPES]  # type: ignore[valid-type]
VersionKind = Literal[VERSION_KINDS]  # type: ignore[valid-type]


class ProductionSettings(BaseModel):
    duration_seconds: float = Field(default=30, gt=0, le=7200)
    aspect_ratio: Literal["16:9", "9:16", "1:1", "4:5", "21:9"] = "16:9"
    quality: Literal["720p", "1080p", "4k"] = "1080p"
    fps: int = Field(default=30, ge=12, le=60)
    language: str = Field(default="ar", max_length=8)
    style: str = Field(default="cinematic", max_length=60)
    tier: Literal["economy", "balanced", "premium"] = "balanced"
    budget_credits: int | None = Field(default=None, ge=0)
    platforms: list[str] = Field(default_factory=lambda: ["youtube"])
    voiceover: bool = True
    subtitles: bool = True
    music: bool = True
    music_mood: str = Field(default="calm", max_length=40)
    voice_id: str | None = Field(default=None, max_length=80)
    subtitle_mode: Literal["burn", "soft", "both"] = "burn"
    target_languages: list[str] = Field(default_factory=list)
    medical_disclaimer: str | None = Field(default=None, max_length=300)


class ProjectCreate(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    project_type: ProjectType = "new_video"
    mode: Literal["automatic", "professional"] = "automatic"
    request_text: str = Field(default="", max_length=20000)
    settings: ProductionSettings = Field(default_factory=ProductionSettings)
    brand_kit_id: str | None = None


class ProjectUpdate(BaseModel):
    name: str | None = Field(default=None, max_length=200)
    mode: Literal["automatic", "professional"] | None = None
    request_text: str | None = Field(default=None, max_length=20000)
    settings: ProductionSettings | None = None
    brand_kit_id: str | None = None


class ProjectOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    name: str
    project_type: str
    mode: str
    status: str
    request_text: str
    settings: dict
    brand_kit_id: str | None
    created_at: datetime
    updated_at: datetime


class VersionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    kind: str
    version_no: int
    data: dict[str, Any]
    note: str
    created_at: datetime


class VersionCreate(BaseModel):
    kind: VersionKind
    data: dict[str, Any]
    note: str = Field(default="", max_length=500)


class FeedbackIn(BaseModel):
    text: str = Field(min_length=1, max_length=5000)
    scene_index: int | None = None
    rating: int | None = Field(default=None, ge=1, le=5)


class ProjectMemoryOut(BaseModel):
    project: ProjectOut
    latest: dict[str, VersionOut]
    version_counts: dict[str, int]
    media_asset_ids: list[str]
    deliverable_ids: list[str]
