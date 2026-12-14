from __future__ import annotations

import math
import shutil
import tempfile
from datetime import timedelta
from pathlib import Path

from fastapi import APIRouter, Depends, File, Form, Header, Query, Request, UploadFile
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.db import get_db, utcnow
from app.core.errors import AppError, Conflict, NotFound
from app.core.pagination import Page, PageParams, page_params, paginate
from app.modules.audit_logs.service import record
from app.modules.media.models import MediaAsset, UploadSession
from app.modules.media.schemas import (DownloadUrlOut, MediaOut, PartUrl, PartUrlsIn, UploadCompleteIn, UploadInitIn,
                                       UploadInitOut, UploadStatusOut)
from app.modules.media.service import (check_type, find_duplicate, get_asset, sha256_file, store_local_file,
                                       validate_and_describe, materialize)
from app.modules.storage.backends import PartInfo, get_storage, tenant_key
from app.modules.tenants.deps import TenantContext, require
from app.modules.uploads.idempotency import idempotent

router = APIRouter(prefix="/media", tags=["media"])
DIRECT_UPLOAD_LIMIT = 50 * 1024 * 1024
URLS_PER_BATCH = 100


def _session(db: Session, org_id: str, sid: str) -> UploadSession:
    s = db.scalar(select(UploadSession).where(UploadSession.id == sid, UploadSession.org_id == org_id))
    if not s:
        raise NotFound("Upload not found")
    return s


@router.post("/upload/init", response_model=UploadInitOut, status_code=201)
def upload_init(body: UploadInitIn, request: Request, ctx: TenantContext = Depends(require("media:write")),
                db: Session = Depends(get_db), idempotency_key: str | None = Header(default=None)):
    """Starts a resumable multipart upload. The app PUTs each part straight to the returned URLs
    (S3 presigned or signed local URLs), then calls /upload/complete."""
    def run():
        s = get_settings()
        if body.size_bytes > s.max_upload_bytes:
            raise AppError("File is larger than the upload limit", code="file_too_large",
                           details={"limit_bytes": s.max_upload_bytes})
        check_type(body.kind, body.filename, body.mime)
        if body.project_id:
            from app.modules.projects.service import get_project
            get_project(db, ctx.org.id, body.project_id)
        dup = None if body.allow_duplicate else find_duplicate(db, ctx.org.id, body.sha256)
        if dup:
            return UploadInitOut(upload_session_id=None, asset_id=dup.id, part_size=0, total_parts=0, parts=[],
                                 duplicate_of=dup.id).model_dump()
        asset = MediaAsset(org_id=ctx.org.id, project_id=body.project_id, kind=body.kind, filename=body.filename,
                           mime=body.mime, size_bytes=body.size_bytes, sha256=body.sha256, storage_key="",
                           status="uploading", created_by=ctx.user.id)
        db.add(asset)
        db.flush()
        asset.storage_key = tenant_key(ctx.org.id, "media", asset.id, Path(body.filename).name)
        st = get_storage()
        part_size = max(s.upload_part_bytes, math.ceil(body.size_bytes / 10000))  # S3 allows 10,000 parts
        total = max(1, math.ceil(body.size_bytes / part_size))
        up = UploadSession(org_id=ctx.org.id, asset_id=asset.id, upload_id=st.create_multipart(asset.storage_key),
                           total_size=body.size_bytes, part_size=part_size, total_parts=total,
                           expires_at=utcnow() + timedelta(hours=s.upload_session_hours))
        db.add(up)
        db.flush()
        urls = [PartUrl(number=n, url=st.part_url(asset.storage_key, up.upload_id, n))
                for n in range(1, min(total, URLS_PER_BATCH) + 1)]
        record(db, ctx, "media.upload_init", "media", asset.id, {"size": body.size_bytes}, request)
        return UploadInitOut(upload_session_id=up.id, asset_id=asset.id, part_size=part_size, total_parts=total,
                             parts=urls).model_dump()
    return idempotent(db, ctx.org.id, idempotency_key, "media.upload_init", body.model_dump(), run)


@router.post("/upload/{session_id}/part-urls", response_model=list[PartUrl])
def part_urls(session_id: str, body: PartUrlsIn, ctx: TenantContext = Depends(require("media:write")),
              db: Session = Depends(get_db)):
    up = _session(db, ctx.org.id, session_id)
    if up.status != "open":
        raise Conflict(f"Upload is {up.status}")
    asset = db.get(MediaAsset, up.asset_id)
    st = get_storage()
    return [PartUrl(number=n, url=st.part_url(asset.storage_key, up.upload_id, n))
            for n in body.parts if 1 <= n <= up.total_parts]


@router.get("/upload/{session_id}", response_model=UploadStatusOut)
def upload_status(session_id: str, ctx: TenantContext = Depends(require("media:write")),
                  db: Session = Depends(get_db)):
    """Used to resume: lists which parts already arrived so the app sends only the missing ones."""
    up = _session(db, ctx.org.id, session_id)
    asset = db.get(MediaAsset, up.asset_id)
    parts = get_storage().list_parts(asset.storage_key, up.upload_id) if up.status == "open" else []
    got = sorted(p.number for p in parts)
    return UploadStatusOut(upload_session_id=up.id, status=up.status, part_size=up.part_size,
                           total_parts=up.total_parts, received_parts=got,
                           missing_parts=[n for n in range(1, up.total_parts + 1) if n not in set(got)],
                           bytes_received=sum(p.size for p in parts), total_size=up.total_size)


