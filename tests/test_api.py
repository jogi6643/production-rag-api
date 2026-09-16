import pytest
from conftest import fake_embed
from app.retriever import ChromaRetriever


# ---------------- API level ----------------
def test_health(client):
    r = client.get("/health")
    assert r.status_code == 200 and r.json()["status"] == "ok"


def test_ready_reports_index_details(client):
    body = client.get("/ready").json()
    assert body["ready"] is True
    assert body["checks"]["retriever"] == "ok"
    assert body["checks"]["collection"] == "shopkart_policies"
    assert body["checks"]["documents"] == "3"


def test_ask_returns_sources(client):
    r = client.post("/ask", json={"question": "returns within days"})
    assert r.status_code == 200
    body = r.json()
    assert body["sources"][0]["section"] == "Returns"
    assert body["sources"][0]["source"] == "test.md"
    assert 0 < body["sources"][0]["score"] <= 1
    # `answer` ab LLM se aata hai, raw chunk nahi -- ye Topic 4 ka badlav hai
    assert isinstance(body["answer"], str) and body["answer"]


def test_section_filter(client):
    r = client.post("/ask", json={"question": "returns within days",
                                  "section": "Shipping"})
    assert r.status_code == 200
    assert all(s["section"] == "Shipping" for s in r.json()["sources"])


def test_top_k_respected(client):
    assert len(client.post("/ask", json={"question": "days", "top_k": 1}
                           ).json()["sources"]) == 1
    assert len(client.post("/ask", json={"question": "days", "top_k": 3}
                           ).json()["sources"]) == 3


def test_validation(client):
    assert client.post("/ask", json={"question": "hi"}).status_code == 422
    assert client.post("/ask", json={"question": "days", "top_k": 99}).status_code == 422


def test_unknown_section_is_400_not_404(client):
    """'Warranty' is index me hai hi nahi -> client ki galti -> 400."""
    r = client.post("/ask", json={"question": "days", "section": "Warranty"})
    assert r.status_code == 400
    assert r.json()["detail"]["error"] == "unknown_section"


# ---------------- Retriever level ----------------
def test_missing_collection_fails_loudly(chroma_dir):
    r = ChromaRetriever(chroma_dir, "does_not_exist", fake_embed, "fake")
    with pytest.raises(Exception):
        r.load()
    assert r.ready is False


def test_search_before_load_raises(chroma_dir):
    r = ChromaRetriever(chroma_dir, "shopkart_policies", fake_embed, "fake")
    with pytest.raises(RuntimeError, match="not loaded"):
        r.search("x", 3)


def test_min_score_filters(chroma_dir):
    r = ChromaRetriever(chroma_dir, "shopkart_policies", fake_embed, "fake")
    r.load()
    assert len(r.search("returns within days", 3, min_score=0.0)) > 0
    assert r.search("returns within days", 3, min_score=0.99) == []


def test_unknown_section_returns_400_with_valid_list(client):
    """Swagger ka placeholder 'string' bhejo -- saaf 400 milna chahiye, 404 nahi."""
    r = client.post("/ask", json={"question": "return window", "section": "string"})
    assert r.status_code == 400
    detail = r.json()["detail"]
    assert detail["error"] == "unknown_section"
    assert "Returns" in detail["valid_sections"]


def test_ready_lists_sections(client):
    checks = client.get("/ready").json()["checks"]
    assert "Returns" in checks["sections"]