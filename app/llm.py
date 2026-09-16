"""
LLM layer — jawab banana.

Do function hain: `answer()` (poora jawab) aur `stream_answer()` (token by token).
Dono ek hi prompt use karte hain, taaki behaviour alag na ho jaaye.
"""

from typing import Iterator
from openai import OpenAI
from app.config import Settings

SYSTEM_PROMPT = (
    "You are a ShopKart customer support assistant.\n"
    "Answer ONLY from the policy passages given below.\n"
    "If the passages do not contain the answer, say exactly: "
    "\"I don't have that information in our policies.\"\n"
    "Do not invent policies, dates, numbers, or countries.\n"
    "Keep the answer under 4 sentences."
)


def build_prompt(question: str, hits: list[dict]) -> list[dict]:
    """Retrieved passages ko prompt me daalo, section ke naam ke saath."""
    context = "\n\n".join(
        f"[{h['section']}] {h['text']}" for h in hits
    )
    return [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user",
         "content": f"Policy passages:\n{context}\n\nCustomer question: {question}"},
    ]


class LLM:
    def __init__(self, settings: Settings):
        self._client = OpenAI(base_url=settings.ollama_base_url,
                              api_key=settings.ollama_api_key)
        self._model = settings.chat_model
        self._timeout = settings.request_timeout_s

    def answer(self, question: str, hits: list[dict]) -> str:
        response = self._client.chat.completions.create(
            model=self._model,
            messages=build_prompt(question, hits),
            temperature=0,
            timeout=self._timeout,
        )
        return response.choices[0].message.content or ""

    def stream_answer(self, question: str, hits: list[dict]) -> Iterator[str]:
        stream = self._client.chat.completions.create(
            model=self._model,
            messages=build_prompt(question, hits),
            temperature=0,
            timeout=self._timeout,
            stream=True,
        )
        for chunk in stream:
            delta = chunk.choices[0].delta.content
            if delta:
                yield delta