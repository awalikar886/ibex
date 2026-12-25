from __future__ import annotations

from fastapi import APIRouter, HTTPException
from sqlalchemy import text

from app.config import get_settings
from app.db import get_engine
from app.observability import metrics
from app.redis_client import get_redis

router = APIRouter(tags=["health"])


@router.get("/health")
async def health() -> dict[str, str]:
    settings = get_settings()
    return {
        "status": "ok",
        "service": "hermes-ide-backend",
        "env": settings.app_env,
        "worker_id": settings.worker_id,
    }


@router.get("/health/ready")
async def readiness() -> dict[str, object]:
    db_ok = False
    redis_ok = False
    try:
        engine = get_engine()
        async with engine.connect() as conn:
            await conn.execute(text("SELECT 1"))
        db_ok = True
    except Exception:
        db_ok = False

    try:
        redis = get_redis()
        redis_ok = bool(await redis.ping())
    except Exception:
        redis_ok = False

    status_val = "ready" if (db_ok and redis_ok) else ("degraded" if db_ok else "unavailable")
    payload = {"status": status_val, "database": db_ok, "redis": redis_ok}
    if not db_ok:
        raise HTTPException(status_code=503, detail=payload)
    return payload


@router.get("/metrics")
async def get_metrics() -> dict[str, object]:
    return metrics.snapshot()
