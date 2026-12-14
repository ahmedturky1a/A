from __future__ import annotations

from sqlalchemy.orm import Session

from app.modules.organizations.models import Membership, Organization


def create_org(db: Session, *, name: str, kind: str, owner_id: str) -> Organization:
    from app.modules.billing.service import open_subscription

    org = Organization(name=name, kind=kind, settings={"default_quality": "1080p", "default_language": "ar"})
    db.add(org)
    db.flush()
    db.add(Membership(org_id=org.id, user_id=owner_id, role="owner"))
    open_subscription(db, org.id)
    return org
