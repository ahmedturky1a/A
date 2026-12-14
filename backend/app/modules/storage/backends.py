"""Object storage. Two interchangeable backends:

* LocalStorage - files under CCS_LOCAL_STORAGE_ROOT; uploads and downloads go through HMAC-signed
  API URLs that expire. Good for development and single-host installs.
* S3Storage - any S3-compatible store (AWS S3, MinIO, Cloudflare R2, Wasabi...). The app gets
  presigned URLs and sends bytes straight to the bucket; the API never relays large files.

All keys are built server-side as tenants/<org_id>/..., so one tenant can never address another's objects.
"""
from __future__ import annotations

import shutil
import uuid
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import quote, urlencode

from app.core.config import get_settings
from app.core.errors import AppError, NotFound
from app.core.security import sign


def tenant_key(org_id: str, *parts: str) -> str:
    safe = [p.replace("..", "_").strip("/") for p in parts]
    return "/".join(["tenants", org_id, *safe])


@dataclass
class PartInfo:
    number: int
    size: int
    etag: str


class LocalStorage:
    name = "local"

    def __init__(self, root: str) -> None:
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        (self.root / ".multipart").mkdir(exist_ok=True)

    def _path(self, key: str) -> Path:
        p = (self.root / key).resolve()
        if self.root.resolve() not in p.parents:
            raise AppError("Invalid storage key")
        return p

    # -- objects
    def put_file(self, key: str, src: str | Path) -> None:
        dst = self._path(key)
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, dst)

    def get_to_path(self, key: str, dst: str | Path) -> Path:
        src = self._path(key)
        if not src.exists():
            raise NotFound("Stored object missing")
        Path(dst).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, dst)
        return Path(dst)

    def local_path(self, key: str) -> Path | None:
        p = self._path(key)
        return p if p.exists() else None

    def size(self, key: str) -> int:
        return self._path(key).stat().st_size

    def delete(self, key: str) -> None:
        p = self._path(key)
        if p.exists():
            p.unlink()

    def download_url(self, key: str, filename: str | None = None) -> str:
        sig, exp = sign(f"get:{key}")
        q = {"sig": sig, "exp": exp}
        if filename:
            q["filename"] = filename
        s = get_settings()
        return f"{s.public_base_url}{s.api_prefix}/storage/local/{quote(key)}?{urlencode(q)}"

    # -- multipart
    def create_multipart(self, key: str) -> str:
        upload_id = uuid.uuid4().hex
        d = self.root / ".multipart" / upload_id
        d.mkdir(parents=True)
        (d / "_key").write_text(key)
        return upload_id

    def part_url(self, key: str, upload_id: str, number: int) -> str:
        sig, exp = sign(f"put:{upload_id}:{number}")
        s = get_settings()
        return (f"{s.public_base_url}{s.api_prefix}/uploads/local/{upload_id}/parts/{number}"
                f"?{urlencode({'sig': sig, 'exp': exp})}")

    def write_part(self, upload_id: str, number: int, data: bytes) -> PartInfo:
        import hashlib

        d = self.root / ".multipart" / upload_id
        if not d.exists():
            raise NotFound("Upload not found or already finished")
        (d / f"{number:06d}").write_bytes(data)
        return PartInfo(number, len(data), hashlib.md5(data).hexdigest())  # noqa: S324 - etag, not security

    def list_parts(self, key: str, upload_id: str) -> list[PartInfo]:
        import hashlib

        d = self.root / ".multipart" / upload_id
        if not d.exists():
            return []
        out = []
        for f in sorted(d.glob("[0-9]*")):
            data = f.read_bytes()
            out.append(PartInfo(int(f.name), len(data), hashlib.md5(data).hexdigest()))  # noqa: S324
        return out

    def complete_multipart(self, key: str, upload_id: str, parts: list[PartInfo]) -> None:
        d = self.root / ".multipart" / upload_id
        dst = self._path(key)
        dst.parent.mkdir(parents=True, exist_ok=True)
        with open(dst, "wb") as out:
            for p in sorted(parts, key=lambda x: x.number):
                with open(d / f"{p.number:06d}", "rb") as f:
                    shutil.copyfileobj(f, out, 8 * 1024 * 1024)
        shutil.rmtree(d, ignore_errors=True)

    def abort_multipart(self, key: str, upload_id: str) -> None:
        shutil.rmtree(self.root / ".multipart" / upload_id, ignore_errors=True)


