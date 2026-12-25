from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
import time
from typing import Any
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import get_session_factory
from app.models import ProviderConfig, ProviderHealthMetric, QuotaUsageRecord
from app.router_engine.free_policy import (
    FreePolicyViolationError,
    FreeQuotaExhaustedError,
    assert_model_is_verified_free,
)
from app.router_engine.providers import (
    ProviderPermanentError,
    ProviderRateLimitError,
    ProviderTransientError,
    invoke_free_provider,
)
from app.router_engine.registry import DEFAULT_FREE_MODELS, PROVIDERS, FreeModelSpec
from app.services.provider_service import get_decrypted_key, today_key
from hermes.types import Capability, LLMResponse


def _build_candidate_specs(
    configs: dict[str, ProviderConfig],
) -> list[FreeModelSpec]:
    specs = list(DEFAULT_FREE_MODELS)
    existing = {s.id for s in specs}

    ollama_cfg = configs.get("ollama")
    if ollama_cfg and ollama_cfg.is_enabled and ollama_cfg.verified_free_tier:
        for model_name in (ollama_cfg.quota_metadata or {}).get("discovered_models", []):
            mid = f"ollama:{model_name}"
            if mid not in existing:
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

    openrouter_cfg = configs.get("openrouter")
    if openrouter_cfg and openrouter_cfg.is_enabled and openrouter_cfg.verified_free_tier:
        for model_name in (openrouter_cfg.quota_metadata or {}).get("verified_free_models", []):
            if not str(model_name).endswith(":free"):
                continue
            mid = f"openrouter:{model_name}"
            if mid not in existing:
                specs.append(
                    FreeModelSpec(
                        id=mid,
                        provider_id="openrouter",
                        upstream_model=model_name,
                        display_name=f"{model_name}",
                        capabilities=("reasoning", "planning", "coding", "debugging", "code_review", "documentation", "tool_calling"),
                        context_window=64_000,
                        input_cost_per_million=0.0,
                        output_cost_per_million=0.0,
                        free_tier_verified=True,
                        rpm_limit=20,
                        daily_request_limit=200,
                        terms_note="OpenRouter :free endpoint ($0 prompt/completion).",
                        priority_rank=30,
                    )
                )
    return specs


def score_model_suitability(
    spec: FreeModelSpec,
    *,
    capability: Capability,
    needs_tools: bool,
    health: ProviderHealthMetric | None = None,
    usage: QuotaUsageRecord | None = None,
) -> float:
    """Algorithm 3: Weighted suitability score combining capability, context, tool support, latency, reliability, and quota."""
    base_rank_score = max(0.0, 1.0 - (spec.priority_rank / 200.0))
    cap_score = 1.0 if capability in spec.capabilities else 0.0
    tool_score = 1.0 if (not needs_tools or "tool_calling" in spec.capabilities) else 0.0
    context_score = min(1.0, spec.context_window / 128_000.0)

    if health and (health.success_count + health.failure_count) > 0:
        total = health.success_count + health.failure_count
        reliability = health.success_count / total
        latency_score = 1.0 - min(1.0, (health.latency_ema_ms or 0.0) / 15_000.0)
    else:
        reliability = 0.9
        latency_score = 0.8

    if usage and spec.daily_request_limit:
        quota_headroom = max(0.0, 1.0 - (usage.requests_count / max(1, spec.daily_request_limit)))
    else:
        quota_headroom = 1.0

    # Strict tool capability bonus guarantees native tool callers lead when tools are requested
    tool_gate = 2.0 if (needs_tools and "tool_calling" in spec.capabilities) else (1.0 if not needs_tools else 0.0)
    return (
        tool_gate
        + 0.30 * cap_score
        + 0.25 * base_rank_score
        + 0.15 * reliability
        + 0.12 * context_score
        + 0.10 * latency_score
        + 0.08 * quota_headroom
        + 0.10 * tool_score
    )


