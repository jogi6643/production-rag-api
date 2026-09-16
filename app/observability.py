"""
Structured logging, request IDs, error handling, aur metrics.

Teen cheezein jo production me har request ke liye chahiye:
  1. REQUEST ID  -- ek request ko poore system me trace karne ke liye
  2. JSON LOGS   -- taaki machine unhe search kar sake, insaan nahi
  3. METRICS     -- kitni requests, kitni fail, kitni der lagi
"""

from __future__ import annotations

import json
import logging
import sys
import time
import traceback
import uuid
from collections import Counter, deque
from contextvars import ContextVar

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

# Har request ka apna id. ContextVar async me bhi sahi rehti hai --
# ek request ka id doosri request me leak nahi hota.
request_id_ctx: ContextVar[str] = ContextVar("request_id", default="-")


# ==========================================================
# 1. JSON LOGGING
# ==========================================================
class JsonFormatter(logging.Formatter):
    """Har log line ek JSON object. Grep ki jagah query."""

    def format(self, record: logging.LogRecord) -> str:
        payload = {
            "ts": time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(record.created)),
            "level": record.levelname,
            "logger": record.name,
            "msg": record.getMessage(),
            "request_id": request_id_ctx.get(),
        }
        # log.info("...", extra={"fields": {...}}) se aaye extra fields
        payload.update(getattr(record, "fields", {}))
        if record.exc_info:
            payload["exc"] = "".join(traceback.format_exception(*record.exc_info))
        return json.dumps(payload)


class TextFormatter(logging.Formatter):
    """Dev ke liye -- aankhon se padhne layak."""

    def format(self, record: logging.LogRecord) -> str:
        fields = getattr(record, "fields", {})
        extra = "  ".join(f"{k}={v}" for k, v in fields.items())
        rid = request_id_ctx.get()
        rid_s = f" [{rid[:8]}]" if rid != "-" else ""
        return (f"{time.strftime('%H:%M:%S')} {record.levelname:<8}"
                f"{rid_s} {record.getMessage()}  {extra}").rstrip()


def setup_logging(level: str = "INFO", json_logs: bool = False) -> None:
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter() if json_logs else TextFormatter())

    root = logging.getLogger()
    root.handlers.clear()
    root.addHandler(handler)
    root.setLevel(level.upper())

    # uvicorn ke apne access logs band -- humara wala zyada batata hai
    logging.getLogger("uvicorn.access").disabled = True

    # libraries ka shor kam karo -- apne logs dikhne chahiye, unka nahi
    for noisy in ("httpx", "httpx2", "httpcore", "openai", "chromadb", "urllib3"):
        logging.getLogger(noisy).setLevel(logging.WARNING)


def get_logger(name: str) -> logging.Logger:
    return logging.getLogger(name)


def log_fields(**fields):
    """log.info("msg", extra=log_fields(a=1)) -- chhota helper."""
    return {"fields": fields}


# ==========================================================
# 3. METRICS
# ==========================================================
class Metrics:
    """In-process counters. Chhote deployments ke liye kaafi;
    bade ke liye Prometheus client use karo."""

    def __init__(self, keep_latencies: int = 1000):
        self.counters: Counter = Counter()
        self.latencies: deque[float] = deque(maxlen=keep_latencies)
        self.started_at = time.time()

    def inc(self, name: str, n: int = 1) -> None:
        self.counters[name] += n

    def observe_latency(self, ms: float) -> None:
        self.latencies.append(ms)

    def snapshot(self) -> dict:
        lat = sorted(self.latencies)
        def pct(p: float) -> float:
            if not lat:
                return 0.0
            return round(lat[min(int(len(lat) * p), len(lat) - 1)], 1)

        total = self.counters.get("requests_total", 0)
        errors = sum(v for k, v in self.counters.items() if k.startswith("status_5"))
        return {
            "uptime_s": int(time.time() - self.started_at),
            "counters": dict(sorted(self.counters.items())),
            "latency_ms": {"p50": pct(0.50), "p95": pct(0.95), "p99": pct(0.99),
                           "max": round(max(lat), 1) if lat else 0.0,
                           "samples": len(lat)},
            "error_rate": round(errors / total, 4) if total else 0.0,
        }


# ==========================================================
# 2. MIDDLEWARE + ERROR HANDLERS
# ==========================================================
def install(app: FastAPI, metrics: Metrics) -> None:
    log = get_logger("api")

    @app.middleware("http")
    async def observability(request: Request, call_next):
        # client ka bheja hua id lo, warna naya banao
        rid = request.headers.get("X-Request-ID") or uuid.uuid4().hex
        token = request_id_ctx.set(rid)
        t0 = time.perf_counter()

        try:
            response = await call_next(request)
            status = response.status_code
        except Exception:
            # Ye sirf tab chalta hai jab koi handler ne na pakda ho
            status = 500
            raise
        finally:
            ms = (time.perf_counter() - t0) * 1000
            path = request.scope.get("route").path if request.scope.get("route") \
                else request.url.path

            if not path.startswith(("/health", "/ready", "/metrics", "/docs",
                                    "/openapi", "/redoc")):
                metrics.inc("requests_total")
                metrics.inc(f"status_{status}")
                metrics.inc(f"path_{path}")
                metrics.observe_latency(ms)

            log.info(
                f"{request.method} {path} {status}",
                extra=log_fields(method=request.method, path=path, status=status,
                                 ms=round(ms, 1),
                                 client=getattr(request.state, "client_name", "-")),
            )
            request_id_ctx.reset(token)

        response.headers["X-Request-ID"] = rid
        return response

    @app.exception_handler(Exception)
    async def unhandled(request: Request, exc: Exception):
        """Aakhri jaal. Traceback LOG me jaata hai, client ko NAHI."""
        rid = request_id_ctx.get()
        log.exception("unhandled exception",
                      extra=log_fields(path=request.url.path, error=type(exc).__name__))
        metrics.inc("unhandled_exceptions")
        return JSONResponse(
            status_code=500,
            content={"detail": {
                "error": "internal_error",
                "message": "Something went wrong on our side.",
                "request_id": rid,          # <- support ko yahi chahiye
            }},
            headers={"X-Request-ID": rid},
        )