"""Dependency providers."""

from fastapi import Depends, HTTPException, Request
from app.config import Settings, get_settings
from app.cache import Cache
from app.llm import LLM
from app.retriever import ChromaRetriever


def get_retriever(request: Request) -> ChromaRetriever:
    retriever = getattr(request.app.state, "retriever", None)
    if retriever is None or not retriever.ready:
        raise HTTPException(status_code=503, detail="Retriever is not ready")
    return retriever


def get_llm(request: Request) -> LLM:
    llm = getattr(request.app.state, "llm", None)
    if llm is None:
        raise HTTPException(status_code=503, detail="LLM is not ready")
    return llm


def get_cache(request: Request) -> Cache | None:
    """None = caching band hai. Router ise handle karta hai."""
    return getattr(request.app.state, "cache", None)