from __future__ import annotations

import pytest
from app.models import ProviderConfig, QuotaUsageRecord
from app.router_engine.free_policy import (
    FreePolicyViolationError,
    FreeQuotaExhaustedError,
    assert_model_is_verified_free,
)
from app.router_engine.model_router import select_ordered_free_candidates
from app.router_engine.registry import DEFAULT_FREE_MODELS, FreeModelSpec
from app.services.approval_service import classify_tool_risk


def test_free_policy_blocks_paid_or_non_free_models():
    paid_spec = FreeModelSpec(
        id="openrouter:openai/gpt-4o",
        provider_id="openrouter",
        upstream_model="openai/gpt-4o",
        display_name="GPT-4o",
        capabilities=("coding",),
        context_window=128_000,
        input_cost_per_million=2.5,
        output_cost_per_million=10.0,
        free_tier_verified=True,
        rpm_limit=10,
        daily_request_limit=100,
        terms_note="Paid",
    )
    with pytest.raises(FreePolicyViolationError):
        assert_model_is_verified_free(paid_spec)

    sneaky_openrouter = FreeModelSpec(
        id="openrouter:anthropic/claude-3.5-sonnet",
        provider_id="openrouter",
        upstream_model="anthropic/claude-3.5-sonnet",
        display_name="Claude",
        capabilities=("coding",),
        context_window=200_000,
        input_cost_per_million=0.0,
        output_cost_per_million=0.0,
        free_tier_verified=True,
        rpm_limit=10,
        daily_request_limit=100,
        terms_note="Not :free",
    )
    with pytest.raises(FreePolicyViolationError):
        assert_model_is_verified_free(sneaky_openrouter)


def test_router_selects_capable_free_model_and_skips_exhausted():
    configs = {
        "gemini": ProviderConfig(
            user_id="u1",
            provider_id="gemini",
            is_enabled=True,
            verified_free_tier=True,
        ),
        "groq": ProviderConfig(
            user_id="u1",
            provider_id="groq",
            is_enabled=True,
            verified_free_tier=True,
        ),
    }
    usage = {
        "gemini:gemini-2.5-pro": QuotaUsageRecord(
            user_id="u1",
            provider_id="gemini",
            model_id="gemini:gemini-2.5-pro",
            window_date="2026-12-02",
            requests_count=100,
            exhausted=True,
        )
    }

    candidates = select_ordered_free_candidates(
        specs=DEFAULT_FREE_MODELS,
        configs=configs,
        usage_by_model=usage,
        capability="coding",
        needs_tools=True,
        routing_mode="auto",
        manual_model_id=None,
    )
    ids = [c.id for c in candidates]
    assert "gemini:gemini-2.5-pro" not in ids
    assert "gemini:gemini-2.5-flash" in ids
    assert "groq:llama-3.3-70b-versatile" in ids

    with pytest.raises(FreeQuotaExhaustedError):
        select_ordered_free_candidates(
            specs=DEFAULT_FREE_MODELS,
            configs=configs,
            usage_by_model=usage,
            capability="coding",
            needs_tools=True,
            routing_mode="manual",
            manual_model_id="gemini:gemini-2.5-pro",
        )


def test_approval_risk_classification():
    needs, risk, _ = classify_tool_risk("git_commit", {"message": "save"})
    assert needs is True and risk == "high"

    needs, risk, _ = classify_tool_risk("run_command", {"command": "rm -rf /tmp/foo"})
    assert needs is True and risk == "high"

    needs, risk, _ = classify_tool_risk("run_command", {"command": "pytest -q"})
    assert needs is False

    needs, risk, _ = classify_tool_risk("write_file", {"path": ".env"})
    assert needs is True and risk == "high"

    needs, risk, _ = classify_tool_risk("apply_patch", {"path": "src/app.ts"})
    assert needs is False


@pytest.mark.asyncio
async def test_record_usage_initializes_new_quota_row(tmp_path):
    from app.db import get_engine, get_session_factory, init_db, reset_db_engine
    from app.router_engine.model_router import _record_usage

    reset_db_engine(f"sqlite+aiosqlite:///{(tmp_path / 'q.db').as_posix()}")
    try:
        await init_db()
        factory = get_session_factory()
        async with factory() as db:
            await _record_usage(
                db,
                user_id="u-quota",
                spec=DEFAULT_FREE_MODELS[0],
                prompt_tokens=120,
                completion_tokens=45,
            )
            await _record_usage(
                db,
                user_id="u-quota",
                spec=DEFAULT_FREE_MODELS[0],
                prompt_tokens=10,
                completion_tokens=5,
            )
        from sqlalchemy import select
        async with factory() as db:
            row = await db.scalar(select(QuotaUsageRecord).where(QuotaUsageRecord.user_id == "u-quota"))
            assert row is not None
            assert row.requests_count == 2
            assert row.prompt_tokens == 130
            assert row.completion_tokens == 50
    finally:
        await get_engine().dispose()
        reset_db_engine()
