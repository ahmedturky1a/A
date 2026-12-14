from __future__ import annotations

from fastapi import APIRouter, Request, Response

from app.core.errors import AppError, Forbidden, NotFound
from app.core.security import verify_signature
from app.modules.storage.backends import LocalStorage, get_storage

router = APIRouter(prefix="/uploads", tags=["uploads"])
MAX_PART = 128 * 1024 * 1024


@router.put("/local/{upload_id}/parts/{number}")
async def put_local_part(upload_id: str, number: int, sig: str, exp: int, request: Request):
    """Local-storage stand-in for an S3 presigned part URL. Returns the part ETag like S3 does."""
    if not verify_signature(f"put:{upload_id}:{number}", sig, exp):
        raise Forbidden("Upload link expired or invalid")
    st = get_storage()
    if not isinstance(st, LocalStorage):
        raise NotFound("Not available")
    data = await request.body()
    if len(data) > MAX_PART:
        raise AppError("Part too large", code="part_too_large")
    info = st.write_part(upload_id, number, data)
    return Response(status_code=200, headers={"ETag": f'"{info.etag}"'})
