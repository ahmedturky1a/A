from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, field_validator

HEX = r"^#[0-9A-Fa-f]{6}$"


class Colors(BaseModel):
    primary: str = Field("#1E3A8A", pattern=HEX)
    secondary: str = Field("#0EA5E9", pattern=HEX)
    accent: str = Field("#F59E0B", pattern=HEX)
    text: str = Field("#FFFFFF", pattern=HEX)


class BrandKitIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    logo_asset_id: str | None = None
    colors: Colors = Field(default_factory=Colors)
    fonts: dict[str, str] = Field(default_factory=dict)
    fixed_texts: dict[str, str] = Field(default_factory=dict)
    watermark: dict = Field(default_factory=lambda: {"position": "top_right", "opacity": 0.9, "scale": 0.12})
    intro_asset_id: str | None = None
    outro_asset_id: str | None = None
    lower_third: dict = Field(default_factory=dict)
    subtitle_style: dict = Field(default_factory=dict)
    rules: list[str] = Field(default_factory=list, max_length=50)
    locked: list[str] | None = None

    @field_validator("locked")
    @classmethod
    def _lockable(cls, v):
        from app.modules.branding.models import LOCKABLE
        if v is not None and any(x not in LOCKABLE for x in v):
            raise ValueError(f"locked fields must be among {LOCKABLE}")
        return v


class BrandKitPatch(BaseModel):
    name: str | None = Field(None, max_length=120)
    logo_asset_id: str | None = None
    colors: Colors | None = None
    fonts: dict[str, str] | None = None
    fixed_texts: dict[str, str] | None = None
    watermark: dict | None = None
    intro_asset_id: str | None = None
    outro_asset_id: str | None = None
    lower_third: dict | None = None
    subtitle_style: dict | None = None
    rules: list[str] | None = None


class BrandKitOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    name: str
    logo_asset_id: str | None
    colors: dict
    fonts: dict
    fixed_texts: dict
    watermark: dict
    intro_asset_id: str | None
    outro_asset_id: str | None
    lower_third: dict
    subtitle_style: dict
    rules: list
    locked: list
    version: int
    updated_at: datetime


class ChangeRequestOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    brand_kit_id: str
    changes: dict
    status: str
    requested_by: str | None
    decided_by: str | None
    reason: str
    created_at: datetime


class DecisionIn(BaseModel):
    approve: bool
    reason: str = Field("", max_length=300)
