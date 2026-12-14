from __future__ import annotations

from urllib.parse import unquote

from fastapi import APIRouter
from fastapi.responses import FileResponse

from app.core.errors import Forbidden, NotFound
from app.core.security import verify_signature
from app.modules.storage.backends import LocalStorage, get_storage

router = APIRouter(prefix="/storage", tags=["storage"])


@router.get("/local/{key:path}")
def local_download(key: str, sig: str, exp: int, filename: str | None = None):
    """Serves local-backend objects behind a signed, expiring URL (supports HTTP Range for video seeking)."""
    key = unquote(key)
    if not verify_signature(f"get:{key}", sig, exp):
        raise Forbidden("Link expired or invalid")
    st = get_storage()
    if not isinstance(st, LocalStorage):
        raise NotFound("Not available")
    path = st.local_path(key)
    if not path:
        raise NotFound("File not found")
    return FileResponse(path, filename=filename)
