from __future__ import annotations

from collections import defaultdict, deque
from contextvars import ContextVar
from datetime import datetime, timezone
import json
import logging
import re
import time
import uuid
from typing import Any
from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware

from app.config import get_settings
from app.redis_client import get_redis
from app.telemetry import PerformanceSpan, telemetry_store

trace_id_var: ContextVar[str] = ContextVar("trace_id", default="-")

_SECRET_PATTERNS = (
    (re.compile(r"\b(sk-[A-Za-z0-9_-]{12,}|nvapi-[A-Za-z0-9_-]{12,}|gsk_[A-Za-z0-9_-]{12,}|AIza[0-9A-Za-z_-]{16,}|hla_[A-Za-z0-9_-]{12,})\b"), "[REDACTED_KEY]"),
    (re.compile(r"(Bearer\s+)[A-Za-z0-9._-]+", re.I), r"\1[REDACTED_TOKEN]"),
    (re.compile(r"((?:api_key|password|secret|token|x-hermes-signature)\s*[=:]\s*)[^\s,;\"']+", re.I), r"\1[REDACTED]"),
)


def redact_sensitive_text(message: str) -> str:
    masked = message
    for pat, repl in _SECRET_PATTERNS:
        masked = pat.sub(repl, masked)
    return masked


class StructuredJsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "ts": datetime.now(timezone.utc).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "trace_id": trace_id_var.get("-"),
            "msg": redact_sensitive_text(record.getMessage()),
        }
        extra_fields = getattr(record, "fields", None)
        if isinstance(extra_fields, dict):
            sanitized: dict[str, Any] = {}
            for k, v in extra_fields.items():
                if any(s in k.lower() for s in ("secret", "password", "api_key", "token", "signature")):
                    sanitized[k] = "[REDACTED]"
                elif isinstance(v, str):
                    sanitized[k] = redact_sensitive_text(v)
                else:
                    sanitized[k] = v
            payload["fields"] = sanitized
        return json.dumps(payload, default=str)


def configure_logging() -> logging.Logger:
    settings = get_settings()
    root = logging.getLogger("ibex")
    if not root.handlers:
        handler = logging.StreamHandler()
        handler.setFormatter(StructuredJsonFormatter())
        root.addHandler(handler)
    root.setLevel(getattr(logging, settings.log_level.upper(), logging.INFO))
    root.propagate = False
    return root


logger = configure_logging()


def log_event(level: str, message: str, **fields: Any) -> None:
    log_fn = getattr(logger, level.lower(), logger.info)
    log_fn(message, extra={"fields": fields})


class MetricsRegistry:
    """Thread/async-safe in-process application metrics with sanitized counters."""

    def __init__(self) -> None:
        self.counters: dict[str, int] = defaultdict(int)
        self.latency_sum_ms: float = 0.0
        self.latency_count: int = 0
        self.started_at: float = time.time()

    def inc(self, name: str, value: int = 1) -> None:
        self.counters[name] += value

    def observe_latency(self, ms: float) -> None:
        self.latency_sum_ms += ms
        self.latency_count += 1

    def snapshot(self) -> dict[str, Any]:
        avg_ms = round(self.latency_sum_ms / self.latency_count, 2) if self.latency_count else 0.0
        return {
            "uptime_seconds": round(time.time() - self.started_at, 1),
            "http_avg_latency_ms": avg_ms,
            "counters": dict(sorted(self.counters.items())),
        }


metrics = MetricsRegistry()

_SENSITIVE_PATH_FRAGMENTS = (
    "/ide/runs",
    "/ide/providers",
    "/ide/agents",
    "/terminal/exec",
    "/ide/ws-token",
)


class _RateLimiter:
    def __init__(self) -> None:
        self._memory_windows: dict[str, deque[float]] = defaultdict(deque)

    async def check(self, key: str, limit: int, window_seconds: int = 60) -> tuple[bool, int]:
        now = time.time()
        try:
            redis = get_redis()
            r_key = f"ibex:rl:{key}:{int(now // window_seconds)}"
            count = await redis.incr(r_key)
            if count == 1:
                await redis.expire(r_key, window_seconds + 2)
            remaining = max(0, limit - int(count))
            return int(count) <= limit, remaining
        except Exception:
            bucket = self._memory_windows[key]
            cutoff = now - window_seconds
            while bucket and bucket[0] < cutoff:
                bucket.popleft()
            if len(bucket) >= limit:
                return False, 0
            bucket.append(now)
            return True, limit - len(bucket)


rate_limiter = _RateLimiter()


class TraceAndRateLimitMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        trace_id = request.headers.get("x-trace-id") or request.headers.get("x-request-id") or uuid.uuid4().hex
        token = trace_id_var.set(trace_id)
        started = time.perf_counter()
        metrics.inc("http_requests_total")

        try:
            settings = get_settings()
            path = request.url.path
            if settings.rate_limit_enabled and path != "/health" and not path.startswith("/health/"):
                caller_key = (
                    request.headers.get("x-hermes-user-id")
                    or (request.client.host if request.client else "unknown")
                )
                is_sensitive = any(frag in path for frag in _SENSITIVE_PATH_FRAGMENTS) and request.method != "GET"
                limit = (
                    settings.rate_limit_sensitive_per_minute
                    if is_sensitive
                    else settings.rate_limit_requests_per_minute
                )
                bucket_key = f"{'sens' if is_sensitive else 'gen'}:{caller_key}"
                allowed, _remaining = await rate_limiter.check(bucket_key, limit=limit, window_seconds=60)
                if not allowed:
                    metrics.inc("http_rate_limited_total")
                    log_event("warning", "Rate limit exceeded", path=path, caller=caller_key)
                    return JSONResponse(
                        status_code=429,
                        headers={"Retry-After": "60", "X-Trace-ID": trace_id},
                        content={
                            "detail": "Rate limit exceeded. Retry later.",
                            "error": {
                                "code": "RATE_LIMIT_EXCEEDED",
                                "message": "Too many requests in 60s window.",
                                "trace_id": trace_id,
                            },
                        },
                    )

            response = await call_next(request)
            elapsed_ms = (time.perf_counter() - started) * 1000.0
            metrics.observe_latency(elapsed_ms)
            metrics.inc(f"http_status_{response.status_code // 100}xx")
            if path != "/health" and not path.startswith("/health/") and not path.startswith("/ide/performance"):
                telemetry_store.record_span(
                    PerformanceSpan(
                        category="backend_http",
                        name=f"{request.method} {path}",
                        duration_ms=elapsed_ms,
                        trace_id=trace_id,
                        status="ok" if response.status_code < 500 else "error",
                        metadata={"status": response.status_code, "method": request.method},
                    )
                )
            response.headers["X-Trace-ID"] = trace_id
            response.headers.setdefault("X-Content-Type-Options", "nosniff")
            response.headers.setdefault("X-Frame-Options", "DENY")
            log_event(
                "info",
                "http_request",
                method=request.method,
                path=path,
                status=response.status_code,
                duration_ms=round(elapsed_ms, 2),
            )
            return response
        finally:
            trace_id_var.reset(token)


def register_exception_handlers(app: FastAPI) -> None:
    settings = get_settings()

    @app.exception_handler(HTTPException)
    async def http_exc_handler(_request: Request, exc: HTTPException) -> JSONResponse:
        trace_id = trace_id_var.get("-")
        detail = exc.detail
        message = detail if isinstance(detail, str) else "Request failed"
        return JSONResponse(
            status_code=exc.status_code,
            headers={**(exc.headers or {}), "X-Trace-ID": trace_id},
            content={
                "detail": detail,
                "error": {
                    "code": f"HTTP_{exc.status_code}",
                    "message": redact_sensitive_text(message),
                    "trace_id": trace_id,
                },
            },
        )

    @app.exception_handler(RequestValidationError)
    async def validation_exc_handler(_request: Request, exc: RequestValidationError) -> JSONResponse:
        trace_id = trace_id_var.get("-")
        return JSONResponse(
            status_code=422,
            headers={"X-Trace-ID": trace_id},
            content={
                "detail": exc.errors(),
                "error": {
                    "code": "VALIDATION_ERROR",
                    "message": "Request validation failed",
                    "trace_id": trace_id,
                },
            },
        )

    @app.exception_handler(Exception)
    async def unhandled_exc_handler(request: Request, exc: Exception) -> JSONResponse:
        trace_id = trace_id_var.get("-")
        metrics.inc("http_unhandled_errors_total")
        log_event("error", "Unhandled exception", path=request.url.path, exc_type=type(exc).__name__, detail=str(exc))
        safe_msg = "Internal server error" if settings.is_production else redact_sensitive_text(str(exc))
        return JSONResponse(
            status_code=500,
            headers={"X-Trace-ID": trace_id},
            content={
                "detail": safe_msg,
                "error": {
                    "code": "INTERNAL_ERROR",
                    "message": safe_msg,
                    "trace_id": trace_id,
                },
            },
        )
