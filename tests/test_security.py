"""Auth aur rate limiting ke tests."""

import pytest
from fastapi.testclient import TestClient


@pytest.fixture
def secure_client(chroma_dir, monkeypatch):
    """Auth ON (2 keys), rate limit 3 requests / 60s."""
    from app.config import get_settings
    get_settings.cache_clear()
    monkeypatch.setenv("CHROMA_PATH", chroma_dir)
    monkeypatch.setenv("API_KEYS", "alice:sk-alice-123,bob:sk-bob-456")
    monkeypatch.setenv("RATE_LIMIT", "3")
    monkeypatch.setenv("RATE_WINDOW_S", "60")

    from conftest import fake_embed, FakeLLM
    import app.main as main_mod
    monkeypatch.setattr(main_mod, "make_embedder", lambda s: fake_embed)
    monkeypatch.setattr(main_mod, "LLM", lambda s: FakeLLM())

    with TestClient(main_mod.app) as c:
        yield c
    get_settings.cache_clear()


ASK = {"question": "money back"}
ALICE = {"X-API-Key": "sk-alice-123"}
BOB = {"X-API-Key": "sk-bob-456"}


# ---------------- AUTH ----------------
def test_no_key_is_401(secure_client):
    r = secure_client.post("/ask", json=ASK)
    assert r.status_code == 401
    assert "X-API-Key" in r.json()["detail"]


def test_wrong_key_is_401(secure_client):
    r = secure_client.post("/ask", json=ASK, headers={"X-API-Key": "sk-nope"})
    assert r.status_code == 401


def test_valid_key_works(secure_client):
    assert secure_client.post("/ask", json=ASK, headers=ALICE).status_code == 200


def test_stream_also_needs_key(secure_client):
    assert secure_client.post("/ask/stream", json=ASK).status_code == 401
    assert secure_client.post("/ask/stream", json=ASK, headers=ALICE).status_code == 200


def test_health_and_ready_need_no_key(secure_client):
    """Load balancer ke paas API key nahi hoti."""
    assert secure_client.get("/health").status_code == 200
    assert secure_client.get("/ready").status_code == 200


def test_auth_off_when_no_keys_configured(client):
    """Dev me API_KEYS khaali -> sab chalta hai."""
    assert client.post("/ask", json=ASK).status_code == 200


# ---------------- RATE LIMIT ----------------
def test_limit_is_enforced(secure_client):
    for i in range(3):
        r = secure_client.post("/ask", json={"question": f"money back {i}"},
                               headers=ALICE)
        assert r.status_code == 200, f"request {i+1} fail hui"

    r = secure_client.post("/ask", json={"question": "money back 4"}, headers=ALICE)
    assert r.status_code == 429
    assert r.json()["detail"]["error"] == "rate_limited"


def test_429_has_retry_after(secure_client):
    for i in range(4):
        r = secure_client.post("/ask", json={"question": f"q{i}"}, headers=ALICE)
    assert r.status_code == 429
    assert "Retry-After" in r.headers
    assert int(r.headers["Retry-After"]) > 0
    assert r.json()["detail"]["retry_after_s"] > 0


def test_headers_on_success(secure_client):
    r = secure_client.post("/ask", json=ASK, headers=ALICE)
    assert r.headers["X-RateLimit-Limit"] == "3"
    assert r.headers["X-RateLimit-Remaining"] == "2"


def test_remaining_counts_down(secure_client):
    rem = []
    for i in range(3):
        r = secure_client.post("/ask", json={"question": f"q{i}"}, headers=ALICE)
        rem.append(r.headers["X-RateLimit-Remaining"])
    assert rem == ["2", "1", "0"]


def test_limit_is_per_key_not_global(secure_client):
    """Alice ki limit khatam -> Bob par asar nahi."""
    for i in range(4):
        secure_client.post("/ask", json={"question": f"q{i}"}, headers=ALICE)
    assert secure_client.post("/ask", json=ASK, headers=ALICE).status_code == 429
    assert secure_client.post("/ask", json=ASK, headers=BOB).status_code == 200


def test_401_comes_before_429(secure_client):
    """Bina key ke 100 requests bhi 401 hi dengi, 429 nahi --
    kyunki rate limit auth ke BAAD chalti hai."""
    for _ in range(10):
        r = secure_client.post("/ask", json=ASK)
    assert r.status_code == 401