def select_ordered_free_candidates(
    *,
    specs: list[FreeModelSpec],
    configs: dict[str, ProviderConfig],
    usage_by_model: dict[str, QuotaUsageRecord],
    capability: Capability,
    needs_tools: bool,
    routing_mode: str,
    manual_model_id: str | None,
    health_by_model: dict[str, ProviderHealthMetric] | None = None,
) -> list[FreeModelSpec]:
    now = datetime.now(timezone.utc)
    eligible: list[FreeModelSpec] = []

    if routing_mode == "manual" and manual_model_id:
        match = next((s for s in specs if s.id == manual_model_id), None)
        if not match:
            raise FreePolicyViolationError(
                f"Selected model '{manual_model_id}' is not in the verified free model registry."
            )
        assert_model_is_verified_free(match)
        cfg = configs.get(match.provider_id)
        if not cfg or not cfg.is_enabled or not cfg.verified_free_tier:
            raise FreeQuotaExhaustedError(
                f"Selected free model '{match.display_name}' provider is not connected or verified."
            )
        usage = usage_by_model.get(match.id)
        if usage and (usage.exhausted or (usage.cooldown_until and usage.cooldown_until > now)):
            raise FreeQuotaExhaustedError(
                f"Selected free model '{match.display_name}' has exhausted its free quota or is in cooldown."
            )
        return [match]

    for spec in specs:
        assert_model_is_verified_free(spec)
        cfg = configs.get(spec.provider_id)
        if not cfg or not cfg.is_enabled or not cfg.verified_free_tier:
            continue
        usage = usage_by_model.get(spec.id)
        if usage:
            if usage.exhausted:
                continue
            if usage.cooldown_until and usage.cooldown_until > now:
                continue
            if spec.daily_request_limit and usage.requests_count >= spec.daily_request_limit:
                continue
        health = (health_by_model or {}).get(spec.id)
        if health and health.circuit_state == "open" and health.circuit_open_until:
            open_until = health.circuit_open_until
            if open_until.tzinfo is None:
                open_until = open_until.replace(tzinfo=timezone.utc)
            if open_until > now:
                continue
        if capability not in spec.capabilities:
            continue
        eligible.append(spec)

    # Sort highest suitability score first (preserves priority_rank & native tool preference)
    eligible.sort(
        key=lambda s: score_model_suitability(
            s,
            capability=capability,
            needs_tools=needs_tools,
            health=(health_by_model or {}).get(s.id),
            usage=usage_by_model.get(s.id),
        ),
        reverse=True,
    )
    return eligible


async def _record_usage(
    db: AsyncSession,
    *,
    user_id: str,
    spec: FreeModelSpec,
    prompt_tokens: int,
    completion_tokens: int,
    mark_cooldown_seconds: int | None = None,
    mark_exhausted: bool = False,
) -> None:
    day = today_key()
    row = await db.scalar(
        select(QuotaUsageRecord).where(
            QuotaUsageRecord.user_id == user_id,
            QuotaUsageRecord.provider_id == spec.provider_id,
            QuotaUsageRecord.model_id == spec.id,
            QuotaUsageRecord.window_date == day,
        )
    )
    if not row:
        row = QuotaUsageRecord(
            user_id=user_id,
            provider_id=spec.provider_id,
            model_id=spec.id,
            window_date=day,
            requests_count=0,
            prompt_tokens=0,
            completion_tokens=0,
            exhausted=False,
        )
        db.add(row)

    if mark_cooldown_seconds:
        row.cooldown_until = datetime.now(timezone.utc) + timedelta(seconds=mark_cooldown_seconds)
    if mark_exhausted:
        row.exhausted = True
    if not mark_cooldown_seconds and not mark_exhausted:
        row.requests_count = (row.requests_count or 0) + 1
        row.prompt_tokens = (row.prompt_tokens or 0) + (prompt_tokens or 0)
        row.completion_tokens = (row.completion_tokens or 0) + (completion_tokens or 0)
        if spec.daily_request_limit and row.requests_count >= spec.daily_request_limit:
            row.exhausted = True

    await db.commit()


async def _record_health(
    db: AsyncSession,
    *,
    user_id: str,
    spec: FreeModelSpec,
    success: bool,
    latency_ms: float = 0.0,
    error_class: str | None = None,
    error_message: str | None = None,
) -> ProviderHealthMetric:
    metric = await db.scalar(
        select(ProviderHealthMetric).where(
            ProviderHealthMetric.user_id == user_id,
            ProviderHealthMetric.provider_id == spec.provider_id,
            ProviderHealthMetric.model_id == spec.id,
        )
    )
    if not metric:
        metric = ProviderHealthMetric(
            user_id=user_id,
            provider_id=spec.provider_id,
            model_id=spec.id,
            success_count=0,
            failure_count=0,
            rate_limit_count=0,
            permanent_error_count=0,
            latency_ema_ms=0.0,
            circuit_state="closed",
        )
        db.add(metric)

    now = datetime.now(timezone.utc)
    if success:
        metric.success_count = (metric.success_count or 0) + 1
        prev_ema = metric.latency_ema_ms or latency_ms
        metric.latency_ema_ms = prev_ema * 0.7 + latency_ms * 0.3
        metric.circuit_state = "closed"
        metric.circuit_open_until = None
        metric.last_error_class = None
        metric.last_error_message = None
    else:
        metric.failure_count = (metric.failure_count or 0) + 1
        metric.last_error_class = error_class
        metric.last_error_message = (error_message or "")[:480]
        if error_class == "rate_limit":
            metric.rate_limit_count = (metric.rate_limit_count or 0) + 1
        elif error_class == "permanent":
            metric.permanent_error_count = (metric.permanent_error_count or 0) + 1
            metric.circuit_state = "open"
            metric.circuit_open_until = now + timedelta(minutes=10)
        elif metric.failure_count >= 3 and metric.failure_count > (metric.success_count or 0):
            metric.circuit_state = "open"
            metric.circuit_open_until = now + timedelta(seconds=90)

    await db.commit()
    return metric


