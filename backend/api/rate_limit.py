"""
============================================================
Rate Limiter — sliding-window limits per client
============================================================
Protects the free-tier LLM quota and the auth endpoints from
abuse when the app is public. In-memory (single instance);
swap for Redis if the backend is ever scaled horizontally.

Usage (FastAPI dependency):
    @router.post("/ask", dependencies=[Depends(query_limiter)])
============================================================
"""

import time
import threading
from collections import deque
from typing import Deque, Dict

from fastapi import HTTPException, Request

from core.config import settings

_MAX_TRACKED_KEYS = 10_000


class RateLimiter:
    """Allow at most `limit` requests per `window_seconds` for each client key."""

    def __init__(self, scope: str, limit: int, window_seconds: int = 60):
        self.scope = scope
        self.limit = limit
        self.window = window_seconds
        self._hits: Dict[str, Deque[float]] = {}
        self._lock = threading.Lock()

    @staticmethod
    def client_key(request: Request) -> str:
        # Behind a proxy (Render) uvicorn --proxy-headers puts the real IP here
        return request.client.host if request.client else "unknown"

    def hit(self, key: str) -> float:
        """Record a request; returns 0 if allowed, else seconds until retry."""
        now = time.monotonic()
        with self._lock:
            if len(self._hits) > _MAX_TRACKED_KEYS:
                self._prune(now)
            window = self._hits.setdefault(key, deque())
            while window and now - window[0] >= self.window:
                window.popleft()
            if len(window) >= self.limit:
                return max(1.0, self.window - (now - window[0]))
            window.append(now)
            return 0.0

    def _prune(self, now: float) -> None:
        stale = [k for k, w in self._hits.items() if not w or now - w[-1] >= self.window]
        for k in stale:
            del self._hits[k]

    def reset(self) -> None:
        with self._lock:
            self._hits.clear()

    def __call__(self, request: Request) -> None:
        if not settings.RATE_LIMIT_ENABLED:
            return
        retry_after = self.hit(f"{self.scope}:{self.client_key(request)}")
        if retry_after:
            raise HTTPException(
                status_code=429,
                detail=f"Too many requests. Please wait {int(retry_after)} seconds and try again.",
                headers={"Retry-After": str(int(retry_after))},
            )


auth_limiter = RateLimiter("auth", settings.RATE_LIMIT_AUTH_PER_MIN, 60)
query_limiter = RateLimiter("query", settings.RATE_LIMIT_QUERY_PER_MIN, 60)
upload_limiter = RateLimiter("upload", settings.RATE_LIMIT_UPLOAD_PER_MIN, 60)
demo_limiter = RateLimiter("demo", settings.RATE_LIMIT_DEMO_PER_HOUR, 3600)
