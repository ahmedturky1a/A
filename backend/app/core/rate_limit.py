"""Sliding-window rate limiting. In-memory by default; Redis when CCS_REDIS_URL is reachable and
CCS_JOB_EXECUTOR=celery (i.e. multi-process production), so limits hold across workers."""
from __future__ import annotations

import threading
import time
from collections import defaultdict, deque

from fastapi import Request

from app.core.config import get_settings
from app.core.errors import RateLimited


class MemoryLimiter:
    def __init__(self) -> None:
        self._hits: dict[str, deque] = defaultdict(deque)
        self._lock = threading.Lock()

    def hit(self, key: str, limit: int, window: float = 60.0) -> bool:
        now = time.monotonic()
        with self._lock:
            q = self._hits[key]
            while q and now - q[0] > window:
                q.popleft()
            if len(q) >= limit:
                return False
            q.append(now)
            return True

    def reset(self) -> None:
        with self._lock:
            self._hits.clear()


class RedisLimiter:
    def __init__(self, url: str) -> None:
        import redis

        self._r = redis.Redis.from_url(url)

    def hit(self, key: str, limit: int, window: float = 60.0) -> bool:
        bucket = f"rl:{key}:{int(time.time() // window)}"
        n = self._r.incr(bucket)
        if n == 1:
            self._r.expire(bucket, int(window) + 1)
        return n <= limit

    def reset(self) -> None:  # pragma: no cover
        pass


_limiter = None


def get_limiter():
    global _limiter
    if _limiter is None:
        s = get_settings()
        _limiter = RedisLimiter(s.redis_url) if s.job_executor == "celery" else MemoryLimiter()
    return _limiter


def client_ip(request: Request) -> str:
    fwd = request.headers.get("x-forwarded-for")
    if fwd:
        return fwd.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


def auth_rate_limit(request: Request) -> None:
    s = get_settings()
    key = f"auth:{client_ip(request)}:{request.url.path}"
    if not get_limiter().hit(key, s.rate_limit_auth_per_minute):
        raise RateLimited("Too many attempts. Try again in a minute.")
