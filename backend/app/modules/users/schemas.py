from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    email: str
    full_name: str
    locale: str
    email_verified: bool
    is_guest: bool = False
    created_at: datetime


class UserUpdate(BaseModel):
    full_name: str | None = Field(default=None, max_length=200)
    locale: str | None = Field(default=None, pattern="^(ar|en)$")


class MembershipOut(BaseModel):
    org_id: str
    org_name: str
    role: str


class MeOut(UserOut):
    memberships: list[MembershipOut] = []
