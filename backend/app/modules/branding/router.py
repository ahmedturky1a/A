"""Brand Identity Engine API. Unlocked fields change directly; locked ones (logo, colours, fonts, fixed texts by
default) only through a change request that an admin or owner approves."""
from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.core.errors import Forbidden, NotFound
from app.modules.audit_logs.service import record
from app.modules.branding.models import BrandChangeRequest, BrandKit
from app.modules.branding.schemas import (BrandKitIn, BrandKitOut, BrandKitPatch, ChangeRequestOut, DecisionIn)
from app.modules.media.service import get_asset
from app.modules.tenants.deps import TenantContext, require

router = APIRouter(prefix="/brand-kits", tags=["brand"])


def _get(db: Session, org_id: str, kit_id: str) -> BrandKit:
    k = db.scalar(select(BrandKit).where(BrandKit.id == kit_id, BrandKit.org_id == org_id))
    if not k:
        raise NotFound("Brand kit not found")
    return k


def _check_assets(db: Session, org_id: str, data: dict) -> None:
    for f in ("logo_asset_id", "intro_asset_id", "outro_asset_id"):
        if data.get(f):
            get_asset(db, org_id, data[f])  # 404 if the asset is not this tenant's


@router.post("", response_model=BrandKitOut, status_code=201)
def create_kit(body: BrandKitIn, request: Request, ctx: TenantContext = Depends(require("brand:write")),
               db: Session = Depends(get_db)):
    data = body.model_dump(exclude_none=True)
    _check_assets(db, ctx.org.id, data)
    k = BrandKit(org_id=ctx.org.id, **data)
    db.add(k)
    db.flush()
    record(db, ctx, "brand.create", "brand_kit", k.id, None, request)
    db.commit()
    return k


@router.get("", response_model=list[BrandKitOut])
def list_kits(ctx: TenantContext = Depends(require("brand:read")), db: Session = Depends(get_db)):
    return db.scalars(select(BrandKit).where(BrandKit.org_id == ctx.org.id).order_by(BrandKit.created_at)).all()


@router.get("/{kit_id}", response_model=BrandKitOut)
def get_kit(kit_id: str, ctx: TenantContext = Depends(require("brand:read")), db: Session = Depends(get_db)):
    return _get(db, ctx.org.id, kit_id)


@router.patch("/{kit_id}")
def update_kit(kit_id: str, body: BrandKitPatch, request: Request, ctx: TenantContext = Depends(require("brand:write")),
               db: Session = Depends(get_db)):
    k = _get(db, ctx.org.id, kit_id)
    data = body.model_dump(exclude_unset=True)
    _check_assets(db, ctx.org.id, data)
    locked = {f: data.pop(f) for f in list(data) if f in (k.locked or [])}
    for f, v in data.items():
        setattr(k, f, v)
    if data:
        k.version += 1
    cr = None
    if locked:
        cr = BrandChangeRequest(org_id=ctx.org.id, brand_kit_id=k.id, changes=locked, requested_by=ctx.user.id)
        db.add(cr)
        db.flush()
    record(db, ctx, "brand.update", "brand_kit", k.id, {"applied": list(data), "pending_approval": list(locked)}, request)
    db.commit()
    return {"brand_kit": BrandKitOut.model_validate(k).model_dump(mode="json"), "applied": list(data),
            "pending_approval": ChangeRequestOut.model_validate(cr).model_dump(mode="json") if cr else None}


@router.get("/{kit_id}/changes", response_model=list[ChangeRequestOut])
def list_changes(kit_id: str, ctx: TenantContext = Depends(require("brand:read")), db: Session = Depends(get_db)):
    _get(db, ctx.org.id, kit_id)
    return db.scalars(select(BrandChangeRequest).where(BrandChangeRequest.brand_kit_id == kit_id)
                      .order_by(BrandChangeRequest.created_at.desc())).all()


@router.post("/{kit_id}/changes/{change_id}/decide", response_model=BrandKitOut)
def decide_change(kit_id: str, change_id: str, body: DecisionIn, request: Request,
                  ctx: TenantContext = Depends(require("brand:write")), db: Session = Depends(get_db)):
    if ctx.role not in ("admin", "owner"):
        raise Forbidden("Only an admin or owner can approve changes to locked brand fields")
    k = _get(db, ctx.org.id, kit_id)
    cr = db.scalar(select(BrandChangeRequest).where(BrandChangeRequest.id == change_id,
                                                    BrandChangeRequest.brand_kit_id == k.id))
    if not cr or cr.status != "pending":
        raise NotFound("Pending change request not found")
    cr.status, cr.decided_by, cr.reason = ("approved" if body.approve else "rejected"), ctx.user.id, body.reason
    if body.approve:
        for f, v in cr.changes.items():
            setattr(k, f, v)
        k.version += 1
    record(db, ctx, "brand.change_" + cr.status, "brand_kit", k.id, {"fields": list(cr.changes)}, request)
    db.commit()
    return k
