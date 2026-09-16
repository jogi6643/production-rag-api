"""Request / response models — API ka contract aur Swagger ka source."""

from typing import Literal
from pydantic import BaseModel, Field


class AskRequest(BaseModel):
    question: str = Field(
        min_length=3, max_length=500,
        description="The customer's question, in plain language.")
    top_k: int | None = Field(
        default=None, ge=1, le=10,
        description="How many passages to retrieve. Omit to use the server default.")
    section: str | None = Field(
        default=None, max_length=50,
        description=("Restrict the search to one policy section. "
                     "Omit to search all sections. "
                     "Valid names are listed at GET /ready."))

    # Swagger ab 'string' placeholder ki jagah ye asli examples dikhayega
    model_config = {
        "json_schema_extra": {
            "examples": [
                {"question": "how many days do I have to return something?"},
                {"question": "how do I get my money back?", "top_k": 5},
                {"question": "what is covered?", "section": "Warranty"},
            ]
        }
    }


class Source(BaseModel):
    section: str = Field(description="Policy section this passage came from")
    source: str = Field(description="Source document file name")
    score: float = Field(description="Cosine similarity, 1.0 = perfect match")
    text: str = Field(description="The passage text sent to the model")


class AskResponse(BaseModel):
    answer: str = Field(description="The model's answer, grounded in `sources`")
    sources: list[Source] = Field(description="Passages the answer was built from")
    latency_ms: int = Field(description="Time taken for THIS request")
    cached: bool = Field(default=False,
                         description="true = answer came from cache, no LLM call")

    model_config = {
        "json_schema_extra": {
            "examples": [{
                "answer": "Returns are accepted within 7 days of delivery.",
                "sources": [{"section": "Returns", "source": "shopkart_policies.md",
                             "score": 0.6281,
                             "text": "Returns. Returns are accepted within 7 days..."}],
                "latency_ms": 2431,
                "cached": False,
            }]
        }
    }


class HealthResponse(BaseModel):
    status: Literal["ok"]
    uptime_s: int
    version: str
    env: str


class ReadyResponse(BaseModel):
    ready: bool = Field(description="false = traffic mat bhejo")
    checks: dict[str, str] = Field(
        description="Har dependency ki haalat, aur index ki pehchaan")

    model_config = {
        "json_schema_extra": {
            "examples": [{
                "ready": True,
                "checks": {"retriever": "ok", "collection": "shopkart_policies",
                           "embed_model": "nomic-embed-text", "documents": "6",
                           "sections": "Order cancellation, Refunds, Returns, Shipping, Warranty",
                           "cache": "memory:up"},
            }]
        }
    }


# ==========================================================
# Error models -- Swagger me "Undocumented" ki jagah asli shape
# ==========================================================
class ErrorDetail(BaseModel):
    detail: str

    model_config = {"json_schema_extra": {
        "examples": [{"detail": "Missing API key. Send it in the X-API-Key header."}]}}


class UnknownSectionError(BaseModel):
    detail: dict

    model_config = {"json_schema_extra": {"examples": [{
        "detail": {"error": "unknown_section",
                   "message": "Unknown section 'string'.",
                   "valid_sections": ["Refunds", "Returns", "Shipping"]}}]}}


class RateLimitError(BaseModel):
    detail: dict

    model_config = {"json_schema_extra": {"examples": [{
        "detail": {"error": "rate_limited",
                   "message": "Limit is 5 requests per 60s.",
                   "retry_after_s": 27}}]}}