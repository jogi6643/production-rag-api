"""App factory + lifespan."""

from contextlib import asynccontextmanager
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.config import get_settings
from app.cache import make_cache
from app.embeddings import make_embedder
from app.observability import (Metrics, get_logger, install,
                               log_fields, setup_logging)
from app.llm import LLM
from app.retriever import ChromaRetriever
from app.routers import ask, health


METRICS = Metrics()


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()
    setup_logging(settings.log_level, settings.json_logs)
    log = get_logger("startup")
    log.info(f"{settings.app_name} v{settings.version}",
             extra=log_fields(env=settings.env, log_level=settings.log_level,
                              json_logs=settings.json_logs))

    retriever = ChromaRetriever(
        path=settings.chroma_path,
        collection=settings.collection,
        embed_fn=make_embedder(settings),
        embed_model=settings.embed_model,
    )
    retriever.load()                       # nahi mila / khaali -> yahin CRASH
    app.state.retriever = retriever
    app.state.llm = LLM(settings)

    # index_version = index ki pehchaan. Dobara ingest -> nayi value ->
    # purani saari cache keys apne aap bekaar ho jaati hain.
    app.state.index_version = f"{settings.collection}:{retriever.count()}"

    if settings.cache_backend == "off":
        app.state.cache = None
        log.info("cache disabled")
    else:
        cache = make_cache(settings.cache_backend, settings.redis_url)
        alive = cache.ping()
        app.state.cache = cache if alive else None
        log.info("cache ready" if alive else "cache NOT REACHABLE",
                 extra=log_fields(backend=cache.name, alive=alive,
                                  ttl_s=settings.cache_ttl_s))
    log.info("index loaded",
             extra=log_fields(collection=settings.collection,
                              chunks=retriever.count(),
                              embed_model=settings.embed_model))
    log.info("model ready", extra=log_fields(chat_model=settings.chat_model))
    log.info("security ready",
             extra=log_fields(api_keys=len(settings.api_keys),
                              rate_limit=settings.rate_limit or "off",
                              window_s=settings.rate_window_s))

    yield

    retriever.close()
    log.info("shutdown complete")


API_DESCRIPTION = """
Ask questions about **ShopKart policies**. Answers are grounded in a vector
index of the policy document — the model is told to answer *only* from the
passages it is given, and every answer ships with those passages.

### How it works

```
question -> embed -> vector search -> top passages -> LLM -> grounded answer
```

### Authentication

Send your key in the `X-API-Key` header. Use the **Authorize** button above and
it will be attached to every request on this page.

`/health` and `/ready` need no key.

### Rate limiting

Limits are per API key. Every response carries `X-RateLimit-Limit`,
`X-RateLimit-Remaining` and `X-RateLimit-Reset`; a `429` also carries
`Retry-After`.

### Caching

Identical questions are served from cache (`cached: true`). The cache key
includes the embedding model, the chat model and the index version — rebuild
the index and old answers stop being served automatically.
"""

TAGS = [
    {"name": "rag", "description": "Ask questions against the policy index."},
    {"name": "ops", "description": "Liveness and readiness probes. No API key needed."},
]


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(
        title=settings.app_name,
        version=settings.version,
        description=API_DESCRIPTION,
        openapi_tags=TAGS,
        lifespan=lifespan,
        contact={"name": "ShopKart Engineering"},
        license_info={"name": "MIT"},
    )
    # Demo HTML file:// se aayegi -- dev me hi allow karo
    if settings.env == "dev":
        app.add_middleware(CORSMiddleware, allow_origins=["*"],
                           allow_methods=["*"], allow_headers=["*"])

    install(app, METRICS)          # request id + access log + error handler

    @app.get("/metrics", tags=["ops"], summary="Counters and latency percentiles")
    def metrics_endpoint():
        """In-process metrics. No API key needed."""
        return METRICS.snapshot()

    @app.middleware("http")
    async def add_rate_headers(request, call_next):
        """Rate limit headers HAR response par -- client ko pata rahe
        ki kitni requests bachi hain, 429 ka intezaar kiye bina."""
        response = await call_next(request)
        for k, v in getattr(request.state, "rate_headers", {}).items():
            response.headers[k] = v
        return response

    app.include_router(health.router)
    app.include_router(ask.router)
    return app


app = create_app()