from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.core.errors import Conflict, Forbidden, NotFound
from app.modules.audit_logs.service import record
from app.modules.organizations.models import Membership, Organization
from app.modules.organizations.schemas import MemberAdd, MemberOut, OrgCreate, OrgOut, OrgUpdate
from app.modules.organizations.service import create_org
from app.modules.tenants.deps import TenantContext, get_current_user, require
from app.modules.users.models import User

router = APIRouter(prefix="/organizations", tags=["organizations"])


@router.post("", response_model=OrgOut, status_code=201)
def create(body: OrgCreate, request: Request, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    org = create_org(db, name=body.name, kind=body.kind, owner_id=user.id)
    db.commit()
    return org


@router.get("/current", response_model=OrgOut)
def current(ctx: TenantContext = Depends(require("project:read"))):
    return ctx.org


@router.patch("/current", response_model=OrgOut)
def update(body: OrgUpdate, request: Request, ctx: TenantContext = Depends(require("org:write")),
           db: Session = Depends(get_db)):
    org = db.get(Organization, ctx.org.id)
    if body.name is not None:
        org.name = body.name
    if body.settings is not None:
        org.settings = {**(org.settings or {}), **body.settings}
    record(db, ctx, "org.update", "organization", org.id, body.model_dump(exclude_none=True), request)
    db.commit()
    return org


@router.get("/current/members", response_model=list[MemberOut])
def members(ctx: TenantContext = Depends(require("project:read")), db: Session = Depends(get_db)):
    rows = db.execute(select(Membership, User).join(User, User.id == Membership.user_id)
                      .where(Membership.org_id == ctx.org.id)).all()
    return [MemberOut(user_id=u.id, email=u.email, full_name=u.full_name, role=m.role) for m, u in rows]


@router.post("/current/members", response_model=MemberOut, status_code=201)
def add_member(body: MemberAdd, request: Request, ctx: TenantContext = Depends(require("member:manage")),
               db: Session = Depends(get_db)):
    if body.role == "owner" and ctx.role != "owner":
        raise Forbidden("Only an owner can add another owner")
    user = db.scalar(select(User).where(User.email == body.email.lower()))
    if not user:
        raise NotFound("No account with that email. Ask them to register first.")
    if db.scalar(select(Membership).where(Membership.org_id == ctx.org.id, Membership.user_id == user.id)):
        raise Conflict("Already a member")
    db.add(Membership(org_id=ctx.org.id, user_id=user.id, role=body.role))
    record(db, ctx, "member.add", "user", user.id, {"role": body.role}, request)
    db.commit()
    return MemberOut(user_id=user.id, email=user.email, full_name=user.full_name, role=body.role)
