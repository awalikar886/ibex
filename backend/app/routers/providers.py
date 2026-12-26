from __future__ import annotations

from datetime import datetime, timezone
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.security import AuthenticatedCaller, require_caller
from app.db import get_db
from app.models import ProviderConfig, QuotaUsageRecord
from app.router_engine.registry import PROVIDERS
from app.schemas.ide import ProviderOut, ProviderUpsertIn
from app.services.provider_service import (
    list_user_provider_configs,
    store_encrypted_key,
    today_key,
    verify_provider_connection,
)
from app.services.tenancy import authorize_mutation

router = APIRouter(prefix="/ide/providers", tags=["providers"])


@router.get("", response_model=list[ProviderOut])
async def list_providers(
    caller: AuthenticatedCaller = Depends(require_caller),
    db: AsyncSession = Depends(get_db),
) -> list[ProviderOut]:
    configs = await list_user_provider_configs(caller.user_id, db)
    today = today_key()
    usage_rows = (
        await db.scalars(
            select(QuotaUsageRecord).where(
                QuotaUsageRecord.user_id == caller.user_id,
                QuotaUsageRecord.window_date == today,
            )
        )
    ).all()

    requests_by_provider: dict[str, int] = {}
    tokens_by_provider: dict[str, int] = {}
    for row in usage_rows:
        requests_by_provider[row.provider_id] = requests_by_provider.get(row.provider_id, 0) + row.requests_count
        tokens_by_provider[row.provider_id] = (
            tokens_by_provider.get(row.provider_id, 0)
            + row.prompt_tokens
            + row.completion_tokens
        )

    out: list[ProviderOut] = []
    for pid, spec in PROVIDERS.items():
        cfg = configs.get(pid)
        quota_meta = dict(cfg.quota_metadata or {}) if cfg else {}
        quota_meta.update(
            {
                "requests_today": requests_by_provider.get(pid, 0),
                "tokens_today": tokens_by_provider.get(pid, 0),
                "daily_free_request_cap": spec.daily_free_request_cap,
                "daily_free_neuron_cap": spec.daily_free_neuron_cap,
                "free_tier_terms": spec.free_tier_terms,
                "docs_url": spec.docs_url,
                "requires_api_key": spec.requires_api_key,
                "requires_account_id": spec.requires_account_id,
            }
        )
        out.append(
            ProviderOut(
                provider_id=pid,
                display_name=spec.display_name,
                has_key=bool(cfg and cfg.encrypted_api_key),
                key_prefix=cfg.key_prefix if cfg else None,
                base_url=(cfg.base_url if cfg and cfg.base_url else spec.default_base_url),
                account_identifier=cfg.account_identifier if cfg else None,
                is_enabled=cfg.is_enabled if cfg else False,
                verified_free_tier=cfg.verified_free_tier if cfg else False,
                status_message=cfg.status_message if cfg else "Not configured",
                quota_metadata=quota_meta,
                last_checked_at=cfg.last_checked_at if cfg else None,
            )
        )
    return out


@router.put("", response_model=ProviderOut)
async def upsert_provider(
    body: ProviderUpsertIn,
    caller: AuthenticatedCaller = Depends(require_caller),
    db: AsyncSession = Depends(get_db),
) -> ProviderOut:
    await authorize_mutation(caller, db)
    spec = PROVIDERS.get(body.provider_id)
    if not spec:
        raise HTTPException(status_code=400, detail="Unsupported provider")

    cfg = await db.scalar(
        select(ProviderConfig).where(
            ProviderConfig.user_id == caller.user_id,
            ProviderConfig.provider_id == body.provider_id,
        )
    )
    if not cfg:
        cfg = ProviderConfig(
            user_id=caller.user_id,
            provider_id=body.provider_id,
        )
        db.add(cfg)

    if body.api_key is not None and body.api_key.strip():
        store_encrypted_key(cfg, body.api_key.strip())
    if body.base_url is not None:
        cfg.base_url = body.base_url.strip() or spec.default_base_url
    elif not cfg.base_url:
        cfg.base_url = spec.default_base_url
    if body.account_identifier is not None:
        cfg.account_identifier = body.account_identifier.strip() or None

    cfg.is_enabled = body.is_enabled

    plain_key: str | None = body.api_key.strip() if body.api_key else None
    if not plain_key and cfg.encrypted_api_key:
        from app.services.provider_service import get_decrypted_key
        plain_key = get_decrypted_key(cfg)

    if cfg.is_enabled:
        verified, message, metadata = await verify_provider_connection(
            body.provider_id,
            plain_key,
            cfg.base_url,
            cfg.account_identifier,
        )
        cfg.verified_free_tier = verified
        cfg.status_message = message
        cfg.quota_metadata = metadata
    else:
        cfg.status_message = "Disabled by user"

    cfg.last_checked_at = datetime.now(timezone.utc)
    await db.commit()
    await db.refresh(cfg)

    return ProviderOut(
        provider_id=cfg.provider_id,
        display_name=spec.display_name,
        has_key=bool(cfg.encrypted_api_key),
        key_prefix=cfg.key_prefix,
        base_url=cfg.base_url,
        account_identifier=cfg.account_identifier,
        is_enabled=cfg.is_enabled,
        verified_free_tier=cfg.verified_free_tier,
        status_message=cfg.status_message,
        quota_metadata=cfg.quota_metadata or {},
        last_checked_at=cfg.last_checked_at,
    )


@router.delete("/{provider_id}")
async def delete_provider(
    provider_id: str,
    caller: AuthenticatedCaller = Depends(require_caller),
    db: AsyncSession = Depends(get_db),
) -> dict[str, str]:
    await authorize_mutation(caller, db)
    cfg = await db.scalar(
        select(ProviderConfig).where(
            ProviderConfig.user_id == caller.user_id,
            ProviderConfig.provider_id == provider_id,
        )
    )
    if not cfg:
        raise HTTPException(status_code=404, detail="Provider configuration not found")
    await db.delete(cfg)
    await db.commit()
    return {"status": "deleted", "provider_id": provider_id}
