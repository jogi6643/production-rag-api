"""RAG endpoints — ek normal, ek streaming."""

import asyncio
import json
import time

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse

from app.cache import Cache, make_key
from app.config import Settings, get_settings
from app.deps import get_cache, get_llm, get_retriever
from app.llm import LLM
from app.retriever import ChromaRetriever
from app.security import rate_limit
from app.schemas import (AskRequest, AskResponse, ErrorDetail,
                          RateLimitError, Source, UnknownSectionError)

router = APIRouter(tags=["rag"])

NO_ANSWER = "I don't have that information in our policies."

ERROR_RESPONSES = {
    400: {"model": UnknownSectionError,
          "description": "Unknown `section`. The response lists the valid names."},
    401: {"model": ErrorDetail, "description": "API key missing or invalid."},
    404: {"model": ErrorDetail,
          "description": "Nothing in the index matched the question."},
    429: {"model": RateLimitError,
          "description": "Rate limit exceeded. See the `Retry-After` header."},
    503: {"model": ErrorDetail, "description": "Index or model not ready."},
}




async def _retrieve(retriever: ChromaRetriever, req: AskRequest,
                    settings: Settings) -> list[dict]:
    # Galat section = client ki galti -> 400, 404 nahi.
    # Aur valid naam bata do, taaki user andaza na lagaye.
    if req.section is not None and req.section not in retriever.sections():
        raise HTTPException(
            status_code=400,
            detail={"error": "unknown_section",
                    "message": f"Unknown section '{req.section}'.",
                    "valid_sections": retriever.sections()},
        )

    top_k = req.top_k if req.top_k is not None else settings.top_k_default
    hits = await asyncio.to_thread(
        retriever.search, req.question, top_k, req.section, settings.min_score
    )
    if not hits:
        raise HTTPException(status_code=404,
                            detail="No policy passage matched that question.")
    return hits


@router.post(
    "/ask",
    response_model=AskResponse,
    summary="Ask a policy question",
    description=(
        "Retrieves the most relevant policy passages and asks the model to answer "
        "**only from those passages**.\n\n"
        "- Repeat the same question and you get a cached answer (`cached: true`)\n"
        "- Every answer carries the `sources` it was built from\n"
        "- Needs the `X-API-Key` header when authentication is configured"
    ),
    responses=ERROR_RESPONSES,
)
async def ask(
    request: Request,
    req: AskRequest,
    retriever: ChromaRetriever = Depends(get_retriever),
    llm: LLM = Depends(get_llm),
    cache: Cache | None = Depends(get_cache),
    settings: Settings = Depends(get_settings),
    client: str = Depends(rate_limit),
) -> AskResponse:
    """Poora jawab ek baar me. Cache ke saath."""
    t0 = time.perf_counter()
    top_k = req.top_k if req.top_k is not None else settings.top_k_default

    key = None
    if cache is not None:
        key = make_key(question=req.question, top_k=top_k, section=req.section,
                       embed_model=settings.embed_model,
                       chat_model=settings.chat_model,
                       index_version=request.app.state.index_version)
        hit = cache.get(key)
        if hit is not None:
            # latency_ms HAR BAAR naya -- cache se purani latency lautana jhooth hoga
            return AskResponse(answer=hit["answer"],
                               sources=[Source(**s) for s in hit["sources"]],
                               latency_ms=int((time.perf_counter() - t0) * 1000),
                               cached=True)

    hits = await _retrieve(retriever, req, settings)
    answer = await asyncio.to_thread(llm.answer, req.question, hits)
    answer = answer.strip()

    if cache is not None and key is not None:
        cache.set(key, {"answer": answer, "sources": hits}, settings.cache_ttl_s)

    return AskResponse(
        answer=answer,
        sources=[Source(**h) for h in hits],
        latency_ms=int((time.perf_counter() - t0) * 1000),
        cached=False,
    )


@router.post(
    "/ask/stream",
    summary="Ask a policy question (streaming)",
    description=(
        "Same as `/ask`, but the answer arrives token by token as "
        "**Server-Sent Events**.\n\n"
        "Event order is guaranteed:\n\n"
        "1. `sources` — citations, sent immediately so the UI can show them\n"
        "2. `token` — one per chunk of the answer\n"
        "3. `done` — carries `latency_ms`\n\n"
        "```\n"
        "event: sources\n"
        "data: {\"sources\": [...]}\n\n"
        "event: token\n"
        "data: {\"text\": \"Returns \"}\n\n"
        "event: done\n"
        "data: {\"latency_ms\": 2431}\n"
        "```\n\n"
        "**Swagger UI buffers the whole stream**, so it will not show the typing "
        "effect here. Use `curl -N` or a real client to see it."
    ),
    responses={
        200: {"description": "SSE stream",
              "content": {"text/event-stream": {"example":
                  "event: sources\ndata: {\"sources\": [...]}\n\n"
                  "event: token\ndata: {\"text\": \"Returns \"}\n\n"
                  "event: done\ndata: {\"latency_ms\": 2431}\n\n"}}},
        **ERROR_RESPONSES,
    },
)
async def ask_stream(
    request: Request,
    req: AskRequest,
    retriever: ChromaRetriever = Depends(get_retriever),
    llm: LLM = Depends(get_llm),
    settings: Settings = Depends(get_settings),
    client: str = Depends(rate_limit),
):
    """Server-Sent Events. Sources pehle, phir tokens, phir done."""
    t0 = time.perf_counter()
    hits = await _retrieve(retriever, req, settings)      # 404 stream se PEHLE

    async def event_stream():
        # 1. sources -- taaki UI turant citations dikha sake
        yield _sse("sources", {"sources": hits})

        # 2. tokens
        queue: asyncio.Queue = asyncio.Queue()
        loop = asyncio.get_running_loop()

        def produce():
            try:
                for token in llm.stream_answer(req.question, hits):
                    asyncio.run_coroutine_threadsafe(queue.put(token), loop)
            except Exception as e:                      # noqa: BLE001
                asyncio.run_coroutine_threadsafe(
                    queue.put({"__error__": str(e)}), loop)
            finally:
                asyncio.run_coroutine_threadsafe(queue.put(None), loop)

        asyncio.get_running_loop().run_in_executor(None, produce)

        while True:
            item = await queue.get()
            if item is None:
                break
            if isinstance(item, dict):
                yield _sse("error", item)
                return
            if await request.is_disconnected():          # client bhaag gaya
                return
            yield _sse("token", {"text": item})

        # 3. done -- metadata
        yield _sse("done", {"latency_ms": int((time.perf_counter() - t0) * 1000)})

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


def _sse(event: str, data: dict) -> str:
    """SSE wire format: event line, data line, khaali line."""
    return f"event: {event}\ndata: {json.dumps(data)}\n\n"