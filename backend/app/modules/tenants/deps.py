"""Tenant isolation and RBAC.

Every tenant-scoped endpoint depends on `require(<permission>)`, which:
1. authenticates the bearer token and its server-side session,
2. resolves the active organization from the X-Org-Id header (or the user's first membership),
3. checks the user is a member of that organization and that their role grants the permission.
Services then receive `ctx.org.id` and must filter every query by it.
"""
from __future__ import annotations

from dataclasses import dataclass

from fastapi import Depends, Header, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.db import get_db, utcnow
from app.core.errors import Forbidden, Unauthorized
from app.core.security import decode_access_token
from app.modules.organizations.models import Membership, Organization
from app.modules.users.models import User

ROLE_PERMISSIONS: dict[str, set[str]] = {
    "viewer": {"project:read", "media:read", "job:read", "brand:read", "billing:read"},
}
ROLE_PERMISSIONS["editor"] = ROLE_PERMISSIONS["viewer"] | {"project:write", "media:write", "job:write", "brand:write"}
ROLE_PERMISSIONS["admin"] = ROLE_PERMISSIONS["editor"] | {"member:manage", "org:write", "provider:read", "audit:read"}
ROLE_PERMISSIONS["owner"] = ROLE_PERMISSIONS["admin"] | {"billing:write", "org:delete"}

_bearer = HTTPBearer(auto_error=False)


@dataclass
class TenantContext:
    user: User
    org: Organization
    role: str
    session_id: str | None = None

    def can(self, perm: str) -> bool:
        return perm in ROLE_PERMISSIONS.get(self.role, set())


def get_current_user(request: Request, creds: HTTPAuthorizationCredentials | None = Depends(_bearer),
                     db: Session = Depends(get_db)) -> User:
    from app.modules.authentication.models import UserSession

    if not creds:
        raise Unauthorized("Missing bearer token")
    payload = decode_access_token(creds.credentials)
    sess = db.get(UserSession, payload.get("sid"))
    if not sess or sess.revoked_at is not None or sess.user_id != payload["sub"]:
        raise Unauthorized("Session has ended", code="session_revoked")
    user = db.get(User, payload["sub"])
    if not user or not user.is_active:
        raise Unauthorized("Account disabled")
    request.state.session_id = sess.id
    request.state.user_id = user.id
    sess.last_used_at = utcnow()
    db.commit()
    return user


def get_tenant(request: Request, user: User = Depends(get_current_user), db: Session = Depends(get_db),
               x_org_id: str | None = Header(default=None)) -> TenantContext:
    stmt = select(Membership).where(Membership.user_id == user.id)
    if x_org_id:
        stmt = stmt.where(Membership.org_id == x_org_id)
    m = db.scalars(stmt.order_by(Membership.created_at)).first()
    if not m:
        # Same answer whether the org exists or not, so ids can't be probed.
        raise Forbidden("You are not a member of this organization")
    org = db.get(Organization, m.org_id)
    request.state.org_id = org.id
    return TenantContext(user=user, org=org, role=m.role, session_id=getattr(request.state, "session_id", None))


def require(permission: str):
    def dep(ctx: TenantContext = Depends(get_tenant)) -> TenantContext:
        if not ctx.can(permission):
            raise Forbidden(f"Your role ({ctx.role}) cannot do this ({permission})")
        return ctx
    return dep


def require_superadmin(user: User = Depends(get_current_user)) -> User:
    if not user.is_superadmin:
        raise Forbidden("Platform administrators only")
    return user
