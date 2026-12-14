from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict, EmailStr, Field

from app.modules.organizations.models import ORG_KINDS, ROLES


class OrgCreate(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    kind: str = Field(default="individual", pattern="^(" + "|".join(ORG_KINDS) + ")$")


class OrgOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    name: str
    kind: str
    settings: dict
    created_at: datetime


class OrgUpdate(BaseModel):
    name: str | None = Field(default=None, max_length=200)
    settings: dict | None = None


class MemberAdd(BaseModel):
    email: EmailStr
    role: str = Field(default="editor", pattern="^(" + "|".join(ROLES) + ")$")


class MemberOut(BaseModel):
    user_id: str
    email: str
    full_name: str
    role: str
