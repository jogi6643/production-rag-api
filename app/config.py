"""Saari configuration ek jagah, typed aur validated."""

from functools import lru_cache
from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env", env_file_encoding="utf-8", extra="ignore",
        populate_by_name=True
    )

    app_name: str = "ShopKart RAG API"
    version: str = "0.3.0"
    env: str = Field(default="dev", pattern="^(dev|staging|prod)$")

    # --- LLM / embeddings (Ollama, OpenAI-compatible) ---
    ollama_base_url: str = "http://localhost:11434/v1"
    ollama_api_key: str = "ollama"            # Ollama parwah nahi karta, field chahiye
    embed_model: str = "nomic-embed-text"     # project 2 ka WAHI model
    chat_model: str = "qwen2.5:7b"

    # --- vector store (IS project ka apna index) ---
    chroma_path: str = "./chroma_db"
    collection: str = "shopkart_policies"
    doc_path: str = "./docs/shopkart_policies.md"

    # --- cache ---
    cache_backend: str = Field(default="memory", pattern="^(memory|redis|off)$")
    redis_url: str = "redis://localhost:6379/0"
    cache_ttl_s: int = Field(default=3600, ge=0)

    # --- security ---
    # "name:secret,name2:secret2"  -- khaali = auth band (dev)
    api_keys_raw: str = Field(default="", alias="API_KEYS")
    rate_limit: int = Field(default=0, ge=0, description="0 = no limit")
    rate_window_s: int = Field(default=60, gt=0)

    # --- observability ---
    log_level: str = Field(default="INFO",
                           pattern="^(DEBUG|INFO|WARNING|ERROR|CRITICAL)$")
    json_logs: bool = False          # dev me text, prod me JSON

    # --- behaviour ---
    top_k_default: int = Field(default=3, ge=1, le=10)
    min_score: float = Field(default=0.0, ge=-1.0, le=1.0,
                             description="Is se kam score wale hits phenk do")
    request_timeout_s: float = Field(default=30.0, gt=0)


    @property
    def api_keys(self) -> dict[str, str]:
        """'alice:sk-1,bob:sk-2' -> {'alice': 'sk-1', 'bob': 'sk-2'}"""
        out: dict[str, str] = {}
        for pair in self.api_keys_raw.split(","):
            pair = pair.strip()
            if not pair or ":" not in pair:
                continue
            name, _, secret = pair.partition(":")
            if name.strip() and secret.strip():
                out[name.strip()] = secret.strip()
        return out


@lru_cache
def get_settings() -> Settings:
    return Settings()