from __future__ import annotations

import hashlib
import mimetypes
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.errors import AppError, NotFound
from app.modules.media.models import MediaAsset
from app.modules.storage.backends import get_storage, tenant_key

ALLOWED_MIME_PREFIX = {
    "video": ("video/",), "image": ("image/",), "logo": ("image/",), "audio": ("audio/", "video/"),
    "music": ("audio/",), "font": ("font/", "application/font", "application/x-font", "application/octet-stream"),
    "effect": ("video/", "image/"), "lut": ("text/", "application/octet-stream"),
    "deliverable": ("video/",), "intermediate": ("video/", "audio/", "image/", "text/", "application/"),
}
EXTENSIONS = {
    "video": {".mp4", ".mov", ".m4v", ".webm", ".mkv", ".avi"},
    "image": {".png", ".jpg", ".jpeg", ".webp"}, "logo": {".png", ".jpg", ".jpeg", ".webp", ".svg"},
    "audio": {".mp3", ".wav", ".m4a", ".aac", ".ogg", ".flac", ".mp4"}, "music": {".mp3", ".wav", ".m4a", ".aac", ".ogg", ".flac"},
    "font": {".ttf", ".otf"}, "effect": {".mp4", ".mov", ".webm", ".png"}, "lut": {".cube"},
}


def check_type(kind: str, filename: str, mime: str) -> None:
    ext = Path(filename).suffix.lower()
    allowed_ext = EXTENSIONS.get(kind)
    if allowed_ext is not None and ext not in allowed_ext:
        raise AppError(f"{ext or 'no extension'} is not accepted for {kind}", code="unsupported_file_type",
                       details={"allowed": sorted(allowed_ext)})
    if not mime.startswith(ALLOWED_MIME_PREFIX.get(kind, ("",))):
        raise AppError(f"{mime} is not accepted for {kind}", code="unsupported_file_type")


def find_duplicate(db: Session, org_id: str, sha256: str | None) -> MediaAsset | None:
    if not sha256:
        return None
    return db.scalar(select(MediaAsset).where(MediaAsset.org_id == org_id, MediaAsset.sha256 == sha256,
                                              MediaAsset.status == "ready"))


def get_asset(db: Session, org_id: str, asset_id: str) -> MediaAsset:
    a = db.scalar(select(MediaAsset).where(MediaAsset.id == asset_id, MediaAsset.org_id == org_id))
    if not a or a.status == "deleted":
        raise NotFound("Media not found")
    return a


def sha256_file(path: str | Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(8 * 1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def materialize(asset: MediaAsset) -> Path:
    """Return a local path for an asset (the object itself for local storage, a cached copy for S3)."""
    st = get_storage()
    p = st.local_path(asset.storage_key)
    if p:
        return p
    cache = Path(get_settings().work_dir) / "cache" / asset.org_id / f"{asset.id}{Path(asset.filename).suffix}"
    if not cache.exists():
        st.get_to_path(asset.storage_key, cache)
    return cache


def validate_and_describe(asset: MediaAsset, path: Path) -> None:
    """Reads the real file (not the client's claim) and fills metadata; raises if it isn't what it says."""
    from app.modules.video_processing import engine

    if asset.kind in ("video", "audio", "music", "image", "logo", "effect", "deliverable"):
        try:
            info = engine.probe(path)
        except Exception as e:  # noqa: BLE001
            raise AppError("The file could not be read as media", code="invalid_media", details=str(e)) from e
        if asset.kind in ("video", "deliverable") and not info.get("video"):
            raise AppError("No video stream found", code="invalid_media")
        if asset.kind in ("audio", "music") and not info.get("audio"):
            raise AppError("No audio stream found", code="invalid_media")
        v = info.get("video") or {}
        asset.width, asset.height = v.get("width"), v.get("height")
        asset.duration_seconds = info.get("duration")
        asset.meta = {**(asset.meta or {}), "probe": info}
    elif asset.kind == "font":
        head = path.open("rb").read(4)
        if head not in (b"\x00\x01\x00\x00", b"OTTO", b"true"):
            raise AppError("Not a TrueType/OpenType font", code="invalid_media")
    elif asset.kind == "lut":
        text = path.read_text(errors="ignore")[:4000]
        if "LUT_3D_SIZE" not in text:
            raise AppError("Not a .cube 3D LUT", code="invalid_media")


def store_local_file(db: Session, *, org_id: str, path: Path, kind: str, filename: str,
                     project_id: str | None = None, source: str = "generated", user_id: str | None = None,
                     meta: dict | None = None) -> MediaAsset:
    """Registers a file the platform produced (render, generated clip, voiceover) as a tenant asset."""
    mime = mimetypes.guess_type(filename)[0] or "application/octet-stream"
    asset = MediaAsset(org_id=org_id, project_id=project_id, kind=kind, filename=filename, mime=mime,
                       size_bytes=path.stat().st_size, sha256=sha256_file(path), storage_key="", source=source,
                       created_by=user_id, meta=meta or {})
    db.add(asset)
    db.flush()
    asset.storage_key = tenant_key(org_id, "media", asset.id, filename)
    get_storage().put_file(asset.storage_key, path)
    validate_and_describe(asset, path)
    asset.status = "ready"
    return asset
