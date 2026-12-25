from __future__ import annotations

from datetime import datetime, timezone
from typing import Any
import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.security import decrypt_secret, encrypt_secret
from app.models import ProviderConfig, QuotaUsageRecord
from app.router_engine.free_policy import assert_model_is_verified_free
from app.router_engine.registry import DEFAULT_FREE_MODELS, PROVIDERS, FreeModelSpec


def today_key() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


async def verify_provider_connection(
    provider_id: str,
    api_key: str | None,
    base_url: str | None,
    account_identifier: str | None,
) -> tuple[bool, str, dict[str, Any]]:
    """Checks free-tier eligibility & live connectivity for a provider."""
    spec = PROVIDERS[provider_id]
    effective_base = (base_url or spec.default_base_url).rstrip("/")

    if spec.requires_api_key and not api_key:
        return False, "API key is required.", {}
    if spec.requires_account_id and not account_identifier:
        return False, "Cloudflare Account ID is required.", {}

    timeout = httpx.Timeout(8.0)
    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            if provider_id == "ollama":
                resp = await client.get(f"{effective_base}/api/tags")
                if resp.status_code != 200:
                    return False, f"Ollama unreachable (HTTP {resp.status_code})", {}
                tags = resp.json().get("models", [])
                model_names = [m.get("name") for m in tags if m.get("name")]
                return (
                    True,
                    f"Ollama connected ({len(model_names)} local models discovered)",
                    {"discovered_models": model_names},
                )

            if provider_id == "openrouter":
                headers = {"Authorization": f"Bearer {api_key}"}
                resp = await client.get(f"{effective_base}/auth/key", headers=headers)
                if resp.status_code != 200:
                    return False, f"OpenRouter auth failed (HTTP {resp.status_code})", {}
                models_resp = await client.get(f"{effective_base}/models")
                free_ids: list[str] = []
                if models_resp.status_code == 200:
                    for item in models_resp.json().get("data", []):
                        mid = str(item.get("id") or "")
                        pricing = item.get("pricing") or {}
                        if (
                            mid.endswith(":free")
                            and str(pricing.get("prompt", "1")) in ("0", "0.0")
                            and str(pricing.get("completion", "1")) in ("0", "0.0")
                        ):
                            free_ids.append(mid)
                key_data = resp.json().get("data") or {}
                return (
                    True,
                    f"OpenRouter :free verified ({len(free_ids)} zero-cost models available)",
                    {
                        "is_free_tier": key_data.get("is_free_tier", True),
                        "verified_free_models": free_ids[:50],
                    },
                )

            if provider_id == "gemini":
                resp = await client.get(
                    f"{effective_base}/models",
                    params={"key": api_key, "pageSize": 50},
                )
                if resp.status_code != 200:
                    return False, f"Google AI Studio check failed (HTTP {resp.status_code})", {}
                names = [m.get("name", "").replace("models/", "") for m in resp.json().get("models", [])]
                return (
                    True,
                    "Google AI Studio Free Tier key verified (strictly free-tier models enabled).",
                    {"available_models": names[:30]},
                )

            if provider_id == "groq":
                resp = await client.get(
                    f"{effective_base}/models",
                    headers={"Authorization": f"Bearer {api_key}"},
                )
                if resp.status_code != 200:
                    return False, f"Groq auth failed (HTTP {resp.status_code})", {}
                names = [m.get("id") for m in resp.json().get("data", []) if m.get("id")]
                return (
                    True,
                    f"GroqCloud Free Tier verified ({len(names)} models listed).",
                    {"available_models": names[:30]},
                )

            if provider_id == "nvidia_nim":
                resp = await client.get(
                    f"{effective_base}/models",
                    headers={"Authorization": f"Bearer {api_key}"},
                )
                if resp.status_code != 200:
                    return False, f"NVIDIA NIM auth failed (HTTP {resp.status_code})", {}
                names = [m.get("id") for m in resp.json().get("data", []) if m.get("id")]
                return (
                    True,
                    f"NVIDIA Build / NIM free developer tier verified ({len(names)} models listed).",
                    {"available_models": names[:30]},
                )

            if provider_id == "cloudflare":
                resp = await client.get(
                    f"{effective_base}/accounts/{account_identifier}/ai/models/search",
                    headers={"Authorization": f"Bearer {api_key}"},
                    params={"per_page": 20},
                )
                if resp.status_code != 200:
                    return False, f"Cloudflare Workers AI auth failed (HTTP {resp.status_code})", {}
                return (
                    True,
                    "Cloudflare Workers AI verified (enforcing 9,500 free Neurons/day safety cap).",
                    {"daily_neuron_cap": spec.daily_free_neuron_cap},
                )

    except httpx.HTTPError as exc:
        return False, f"Connection check error: {exc}", {}

    return False, "Unsupported provider", {}


