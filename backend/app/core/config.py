"""Application settings, read from environment variables (and an optional .env file)."""
from __future__ import annotations

import secrets
from functools import lru_cache
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_ROOT = Path(__file__).resolve().parents[2]
REPO_ROOT = BACKEND_ROOT.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_prefix="CCS_", extra="ignore")

    env: str = "development"  # development | test | production
    app_name: str = "Claude Creative Studio"
    api_prefix: str = "/api/v1"
    cors_origins: list[str] = ["*"]
    auto_create_tables: bool = True  # dev/tests; production runs Alembic migrations
    public_base_url: str = "http://localhost:8000"

    # Database / queue
    database_url: str = f"sqlite:///{BACKEND_ROOT / 'data' / 'ccs.db'}"
    redis_url: str = "redis://localhost:6379/0"
    # inline: run jobs in a background thread of the API process (dev/tests)
    # celery: hand jobs to Celery workers through Redis (production)
    job_executor: str = "inline"

    # Security
    jwt_secret: str = Field(default_factory=lambda: secrets.token_urlsafe(48))
    access_token_minutes: int = 15
    refresh_token_days: int = 30
    signed_url_seconds: int = 3600
    rate_limit_auth_per_minute: int = 20
    rate_limit_api_per_minute: int = 600

    # Storage
    storage_backend: str = "local"  # local | s3
    local_storage_root: str = str(BACKEND_ROOT / "data" / "storage")
    work_dir: str = str(BACKEND_ROOT / "data" / "work")
    s3_bucket: str = "ccs-media"
    s3_endpoint_url: str | None = None
    s3_public_endpoint_url: str | None = None  # address phones use for signed links, if different
    s3_region: str = "us-east-1"
    s3_access_key_id: str | None = None
    s3_secret_access_key: str | None = None

    # Uploads
    max_upload_bytes: int = 20 * 1024**3  # 20 GB
    upload_part_bytes: int = 16 * 1024**2  # 16 MB (S3 minimum part is 5 MB)
    upload_session_hours: int = 24

    # Tools
    ffmpeg_bin: str = "ffmpeg"
    ffprobe_bin: str = "ffprobe"
    blender_bin: str = "blender"
    ffmpeg_timeout_seconds: int = 3600
    font_family: str = "DejaVu Sans"  # has Arabic glyphs; replace with a brand font

    # AI providers (keys come only from the environment, never from code)
    anthropic_api_key: str | None = Field(default=None, validation_alias="ANTHROPIC_API_KEY")
    claude_model: str = "claude-opus-5-5"
    claude_effort: str = "medium"
    elevenlabs_api_key: str | None = Field(default=None, validation_alias="ELEVENLABS_API_KEY")
    elevenlabs_default_voice_id: str | None = None
    elevenlabs_model: str = "eleven_multilingual_v2"
    provider_timeout_seconds: int = 300
    # When Claude declines a request the step stops with a clear "declined" error (default). Set
    # CCS_CLAUDE_REFUSAL_FALLBACKS=true to have Claude's server-side fallbacks answer it with another model instead.
    claude_refusal_fallbacks: bool = False

    # Free engines (no key, no per-use cost)
    piper_bin: str = "piper"
    piper_voices_dir: str = str(BACKEND_ROOT / "data" / "voices")
    ollama_url: str | None = None          # e.g. http://localhost:11434
    ollama_model: str = "qwen2.5:7b"
    ollama_timeout_seconds: int = 1200

    # Motion-graphics renderers (Node). Both need headless Chrome: set CCS_CHROME_PATH, or let each tool
    # download its own (the Docker image does this at build time).
    node_bin: str = "node"
    chrome_path: str | None = None
    hyperframes_enabled: bool = True
    # Remotion is free for individuals, non-profits and companies of up to 3 people; larger companies need a
    # Company License (remotion.dev/license). Set this to which licence applies to turn Remotion on:
    # individual | small_company | nonprofit | evaluation | company
    remotion_license: str | None = None

    # Billing defaults
    signup_credits: int = 1000

    @property
    def skills_root(self) -> Path:
        return REPO_ROOT / "creative-skills"

    @property
    def renderers_root(self) -> Path:
        return REPO_ROOT / "renderers"


@lru_cache
def get_settings() -> Settings:
    return Settings()
