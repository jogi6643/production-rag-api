"""
API key auth + rate limiting.

Dono middleware nahi, DEPENDENCY hain -- taaki /health aur /ready
inse bache rahein (load balancer ke paas key nahi hoti).
"""

from __future__ import annotations

import secrets
import time

from fastapi import Depends, HTTPException, Request, status
from fastapi.security import APIKeyHeader

from app.cache import Cache
from app.config import Settings, get_settings

API_KEY_HEADER = APIKeyHeader(name="X-API-Key", auto_error=False)


# ==========================================================
# AUTH
# ==========================================================
def require_api_key(
    request: Request,
    key: str | None = Depends(API_KEY_HEADER),
    settings: Settings = Depends(get_settings),
) -> str:
    """Valid key ka NAAM lautata hai (rate limit isi par lagegi).

    Naam `request.state` me bhi rakhte hain taaki access log me dikhe.
    SECRET kabhi log nahi hota -- sirf naam.
    """
    if not settings.api_keys:
        request.state.client_name = "anonymous"
        return "anonymous"                       # auth band hai (dev)

    if not key:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing API key. Send it in the X-API-Key header.",
            headers={"WWW-Authenticate": "APIKey"},
        )

    # compare_digest -- timing attack se bachne ke liye.
    # `==` jaldi return kar deta hai, jisse attacker ek-ek character guess kar sakta hai.
    for name, secret in settings.api_keys.items():
        if secrets.compare_digest(key, secret):
            request.state.client_name = name
            return name

    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Invalid API key.",
        headers={"WWW-Authenticate": "APIKey"},
    )


# ==========================================================
# RATE LIMIT -- fixed window
# ==========================================================
class RateLimiter:
    """Har client ko `limit` requests per `window_s`.

    Fixed window: window ke andar count badhta hai, window badalte hi reset.
    Simple hai; edge par do window ki requests paas ho sakti hain -- production
    me sliding window ya token bucket behtar hai.
    """

    def __init__(self, cache: Cache | None, limit: int, window_s: int):
        self._cache = cache
        self.limit = limit
        self.window_s = window_s

    def check(self, client_id: str) -> tuple[bool, int, int]:
        """(allowed, remaining, reset_in_s)"""
        if self._cache is None or self.limit <= 0:
            return True, self.limit, self.window_s

        now = int(time.time())
        window_start = now - (now % self.window_s)
        reset_in = window_start + self.window_s - now
        key = f"rl:{client_id}:{window_start}"

        entry = self._cache.get(key) or {"count": 0}
        count = entry["count"] + 1

        if count > self.limit:
            return False, 0, reset_in

        self._cache.set(key, {"count": count}, ttl_s=self.window_s + 1)
        return True, max(self.limit - count, 0), reset_in


def rate_limit(
    request: Request,
    response_client: str = Depends(require_api_key),
    settings: Settings = Depends(get_settings),
) -> str:
    """Auth ke BAAD chalti hai -- limit per key hoti hai, per IP nahi."""
    cache = getattr(request.app.state, "cache", None)
    limiter = RateLimiter(cache, settings.rate_limit, settings.rate_window_s)

    allowed, remaining, reset_in = limiter.check(response_client)

    # Headers hamesha bhejo -- client khud ko sambhal sake
    request.state.rate_headers = {
        "X-RateLimit-Limit": str(limiter.limit),
        "X-RateLimit-Remaining": str(remaining),
        "X-RateLimit-Reset": str(reset_in),
    }

    if not allowed:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail={"error": "rate_limited",
                    "message": f"Limit is {limiter.limit} requests per "
                               f"{limiter.window_s}s.",
                    "retry_after_s": reset_in},
            headers={**request.state.rate_headers, "Retry-After": str(reset_in)},
        )

    return response_client