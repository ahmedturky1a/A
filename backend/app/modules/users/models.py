from __future__ import annotations

from sqlalchemy import Boolean, String, false as sa_false
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base, IdMixin, TimestampMixin


class User(IdMixin, TimestampMixin, Base):
    __tablename__ = "users"

    email: Mapped[str] = mapped_column(String(320), unique=True, index=True)
    password_hash: Mapped[str] = mapped_column(String(200))
    full_name: Mapped[str] = mapped_column(String(200), default="")
    locale: Mapped[str] = mapped_column(String(8), default="ar")
    email_verified: Mapped[bool] = mapped_column(Boolean, default=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    is_superadmin: Mapped[bool] = mapped_column(Boolean, default=False)
    # A guest account is made without an email or password, so the app can be tried at once;
    # it can later be turned into a normal account with /auth/guest/upgrade.
    is_guest: Mapped[bool] = mapped_column(Boolean, default=False, server_default=sa_false())
