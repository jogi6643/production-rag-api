"""Ops endpoints."""

import time
from fastapi import APIRouter, Depends, Request
from app.config import Settings, get_settings
from app.schemas import HealthResponse, ReadyResponse

router = APIRouter(tags=["ops"])
STARTED_AT = time.time()


@router.get(
    "/health",
    response_model=HealthResponse,
    summary="Liveness probe",
    description=("Is the process alive? No external calls, always fast. "
                 "No API key needed — load balancers do not have one."),
)
def health(settings: Settings = Depends(get_settings)) -> HealthResponse:
    """Liveness — koi external call NAHI."""
    return HealthResponse(status="ok", uptime_s=int(time.time() - STARTED_AT),
                          version=settings.version, env=settings.env)


@router.get(
    "/ready",
    response_model=ReadyResponse,
    summary="Readiness probe",
    description=("Can this instance serve traffic? Reports the index, the embedding "
                 "model it was built with, the valid `section` names, and the cache. "
                 "No API key needed."),
)
def ready(request: Request,
          settings: Settings = Depends(get_settings)) -> ReadyResponse:
    """Readiness — aur ye bhi batata hai ki index kis model se bana hai."""
    retriever = getattr(request.app.state, "retriever", None)
    ok = bool(retriever and retriever.ready)
    checks = {
        "retriever": "ok" if ok else "not_loaded",
        "collection": settings.collection,
        "embed_model": getattr(retriever, "embed_model", "unknown") if ok else "unknown",
        "documents": str(retriever.count()) if ok else "0",
        "sections": ", ".join(retriever.sections()) if ok else "",
        "cache": (f"{cache.name}:{'up' if cache.ping() else 'down'}"
                  if (cache := getattr(request.app.state, "cache", None)) else "off"),
    }
    return ReadyResponse(ready=ok, checks=checks)