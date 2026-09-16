"""Cache ke tests. In-memory hamesha, Redis agar chal raha ho."""

import time
import pytest

from app.cache import InMemoryCache, RedisCache, make_key


# ---------------- KEY ----------------
BASE = dict(question="return window", top_k=3, section=None,
            embed_model="nomic-embed-text", chat_model="qwen2.5:7b",
            index_version="shopkart_policies:6")


def test_same_input_same_key():
    assert make_key(**BASE) == make_key(**BASE)


def test_case_and_space_ignored():
    a = make_key(**BASE)
    b = make_key(**{**BASE, "question": "  Return Window  "})
    assert a == b


@pytest.mark.parametrize("field,value", [
    ("question", "shipping time"),
    ("top_k", 5),
    ("section", "Returns"),
    ("embed_model", "other-embed"),      # model badla -> naya jawab
    ("chat_model", "other-chat"),
    ("index_version", "shopkart_policies:7"),   # reingest -> purani cache bekaar
])
def test_any_change_changes_the_key(field, value):
    assert make_key(**BASE) != make_key(**{**BASE, field: value})


# ---------------- IN-MEMORY ----------------
def test_memory_get_set():
    c = InMemoryCache()
    assert c.get("k") is None
    c.set("k", {"answer": "hi"}, ttl_s=60)
    assert c.get("k") == {"answer": "hi"}


def test_memory_ttl_expires():
    c = InMemoryCache()
    c.set("k", {"answer": "hi"}, ttl_s=0)
    time.sleep(0.01)
    assert c.get("k") is None


def test_memory_evicts_when_full():
    c = InMemoryCache(max_items=2)
    c.set("a", {"v": 1}, 60); c.set("b", {"v": 2}, 60); c.set("c", {"v": 3}, 60)
    assert len(c._data) == 2


# ---------------- API ----------------
def test_second_call_is_cached(client):
    body1 = client.post("/ask", json={"question": "money back"}).json()
    body2 = client.post("/ask", json={"question": "money back"}).json()
    assert body1["cached"] is False
    assert body2["cached"] is True
    assert body1["answer"] == body2["answer"]
    assert body1["sources"] == body2["sources"]


def test_different_question_is_not_cached(client):
    client.post("/ask", json={"question": "money back"})
    assert client.post("/ask", json={"question": "shipping time"}
                       ).json()["cached"] is False


def test_different_top_k_is_not_cached(client):
    client.post("/ask", json={"question": "money back", "top_k": 1})
    assert client.post("/ask", json={"question": "money back", "top_k": 2}
                       ).json()["cached"] is False


def test_ready_reports_cache(client):
    assert client.get("/ready").json()["checks"]["cache"].startswith("memory")


# ---------------- REDIS (skip agar chalu nahi) ----------------
def _redis_up(url="redis://localhost:6379/0") -> bool:
    try:
        return RedisCache(url).ping()
    except Exception:
        return False


@pytest.mark.skipif(not _redis_up(), reason="Redis nahi chal raha")
def test_redis_roundtrip():
    c = RedisCache("redis://localhost:6379/0")
    c.set("test:k", {"answer": "hi"}, ttl_s=30)
    assert c.get("test:k") == {"answer": "hi"}


@pytest.mark.skipif(not _redis_up(), reason="Redis nahi chal raha")
def test_redis_ttl_is_set():
    import redis
    c = RedisCache("redis://localhost:6379/0")
    c.set("test:ttl", {"a": 1}, ttl_s=30)
    r = redis.Redis.from_url("redis://localhost:6379/0")
    assert 0 < r.ttl("test:ttl") <= 30


def test_redis_down_does_not_crash():
    """Cache down = MISS, 500 NAHI. Ye sabse zaroori test hai."""
    c = RedisCache("redis://localhost:6399/0")     # koi wahan hai hi nahi
    assert c.ping() is False
    assert c.get("k") is None                      # crash nahi
    c.set("k", {"a": 1}, 60)                       # crash nahi