@router.post("/upload/complete", response_model=MediaOut)
def upload_complete(body: UploadCompleteIn, request: Request, ctx: TenantContext = Depends(require("media:write")),
                    db: Session = Depends(get_db)):
    up = _session(db, ctx.org.id, body.upload_session_id)
    asset = db.get(MediaAsset, up.asset_id)
    if up.status == "completed":
        return asset
    if up.status != "open":
        raise Conflict(f"Upload is {up.status}")
    st = get_storage()
    parts = st.list_parts(asset.storage_key, up.upload_id)
    numbers = {p.number for p in parts}
    missing = [n for n in range(1, up.total_parts + 1) if n not in numbers]
    if missing:
        raise AppError("Some parts have not arrived yet", code="upload_incomplete", details={"missing": missing[:50]})
    if sum(p.size for p in parts) != up.total_size:
        raise AppError("Received size does not match the declared size", code="size_mismatch")
    st.complete_multipart(asset.storage_key, up.upload_id, [PartInfo(p.number, p.size, p.etag) for p in parts])
    up.status = "completed"
    try:
        path = materialize(asset)
        digest = sha256_file(path)
        if asset.sha256 and asset.sha256 != digest:
            raise AppError("Checksum does not match; the file was corrupted in transit", code="checksum_mismatch")
        asset.sha256 = digest
        validate_and_describe(asset, path)
        asset.status = "ready"
    except AppError:
        asset.status = "failed"
        st.delete(asset.storage_key)
        db.commit()
        raise
    record(db, ctx, "media.upload_complete", "media", asset.id, {}, request)
    db.commit()
    return asset


@router.post("/upload/{session_id}/cancel", status_code=204)
def upload_cancel(session_id: str, ctx: TenantContext = Depends(require("media:write")),
                  db: Session = Depends(get_db)):
    up = _session(db, ctx.org.id, session_id)
    if up.status == "open":
        asset = db.get(MediaAsset, up.asset_id)
        get_storage().abort_multipart(asset.storage_key, up.upload_id)
        up.status = "aborted"
        asset.status = "failed"
        db.commit()


@router.post("/upload/direct", response_model=MediaOut, status_code=201)
def upload_direct(file: UploadFile = File(...), kind: str = Form("image"), project_id: str | None = Form(None),
                  ctx: TenantContext = Depends(require("media:write")), db: Session = Depends(get_db)):
    """Small files only (logos, fonts, LUTs, images up to 50 MB). Videos use the multipart flow."""
    check_type(kind, file.filename or "file", file.content_type or "application/octet-stream")
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / Path(file.filename or "file").name
        with open(p, "wb") as out:
            shutil.copyfileobj(file.file, out)
        if p.stat().st_size > DIRECT_UPLOAD_LIMIT:
            raise AppError("Use the multipart upload for files over 50 MB", code="file_too_large")
        if project_id:
            from app.modules.projects.service import get_project
            get_project(db, ctx.org.id, project_id)
        try:
            asset = store_local_file(db, org_id=ctx.org.id, path=p, kind=kind, filename=p.name,
                                     project_id=project_id, source="upload", user_id=ctx.user.id)
        except AppError:
            db.rollback()
            raise
    db.commit()
    return asset


@router.get("", response_model=Page[MediaOut])
def list_media(ctx: TenantContext = Depends(require("media:read")), db: Session = Depends(get_db),
               p: PageParams = Depends(page_params), kind: str | None = Query(None),
               project_id: str | None = Query(None)):
    stmt = select(MediaAsset).where(MediaAsset.org_id == ctx.org.id, MediaAsset.status == "ready")
    if kind:
        stmt = stmt.where(MediaAsset.kind == kind)
    if project_id:
        stmt = stmt.where(MediaAsset.project_id == project_id)
    items, total = paginate(db, stmt.order_by(MediaAsset.created_at.desc()), p)
    return Page(items=[MediaOut.model_validate(i) for i in items], total=total, limit=p.limit, offset=p.offset)


@router.get("/{asset_id}", response_model=MediaOut)
def get_media(asset_id: str, ctx: TenantContext = Depends(require("media:read")), db: Session = Depends(get_db)):
    return get_asset(db, ctx.org.id, asset_id)


@router.get("/{asset_id}/download-url", response_model=DownloadUrlOut)
def download_url(asset_id: str, ctx: TenantContext = Depends(require("media:read")), db: Session = Depends(get_db)):
    a = get_asset(db, ctx.org.id, asset_id)
    if a.status != "ready":
        raise Conflict("Media is not ready")
    return DownloadUrlOut(url=get_storage().download_url(a.storage_key, a.filename),
                          expires_in=get_settings().signed_url_seconds)


@router.delete("/{asset_id}", status_code=204)
def delete_media(asset_id: str, request: Request, ctx: TenantContext = Depends(require("media:write")),
                 db: Session = Depends(get_db)):
    a = get_asset(db, ctx.org.id, asset_id)
    get_storage().delete(a.storage_key)
    a.status = "deleted"
    record(db, ctx, "media.delete", "media", a.id, {}, request)
    db.commit()
