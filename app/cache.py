"""
Cache layer.

Do implementations, ek interface:
  InMemoryCache  -- dev aur tests ke liye, koi server nahi chahiye
  RedisCache     -- production, kai workers ke beech share hoti hai

Router ko farq nahi padta -- wo sirf get/set jaanta hai.
"""

from __future__ import annotations

import hashlib
import json
import time
from typing import Any, Protocol


class Cache(Protocol):
    def get(self, key: str) -> dict | None: ...
    def set(self, key: str, value: dict, ttl_s: int) -> None: ...
    def ping(self) -> bool: ...
    @property
    def name(self) -> str: ...


# ==========================================================
# KEY -- sabse important hissa
# ==========================================================
def make_key(*, question: str, top_k: int, section: str | None,
             embed_model: str, chat_model: str, index_version: str) -> str:
    """
    Key me WO SAB kuch hona chahiye jo jawab badal sakta hai.

    Ek bhi cheez chhooti -> purana jawab naye config ke saath milega,
    aur koi error nahi aayega. Silent wrongness.
    """
    payload = {
        "q": question.strip().lower(),   # "Return policy?" == "return policy?"
        "k": top_k,
        "s": section,
        "em": embed_model,               # embed model badla -> naye results
        "cm": chat_model,                # chat model badla -> naya jawab
        "iv": index_version,             # index dobara bana -> purana jawab bekaar
    }
    raw = json.dumps(payload, sort_keys=True)   # sort_keys ZAROORI
    return "ask:" + hashlib.sha256(raw.encode()).hexdigest()[:32]


# ==========================================================
# IN-MEMORY
# ==========================================================
class InMemoryCache:
    """Ek process ke andar. Restart par khatam. Dev/tests ke liye."""

    def __init__(self, max_items: int = 1000):
        self._data: dict[str, tuple[float, dict]] = {}
        self._max = max_items

    @property
    def name(self) -> str:
        return "memory"

    def get(self, key: str) -> dict | None:
        item = self._data.get(key)
        if item is None:
            return None
        expires_at, value = item
        if time.time() > expires_at:
            self._data.pop(key, None)          # expire ho gaya
            return None
        return value

    def set(self, key: str, value: dict, ttl_s: int) -> None:
        if len(self._data) >= self._max:
            oldest = min(self._data, key=lambda k: self._data[k][0])
            self._data.pop(oldest, None)
        self._data[key] = (time.time() + ttl_s, value)

    def ping(self) -> bool:
        return True


# ==========================================================
# REDIS
# ==========================================================
class RedisCache:
    """Kai workers/machines ke beech share hoti hai. Restart par bachti hai."""

    def __init__(self, url: str):
        import redis
        self._r = redis.Redis.from_url(url, decode_responses=True,
                                       socket_connect_timeout=2, socket_timeout=2)

    @property
    def name(self) -> str:
        return "redis"

    def get(self, key: str) -> dict | None:
        try:
            raw = self._r.get(key)
        except Exception:
            return None                        # cache down = MISS, crash nahi
        return json.loads(raw) if raw else None

    def set(self, key: str, value: dict, ttl_s: int) -> None:
        try:
            self._r.setex(key, ttl_s, json.dumps(value))
        except Exception:
            pass                               # cache down = chup-chaap skip

    def ping(self) -> bool:
        try:
            return bool(self._r.ping())
        except Exception:
            return False


def make_cache(backend: str, redis_url: str) -> Cache:
    if backend == "redis":
        return RedisCache(redis_url)
    return InMemoryCache()