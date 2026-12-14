"""Plan catalog. Prices are placeholders until the commercial model (spec section 20) is final."""
from __future__ import annotations

from pydantic import BaseModel


class Plan(BaseModel):
    id: str
    name: str
    monthly_credits: int
    storage_gb: int
    max_resolution: str
    max_video_seconds: int
    production_tiers: list[str]
    seats: int
    price_usd_month: float | None  # None = not priced yet


PLANS: dict[str, Plan] = {p.id: p for p in [
    Plan(id="free", name="Free", monthly_credits=1000, storage_gb=5, max_resolution="720p", max_video_seconds=60,
         production_tiers=["economy"], seats=1, price_usd_month=0),
    Plan(id="creator", name="Creator", monthly_credits=10000, storage_gb=100, max_resolution="1080p",
         max_video_seconds=600, production_tiers=["economy", "balanced"], seats=2, price_usd_month=None),
    Plan(id="business", name="Business", monthly_credits=50000, storage_gb=500, max_resolution="4k",
         max_video_seconds=1800, production_tiers=["economy", "balanced", "premium"], seats=10, price_usd_month=None),
    Plan(id="enterprise", name="Enterprise", monthly_credits=250000, storage_gb=5000, max_resolution="4k",
         max_video_seconds=7200, production_tiers=["economy", "balanced", "premium"], seats=100,
         price_usd_month=None),
]}
