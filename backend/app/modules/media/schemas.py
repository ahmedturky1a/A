from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.modules.media.models import MEDIA_KINDS

MediaKind = Literal[MEDIA_KINDS]  # type: ignore[valid-type]


class MediaOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    project_id: str | None
    kind: str
    filename: str
    mime: str
    size_bytes: int
    sha256: str | None
    status: str
    source: str
    duration_seconds: float | None
    width: int | None
    height: int | None
    meta: dict
    created_at: datetime


class UploadInitIn(BaseModel):
    filename: str = Field(min_length=1, max_length=255)
    size_bytes: int = Field(gt=0)
    mime: str = Field(max_length=100)
    kind: MediaKind = "video"
    project_id: str | None = None
    sha256: str | None = Field(default=None, pattern="^[0-9a-f]{64}$")
    allow_duplicate: bool = False


class PartUrl(BaseModel):
    number: int
    url: str


class UploadInitOut(BaseModel):
    upload_session_id: str | None
    asset_id: str
    part_size: int
    total_parts: int
    parts: list[PartUrl]
    duplicate_of: str | None = None
    method: str = "PUT"


class UploadStatusOut(BaseModel):
    upload_session_id: str
    status: str
    part_size: int
    total_parts: int
    received_parts: list[int]
    missing_parts: list[int]
    bytes_received: int
    total_size: int


class PartUrlsIn(BaseModel):
    parts: list[int] = Field(min_length=1, max_length=1000)


class CompletePart(BaseModel):
    number: int
    etag: str


class UploadCompleteIn(BaseModel):
    upload_session_id: str
    parts: list[CompletePart] | None = None  # optional; the server lists parts itself


class DownloadUrlOut(BaseModel):
    url: str
    expires_in: int
