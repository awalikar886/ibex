from __future__ import annotations

from dataclasses import dataclass

from app.router_engine.registry import FreeModelSpec, PROVIDERS


class FreePolicyViolationError(ValueError):
    """Raised whenever a paid, unverified, or non-free endpoint is attempted."""


@dataclass(frozen=True)
class FreeQuotaExhaustedError(RuntimeError):
    """Raised when all eligible verified free models have hit rate limits or quotas."""

    message: str = "All verified free AI model quotas are currently exhausted. Execution stopped safely without using any paid fallback."

    def __str__(self) -> str:
        return self.message


def assert_model_is_verified_free(spec: FreeModelSpec) -> None:
    """Hard fail-closed check preventing any non-free model from ever being invoked."""
    if spec.provider_id not in PROVIDERS:
        raise FreePolicyViolationError(f"Unknown provider '{spec.provider_id}' rejected by free-only policy")
    if not spec.free_tier_verified:
        raise FreePolicyViolationError(f"Model '{spec.id}' is not verified free-tier")
    if spec.input_cost_per_million != 0.0 or spec.output_cost_per_million != 0.0:
        raise FreePolicyViolationError(
            f"Model '{spec.id}' has non-zero pricing (in={spec.input_cost_per_million}, out={spec.output_cost_per_million})"
        )
    if spec.provider_id == "openrouter" and not spec.upstream_model.endswith(":free"):
        raise FreePolicyViolationError(
            f"OpenRouter model '{spec.upstream_model}' rejected: only ':free' models are permitted"
        )