class BackendRouterClient:
    """Automatic free-only Model Router implementing Hermes LLMClientProtocol."""

    def __init__(
        self,
        *,
        user_id: str,
        routing_mode: str = "auto",
        manual_model_id: str | None = None,
    ) -> None:
        self.user_id = user_id
        self.routing_mode = routing_mode
        self.manual_model_id = manual_model_id

    async def complete(
        self,
        *,
        capability: Capability,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        temperature: float = 0.2,
    ) -> LLMResponse:
        factory = get_session_factory()
        async with factory() as db:
            cfg_rows = (
                await db.scalars(
                    select(ProviderConfig).where(ProviderConfig.user_id == self.user_id)
                )
            ).all()
            configs = {r.provider_id: r for r in cfg_rows}

            day = today_key()
            usage_rows = (
                await db.scalars(
                    select(QuotaUsageRecord).where(
                        QuotaUsageRecord.user_id == self.user_id,
                        QuotaUsageRecord.window_date == day,
                    )
                )
            ).all()
            usage_by_model = {u.model_id: u for u in usage_rows}

            health_rows = (
                await db.scalars(
                    select(ProviderHealthMetric).where(ProviderHealthMetric.user_id == self.user_id)
                )
            ).all()
            health_by_model = {h.model_id: h for h in health_rows}

            specs = _build_candidate_specs(configs)
            candidates = select_ordered_free_candidates(
                specs=specs,
                configs=configs,
                usage_by_model=usage_by_model,
                capability=capability,
                needs_tools=bool(tools),
                routing_mode=self.routing_mode,
                manual_model_id=self.manual_model_id,
                health_by_model=health_by_model,
            )

            if not candidates:
                raise FreeQuotaExhaustedError(
                    "No eligible verified free AI models available. Connect a free-tier provider (Google AI Studio, Groq, NVIDIA NIM, OpenRouter :free, Cloudflare, or local Ollama) in Agents & API settings."
                )

            last_error: Exception | None = None
            for spec in candidates:
                cfg = configs[spec.provider_id]
                api_key = get_decrypted_key(cfg)
                base_url = cfg.base_url or PROVIDERS[spec.provider_id].default_base_url

                for attempt in range(2):
                    started = time.perf_counter()
                    try:
                        response = await invoke_free_provider(
                            spec=spec,
                            base_url=base_url,
                            api_key=api_key,
                            account_identifier=cfg.account_identifier,
                            messages=messages,
                            tools=tools,
                            temperature=temperature,
                        )
                        latency_ms = (time.perf_counter() - started) * 1000.0
                        await _record_usage(
                            db,
                            user_id=self.user_id,
                            spec=spec,
                            prompt_tokens=response.prompt_tokens,
                            completion_tokens=response.completion_tokens,
                        )
                        await _record_health(
                            db,
                            user_id=self.user_id,
                            spec=spec,
                            success=True,
                            latency_ms=latency_ms,
                        )
                        return response
                    except ProviderPermanentError as exc:
                        # Non-retryable error (401/403/400): trip circuit immediately, fail over to next provider
                        last_error = exc
                        await _record_health(
                            db,
                            user_id=self.user_id,
                            spec=spec,
                            success=False,
                            error_class="permanent",
                            error_message=str(exc),
                        )
                        if self.routing_mode == "manual":
                            raise FreeQuotaExhaustedError(str(exc)) from exc
                        break
                    except ProviderRateLimitError as exc:
                        last_error = exc
                        metric = await _record_health(
                            db,
                            user_id=self.user_id,
                            spec=spec,
                            success=False,
                            error_class="rate_limit",
                            error_message=str(exc),
                        )
                        cooldown_s = min(600, 30 * (2 ** min(metric.rate_limit_count or 1, 4)))
                        await _record_usage(
                            db,
                            user_id=self.user_id,
                            spec=spec,
                            prompt_tokens=0,
                            completion_tokens=0,
                            mark_cooldown_seconds=cooldown_s,
                        )
                        if self.routing_mode == "manual":
                            raise FreeQuotaExhaustedError(str(exc)) from exc
                        break
                    except ProviderTransientError as exc:
                        last_error = exc
                        if attempt == 0:
                            await asyncio.sleep(0.3)
                            continue
                        await _record_health(
                            db,
                            user_id=self.user_id,
                            spec=spec,
                            success=False,
                            error_class="transient",
                            error_message=str(exc),
                        )
                        if self.routing_mode == "manual":
                            raise FreeQuotaExhaustedError(str(exc)) from exc

            raise FreeQuotaExhaustedError(
                f"All eligible free endpoints failed or exhausted quotas ({last_error}). Stopped safely without paid fallback."
            )
