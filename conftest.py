"""Shared test fixtures."""

import hashlib
import math
import shutil
import tempfile

import chromadb
import pytest
from fastapi.testclient import TestClient

DIM = 64


def fake_embed(text: str) -> list[float]:
    """Deterministic embedder — Ollama ki zarurat nahi.
    Semantic nahi hai, par wiring test karne ke liye kaafi hai."""
    v = [0.0] * DIM
    for word in text.lower().split():
        v[int(hashlib.md5(word.encode()).hexdigest(), 16) % DIM] += 1.0
    n = math.sqrt(sum(x * x for x in v)) or 1.0
    return [x / n for x in v]


DOCS = [
    ("Returns", "Returns are accepted within 7 days of delivery for most products."),
    ("Refunds", "Refunds are credited within 5 to 7 business days."),
    ("Shipping", "Standard shipping takes 3 to 5 business days within India."),
]


# Ye saari settings .env se aa sakti hain. Tests ko developer ki .env par
# depend NAHI karna chahiye -- warna aapki machine par pass, CI par fail
# (ya ulta). Isliye har test se pehle inhe saaf kar dete hain.
APP_ENV_VARS = [
    "ENV", "API_KEYS", "RATE_LIMIT", "RATE_WINDOW_S",
    "CACHE_BACKEND", "REDIS_URL", "CACHE_TTL_S",
    "CHROMA_PATH", "COLLECTION", "DOC_PATH",
    "EMBED_MODEL", "CHAT_MODEL", "OLLAMA_BASE_URL",
    "TOP_K_DEFAULT", "MIN_SCORE",
]


@pytest.fixture(autouse=True)
def isolate_env(monkeypatch):
    """HAR test ke liye saaf environment. autouse=True -> khud lagti hai."""
    from app.config import get_settings
    for var in APP_ENV_VARS:
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("API_KEYS", "")          # auth OFF by default
    monkeypatch.setenv("RATE_LIMIT", "0")       # rate limit OFF by default
    # .env FILE ko bhi ignore karo -- warna wahan ki values wapas aa jaayengi
    from app.config import Settings
    monkeypatch.setitem(Settings.model_config, "env_file", None)
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.fixture
def chroma_dir():
    """Ek asli Chroma index, fake embeddings ke saath."""
    path = tempfile.mkdtemp()
    db = chromadb.PersistentClient(path=path)
    col = db.get_or_create_collection(name="shopkart_policies",
                                      metadata={"hnsw:space": "cosine"})
    col.upsert(
        ids=[f"test.md#{i}" for i in range(len(DOCS))],
        documents=[t for _, t in DOCS],
        embeddings=[fake_embed(t) for _, t in DOCS],
        metadatas=[{"source": "test.md", "section": s} for s, _ in DOCS],
    )
    del db
    yield path
    shutil.rmtree(path, ignore_errors=True)


class FakeLLM:
    """Scripted LLM -- Ollama ki zarurat nahi."""
    REPLY = "Refunds are credited within 5 to 7 business days."

    def answer(self, question, hits):
        return self.REPLY

    def stream_answer(self, question, hits):
        for word in self.REPLY.split():
            yield word + " "


@pytest.fixture
def client(chroma_dir, monkeypatch):
    """App ko test index par point karo, aur fake embedder inject karo."""
    from app.config import get_settings
    get_settings.cache_clear()
    monkeypatch.setenv("CHROMA_PATH", chroma_dir)

    import app.main as main_mod
    monkeypatch.setattr(main_mod, "make_embedder", lambda settings: fake_embed)
    monkeypatch.setattr(main_mod, "LLM", lambda settings: FakeLLM())

    with TestClient(main_mod.app) as c:
        yield c
    get_settings.cache_clear()