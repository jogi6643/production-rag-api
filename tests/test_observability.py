"""Request IDs, error handling, metrics."""

import json
import logging

import pytest
from fastapi import APIRouter

from app.observability import JsonFormatter, Metrics, request_id_ctx


# ---------------- REQUEST ID ----------------
def test_response_has_request_id(client):
    r = client.post("/ask", json={"question": "money back"})
    assert len(r.headers["X-Request-ID"]) == 32


def test_client_request_id_is_kept(client):
    """Client ne id bheji -> wahi wapas aayegi (distributed tracing)."""
    rid = "trace-from-the-gateway"
    r = client.post("/ask", json={"question": "money back"},
                    headers={"X-Request-ID": rid})
    assert r.headers["X-Request-ID"] == rid


def test_each_request_gets_a_different_id(client):
    a = client.get("/health").headers["X-Request-ID"]
    b = client.get("/health").headers["X-Request-ID"]
    assert a != b


# ---------------- ERROR HANDLING ----------------
@pytest.fixture
def boom_client(chroma_dir, monkeypatch):
    """Ek route jo hamesha crash karta hai.

    NOTE: raise_server_exceptions=False ZAROORI hai. Default me TestClient
    exception ko DOBARA raise kar deta hai (taaki test me traceback dikhe),
    isliye humara 500 handler kabhi test hi nahi hota. Asli server hamesha
    500 hi lautata hai.
    """
    from fastapi.testclient import TestClient
    from conftest import fake_embed, FakeLLM
    from app.config import get_settings

    get_settings.cache_clear()
    monkeypatch.setenv("CHROMA_PATH", chroma_dir)
    import app.main as main_mod
    monkeypatch.setattr(main_mod, "make_embedder", lambda s: fake_embed)
    monkeypatch.setattr(main_mod, "LLM", lambda s: FakeLLM())

    router = APIRouter()

    @router.get("/boom")
    def boom():
        raise ValueError("database on fire")

    main_mod.app.include_router(router)
    try:
        with TestClient(main_mod.app, raise_server_exceptions=False) as c:
            yield c
    finally:
        main_mod.app.router.routes = [
            r for r in main_mod.app.router.routes
            if getattr(r, "path", None) != "/boom"]
        get_settings.cache_clear()


def test_unhandled_error_is_500_not_a_crash(boom_client):
    r = boom_client.get("/boom")
    assert r.status_code == 500


def test_error_body_hides_the_traceback(boom_client):
    r = boom_client.get("/boom")
    detail = r.json()["detail"]
    assert detail["error"] == "internal_error"
    assert "database on fire" not in json.dumps(detail)   # leak nahi hona chahiye
    assert "Traceback" not in json.dumps(detail)


def test_error_body_carries_request_id(boom_client):
    r = boom_client.get("/boom")
    assert r.json()["detail"]["request_id"] == r.headers["X-Request-ID"]


# ---------------- METRICS ----------------
def test_metrics_endpoint_shape(client):
    body = client.get("/metrics").json()
    assert set(body) == {"uptime_s", "counters", "latency_ms", "error_rate"}
    assert set(body["latency_ms"]) == {"p50", "p95", "p99", "max", "samples"}


def test_metrics_count_requests(client):
    before = client.get("/metrics").json()["counters"].get("requests_total", 0)
    client.post("/ask", json={"question": "money back"})
    after = client.get("/metrics").json()["counters"]["requests_total"]
    assert after == before + 1


def test_metrics_ignore_ops_endpoints(client):
    """Health checks har 5 second aate hain -- unse metrics gande ho jaate."""
    before = client.get("/metrics").json()["counters"].get("requests_total", 0)
    for _ in range(5):
        client.get("/health")
        client.get("/ready")
    after = client.get("/metrics").json()["counters"].get("requests_total", 0)
    assert after == before


def test_metrics_track_status_codes(client):
    client.post("/ask", json={"question": "hi"})            # 422
    counters = client.get("/metrics").json()["counters"]
    assert counters.get("status_422", 0) >= 1


def test_percentiles_are_ordered():
    m = Metrics()
    for ms in range(1, 101):
        m.observe_latency(float(ms))
    lat = m.snapshot()["latency_ms"]
    assert lat["p50"] <= lat["p95"] <= lat["p99"] <= lat["max"]
    assert lat["samples"] == 100


def test_error_rate():
    m = Metrics()
    for _ in range(9):
        m.inc("requests_total"); m.inc("status_200")
    m.inc("requests_total"); m.inc("status_500")
    assert m.snapshot()["error_rate"] == 0.1


# ---------------- JSON LOGS ----------------
def test_json_formatter_emits_valid_json():
    request_id_ctx.set("abc123")
    rec = logging.LogRecord("api", logging.INFO, __file__, 1,
                            "GET /ask 200", None, None)
    rec.fields = {"status": 200, "ms": 12.3}
    out = json.loads(JsonFormatter().format(rec))
    assert out["level"] == "INFO"
    assert out["msg"] == "GET /ask 200"
    assert out["request_id"] == "abc123"
    assert out["status"] == 200 and out["ms"] == 12.3


def test_json_formatter_includes_exception():
    try:
        raise ValueError("boom")
    except ValueError:
        import sys
        rec = logging.LogRecord("api", logging.ERROR, __file__, 1,
                                "failed", None, sys.exc_info())
    out = json.loads(JsonFormatter().format(rec))
    assert "ValueError: boom" in out["exc"]