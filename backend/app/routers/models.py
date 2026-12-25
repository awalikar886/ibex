from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.security import AuthenticatedCaller, require_caller
from app.db import get_db
from app.models import ProviderHealthMetric
from app.schemas.ide import FreeModelOut
from app.services.provider_service import get_effective_free_models

router = APIRouter(prefix="/ide/models", tags=["models"])


@router.get("", response_model=list[FreeModelOut])
async def list_free_models(
    capability: str | None = Query(default=None),
    only_available: bool = Query(default=False),
    caller: AuthenticatedCaller = Depends(require_caller),
    db: AsyncSession = Depends(get_db),
) -> list[FreeModelOut]:
    models = await get_effective_free_models(caller.user_id, db)
    filtered = []
    for m in models:
        if capability and capability not in m["capabilities"]:
            continue
        if only_available and not m["available"]:
            continue
        filtered.append(
            FreeModelOut(
                id=m["id"],
                provider_id=m["provider_id"],
                display_name=m["display_name"],
                capabilities=m["capabilities"],
                context_window=m["context_window"],
                input_cost_per_million=m["input_cost_per_million"],
                output_cost_per_million=m["output_cost_per_million"],
                free_tier_verified=m["free_tier_verified"],
                rpm_limit=m["rpm_limit"],
                daily_request_limit=m["daily_request_limit"],
                terms_note=m["terms_note"],
                available=m["available"],
                unavailable_reason=m["unavailable_reason"],
            )
        )
    return filtered


@router.get("/health")
async def get_model_health(
    caller: AuthenticatedCaller = Depends(require_caller),
    db: AsyncSession = Depends(get_db),
) -> list[dict]:
    rows = (
        await db.scalars(
            select(ProviderHealthMetric).where(ProviderHealthMetric.user_id == caller.user_id)
        )
    ).all()
    return [
        {
            "provider_id": r.provider_id,
            "model_id": r.model_id,
            "success_count": r.success_count,
            "failure_count": r.failure_count,
            "rate_limit_count": r.rate_limit_count,
            "permanent_error_count": r.permanent_error_count,
            "latency_ema_ms": round(r.latency_ema_ms or 0.0, 1),
            "circuit_state": r.circuit_state,
            "circuit_open_until": r.circuit_open_until.isoformat() if r.circuit_open_until else None,
            "last_error_class": r.last_error_class,
            "last_error_message": r.last_error_message,
        }
        for r in rows
    ]
