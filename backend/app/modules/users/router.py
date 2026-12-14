from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.modules.organizations.models import Membership, Organization
from app.modules.tenants.deps import get_current_user
from app.modules.users.models import User
from app.modules.users.schemas import MembershipOut, MeOut, UserUpdate

router = APIRouter(prefix="/users", tags=["users"])


def _me(db: Session, user: User) -> MeOut:
    rows = db.execute(
        select(Membership, Organization).join(Organization, Organization.id == Membership.org_id)
        .where(Membership.user_id == user.id).order_by(Membership.created_at)
    ).all()
    out = MeOut.model_validate(user)
    out.memberships = [MembershipOut(org_id=o.id, org_name=o.name, role=m.role) for m, o in rows]
    return out


@router.get("/me", response_model=MeOut)
def get_me(user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> MeOut:
    return _me(db, user)


@router.patch("/me", response_model=MeOut)
def update_me(body: UserUpdate, user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> MeOut:
    user = db.merge(user)
    for k, v in body.model_dump(exclude_none=True).items():
        setattr(user, k, v)
    db.commit()
    return _me(db, user)