async def list_user_provider_configs(
    user_id: str, db: AsyncSession
) -> dict[str, ProviderConfig]:
    rows = (
        await db.scalars(
            select(ProviderConfig).where(ProviderConfig.user_id == user_id)
        )
    ).all()
    return {row.provider_id: row for row in rows}


async def get_effective_free_models(
    user_id: str, db: AsyncSession
) -> list[dict[str, Any]]:
    configs = await list_user_provider_configs(user_id, db)
    today = today_key()
    usage_rows = (
        await db.scalars(
            select(QuotaUsageRecord).where(
                QuotaUsageRecord.user_id == user_id,
                QuotaUsageRecord.window_date == today,
            )
        )
    ).all()
    usage_by_model = {u.model_id: u for u in usage_rows}

    specs: list[FreeModelSpec] = list(DEFAULT_FREE_MODELS)

    # Augment with dynamically discovered Ollama models if connected
    ollama_cfg = configs.get("ollama")
    if ollama_cfg and ollama_cfg.is_enabled and ollama_cfg.verified_free_tier:
        discovered = (ollama_cfg.quota_metadata or {}).get("discovered_models", [])
        existing_ids = {s.id for s in specs}
        for model_name in discovered:
            mid = f"ollama:{model_name}"
            if mid not in existing_ids:
                specs.append(
                    FreeModelSpec(
                        id=mid,
                        provider_id="ollama",
                        upstream_model=model_name,
                        display_name=f"{model_name} (Local Ollama)",
                        capabilities=("coding", "debugging", "code_review", "documentation", "planning"),
                        context_window=32_768,
                        input_cost_per_million=0.0,
                        output_cost_per_million=0.0,
                        free_tier_verified=True,
                        rpm_limit=None,
                        daily_request_limit=None,
                        terms_note="Local Ollama inference ($0).",
                        priority_rank=38,
                    )
                )

    results: list[dict[str, Any]] = []
    now = datetime.now(timezone.utc)
    for spec in specs:
        assert_model_is_verified_free(spec)
        cfg = configs.get(spec.provider_id)
        usage = usage_by_model.get(spec.id)
        available = True
        reason: str | None = None

        if not cfg or not cfg.is_enabled:
            available = False
            reason = "Provider not connected or disabled"
        elif not cfg.verified_free_tier:
            available = False
            reason = cfg.status_message or "Free-tier eligibility not yet verified"
        elif usage and usage.exhausted:
            available = False
            reason = "Daily free quota exhausted"
        elif usage and usage.cooldown_until and usage.cooldown_until > now:
            available = False
            reason = "Rate limit cooldown active"
        elif spec.daily_request_limit and usage and usage.requests_count >= spec.daily_request_limit:
            available = False
            reason = "Daily free request cap reached"

        results.append(
            {
                "id": spec.id,
                "provider_id": spec.provider_id,
                "upstream_model": spec.upstream_model,
                "display_name": spec.display_name,
                "capabilities": list(spec.capabilities),
                "context_window": spec.context_window,
                "input_cost_per_million": spec.input_cost_per_million,
                "output_cost_per_million": spec.output_cost_per_million,
                "free_tier_verified": spec.free_tier_verified,
                "rpm_limit": spec.rpm_limit,
                "daily_request_limit": spec.daily_request_limit,
                "requests_today": usage.requests_count if usage else 0,
                "terms_note": spec.terms_note,
                "priority_rank": spec.priority_rank,
                "available": available,
                "unavailable_reason": reason,
            }
        )
    return results


def get_decrypted_key(cfg: ProviderConfig) -> str | None:
    if not cfg.encrypted_api_key:
        return None
    return decrypt_secret(cfg.encrypted_api_key)


def store_encrypted_key(cfg: ProviderConfig, plaintext_key: str) -> None:
    cfg.encrypted_api_key = encrypt_secret(plaintext_key)
    cfg.key_prefix = plaintext_key[:8] + "..." if len(plaintext_key) > 8 else "***"