class S3Storage:
    name = "s3"

    def __init__(self) -> None:
        import boto3

        s = get_settings()
        self.bucket = s.s3_bucket
        self.client = boto3.client("s3", endpoint_url=s.s3_endpoint_url, region_name=s.s3_region,
                                   aws_access_key_id=s.s3_access_key_id, aws_secret_access_key=s.s3_secret_access_key)
        # Signed links are handed to phones, which may reach the bucket at another address than the API does.
        # The host is part of the signature, so those links are signed by a client that uses the public address.
        self.signer = self.client
        if s.s3_public_endpoint_url:
            from botocore.config import Config
            self.signer = boto3.client("s3", endpoint_url=s.s3_public_endpoint_url, region_name=s.s3_region,
                                       aws_access_key_id=s.s3_access_key_id,
                                       aws_secret_access_key=s.s3_secret_access_key,
                                       config=Config(signature_version="s3v4", s3={"addressing_style": "path"}))

    def put_file(self, key: str, src: str | Path) -> None:
        self.client.upload_file(str(src), self.bucket, key)

    def get_to_path(self, key: str, dst: str | Path) -> Path:
        Path(dst).parent.mkdir(parents=True, exist_ok=True)
        self.client.download_file(self.bucket, key, str(dst))
        return Path(dst)

    def local_path(self, key: str) -> Path | None:
        return None

    def size(self, key: str) -> int:
        return int(self.client.head_object(Bucket=self.bucket, Key=key)["ContentLength"])

    def delete(self, key: str) -> None:
        self.client.delete_object(Bucket=self.bucket, Key=key)

    def download_url(self, key: str, filename: str | None = None) -> str:
        params = {"Bucket": self.bucket, "Key": key}
        if filename:
            params["ResponseContentDisposition"] = f'attachment; filename="{filename}"'
        return self.signer.generate_presigned_url("get_object", Params=params,
                                                  ExpiresIn=get_settings().signed_url_seconds)

    def create_multipart(self, key: str) -> str:
        return self.client.create_multipart_upload(Bucket=self.bucket, Key=key)["UploadId"]

    def part_url(self, key: str, upload_id: str, number: int) -> str:
        return self.signer.generate_presigned_url(
            "upload_part", Params={"Bucket": self.bucket, "Key": key, "UploadId": upload_id, "PartNumber": number},
            ExpiresIn=get_settings().signed_url_seconds)

    def list_parts(self, key: str, upload_id: str) -> list[PartInfo]:
        out, marker = [], 0
        while True:
            r = self.client.list_parts(Bucket=self.bucket, Key=key, UploadId=upload_id, PartNumberMarker=marker)
            out += [PartInfo(p["PartNumber"], p["Size"], p["ETag"].strip('"')) for p in r.get("Parts", [])]
            if not r.get("IsTruncated"):
                return out
            marker = r["NextPartNumberMarker"]

    def complete_multipart(self, key: str, upload_id: str, parts: list[PartInfo]) -> None:
        self.client.complete_multipart_upload(
            Bucket=self.bucket, Key=key, UploadId=upload_id,
            MultipartUpload={"Parts": [{"PartNumber": p.number, "ETag": p.etag}
                                       for p in sorted(parts, key=lambda x: x.number)]})

    def abort_multipart(self, key: str, upload_id: str) -> None:
        self.client.abort_multipart_upload(Bucket=self.bucket, Key=key, UploadId=upload_id)


_storage = None


def get_storage():
    global _storage
    if _storage is None:
        s = get_settings()
        _storage = S3Storage() if s.storage_backend == "s3" else LocalStorage(s.local_storage_root)
    return _storage


def reset_storage() -> None:
    global _storage
    _storage = None
