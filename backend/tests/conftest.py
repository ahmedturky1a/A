"""Each test gets a fresh SQLite database, local storage and synchronous job execution."""
from __future__ import annotations

import subprocess
import uuid
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

MEDIA = Path(__file__).parent / "_media"


def _make_media() -> None:
    MEDIA.mkdir(exist_ok=True)
    ff = ["ffmpeg", "-y", "-loglevel", "error"]
    if not (MEDIA / "clip.mp4").exists():
        subprocess.run(ff + ["-f", "lavfi", "-i", "testsrc2=s=640x360:r=30:d=6", "-f", "lavfi", "-i",
                             "sine=frequency=330:sample_rate=48000:d=6", "-shortest", "-c:v", "libx264", "-pix_fmt",
                             "yuv420p", "-c:a", "aac", str(MEDIA / "clip.mp4")], check=True)
    if not (MEDIA / "photo.jpg").exists():
        subprocess.run(ff + ["-f", "lavfi", "-i", "mandelbrot=s=800x600", "-frames:v", "1", str(MEDIA / "photo.jpg")],
                       check=True)
    if not (MEDIA / "logo.png").exists():
        subprocess.run(ff + ["-f", "lavfi", "-i", "color=c=0xF59E0B:s=200x200", "-vf",
                             "drawbox=x=40:y=40:w=120:h=120:color=white:t=fill", "-frames:v", "1",
                             str(MEDIA / "logo.png")], check=True)


@pytest.fixture(scope="session", autouse=True)
def media_files():
    _make_media()
    return MEDIA


@pytest.fixture()
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("CCS_DATABASE_URL", f"sqlite:///{tmp_path}/db.sqlite")
    monkeypatch.setenv("CCS_LOCAL_STORAGE_ROOT", str(tmp_path / "store"))
    monkeypatch.setenv("CCS_WORK_DIR", str(tmp_path / "work"))
    monkeypatch.setenv("CCS_JOB_EXECUTOR", "sync")
    monkeypatch.setenv("CCS_RATE_LIMIT_AUTH", "1000/minute")
    for k in ("ANTHROPIC_API_KEY", "ELEVENLABS_API_KEY", "CCS_CHROME_PATH", "CCS_REMOTION_LICENSE"):
        monkeypatch.delenv(k, raising=False)
    from app.core import config, db
    config.get_settings.cache_clear()
    db.reset_engine()
    from app.modules.providers import registry
    from app.modules.storage.backends import reset_storage
    registry.providers.cache_clear()
    reset_storage()
    yield tmp_path
    reset_storage()
    config.get_settings.cache_clear()
    db.reset_engine()


@pytest.fixture()
def client(env):
    from app.main import create_app
    with TestClient(create_app()) as c:
        yield c


class User:
    def __init__(self, client: TestClient, email: str):
        self.client = client
        r = client.post("/api/v1/auth/register", json={"email": email, "password": "Str0ng-pass!", "full_name": "T"})
        assert r.status_code == 201, r.text
        self.tokens = r.json()
        self.org_id = client.get("/api/v1/organizations/current", headers=self.h).json()["id"]

    @property
    def h(self) -> dict:
        return {"Authorization": f"Bearer {self.tokens['access_token']}"}

    def get(self, path, **kw):
        return self.client.get(f"/api/v1{path}", headers=self.h, **kw)

    def post(self, path, **kw):
        headers = {**self.h, **kw.pop("headers", {})}
        return self.client.post(f"/api/v1{path}", headers=headers, **kw)

    def put(self, path, **kw):
        return self.client.put(f"/api/v1{path}", headers=self.h, **kw)

    def patch(self, path, **kw):
        return self.client.patch(f"/api/v1{path}", headers=self.h, **kw)

    def delete(self, path, **kw):
        return self.client.delete(f"/api/v1{path}", headers=self.h, **kw)

    def upload(self, path: Path, kind: str, project_id: str | None = None) -> dict:
        mime = {"mp4": "video/mp4", "jpg": "image/jpeg", "png": "image/png", "wav": "audio/wav"}[path.suffix[1:]]
        data = {"kind": kind}
        if project_id:
            data["project_id"] = project_id
        r = self.post("/media/upload/direct", files={"file": (path.name, path.read_bytes(), mime)}, data=data)
        assert r.status_code == 201, r.text
        return r.json()


@pytest.fixture()
def user(client):
    return User(client, f"u{uuid.uuid4().hex[:8]}@example.com")


@pytest.fixture()
def make_user(client):
    return lambda: User(client, f"u{uuid.uuid4().hex[:8]}@example.com")
