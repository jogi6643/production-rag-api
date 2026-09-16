"""
Embedding function — project 2 ke store_chroma.py se bilkul wahi logic.

Alag file isliye hai taaki test me ise fake se badla ja sake
(bina Ollama chalaye).
"""

from typing import Callable, Protocol
from openai import OpenAI
from app.config import Settings


class EmbedFn(Protocol):
    def __call__(self, text: str) -> list[float]: ...


def make_embedder(settings: Settings) -> EmbedFn:
    """Ek embed(text) -> vector function banao jo settings ko band kar leta hai."""
    client = OpenAI(base_url=settings.ollama_base_url,
                    api_key=settings.ollama_api_key)
    model = settings.embed_model

    def embed(text: str) -> list[float]:
        response = client.embeddings.create(model=model, input=text)
        return response.data[0].embedding

    return embed
