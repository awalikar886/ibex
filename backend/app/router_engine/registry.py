from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

Capability = Literal[
    "reasoning",
    "planning",
    "coding",
    "debugging",
    "code_review",
    "documentation",
    "vision",
    "tool_calling",
]


@dataclass(frozen=True)
class ProviderSpec:
    provider_id: str
    display_name: str
    default_base_url: str
    requires_api_key: bool
    requires_account_id: bool
    free_tier_terms: str
    docs_url: str
    daily_free_request_cap: int | None = None
    daily_free_neuron_cap: int | None = None


@dataclass(frozen=True)
class FreeModelSpec:
    id: str
    provider_id: str
    upstream_model: str
    display_name: str
    capabilities: tuple[Capability, ...]
    context_window: int
    input_cost_per_million: float
    output_cost_per_million: float
    free_tier_verified: bool
    rpm_limit: int | None
    daily_request_limit: int | None
    terms_note: str
    priority_rank: int = 100
    extra: dict[str, str] = field(default_factory=dict)


PROVIDERS: dict[str, ProviderSpec] = {
    "nvidia_nim": ProviderSpec(
        provider_id="nvidia_nim",
        display_name="NVIDIA Build / NIM",
        default_base_url="https://integrate.api.nvidia.com/v1",
        requires_api_key=True,
        requires_account_id=False,
        free_tier_terms="NVIDIA Developer Program free trial / rate-limited inference tier ($0).",
        docs_url="https://build.nvidia.com",
        daily_free_request_cap=500,
    ),
    "gemini": ProviderSpec(
        provider_id="gemini",
        display_name="Google AI Studio (Gemini Free)",
        default_base_url="https://generativelanguage.googleapis.com/v1beta",
        requires_api_key=True,
        requires_account_id=False,
        free_tier_terms="Google AI Studio Free Tier only (no Cloud Billing / paid tier fallback).",
        docs_url="https://ai.google.dev/pricing",
        daily_free_request_cap=1000,
    ),
    "groq": ProviderSpec(
        provider_id="groq",
        display_name="GroqCloud (Free Tier)",
        default_base_url="https://api.groq.com/openai/v1",
        requires_api_key=True,
        requires_account_id=False,
        free_tier_terms="Groq Free Developer plan with strict RPM/TPM/RPD caps ($0).",
        docs_url="https://console.groq.com/docs/rate-limits",
        daily_free_request_cap=1000,
    ),
    "openrouter": ProviderSpec(
        provider_id="openrouter",
        display_name="OpenRouter (:free only)",
        default_base_url="https://openrouter.ai/api/v1",
        requires_api_key=True,
        requires_account_id=False,
        free_tier_terms="Restricted strictly to `:free` endpoints verified $0 prompt & $0 completion pricing.",
        docs_url="https://openrouter.ai/models?max_price=0",
        daily_free_request_cap=200,
    ),
    "cloudflare": ProviderSpec(
        provider_id="cloudflare",
        display_name="Cloudflare Workers AI (Free Neurons)",
        default_base_url="https://api.cloudflare.com/client/v4",
        requires_api_key=True,
        requires_account_id=True,
        free_tier_terms="Workers AI 10,000 free Neurons/day cap; hard-stopped locally before any overage.",
        docs_url="https://developers.cloudflare.com/workers-ai/platform/pricing/",
        daily_free_request_cap=300,
        daily_free_neuron_cap=9500,
    ),
    "ollama": ProviderSpec(
        provider_id="ollama",
        display_name="Ollama (Local Models)",
        default_base_url="http://localhost:11434",
        requires_api_key=False,
        requires_account_id=False,
        free_tier_terms="100% local inference on your Windows machine ($0).",
        docs_url="https://ollama.com",
        daily_free_request_cap=None,
    ),
}


DEFAULT_FREE_MODELS: list[FreeModelSpec] = [
    # Google AI Studio Free Tier
    FreeModelSpec(
        id="gemini:gemini-2.5-flash",
        provider_id="gemini",
        upstream_model="gemini-2.5-flash",
        display_name="Gemini 2.5 Flash (Free Tier)",
        capabilities=("reasoning", "planning", "coding", "debugging", "code_review", "documentation", "vision", "tool_calling"),
        context_window=1_000_000,
        input_cost_per_million=0.0,
        output_cost_per_million=0.0,
        free_tier_verified=True,
        rpm_limit=10,
        daily_request_limit=250,
        terms_note="Google AI Studio Free Tier ($0, rate-limited).",
        priority_rank=10,
    ),
    FreeModelSpec(
        id="gemini:gemini-2.5-pro",
        provider_id="gemini",
        upstream_model="gemini-2.5-pro",
        display_name="Gemini 2.5 Pro (Free Tier)",
        capabilities=("reasoning", "planning", "coding", "debugging", "code_review", "vision", "tool_calling"),
        context_window=1_000_000,
        input_cost_per_million=0.0,
        output_cost_per_million=0.0,
        free_tier_verified=True,
        rpm_limit=5,
        daily_request_limit=100,
        terms_note="Google AI Studio Free Tier ($0, strict RPD).",
        priority_rank=5,
    ),
    # Groq Free Tier
    FreeModelSpec(
        id="groq:llama-3.3-70b-versatile",
        provider_id="groq",
        upstream_model="llama-3.3-70b-versatile",
        display_name="Llama 3.3 70B Versatile (Groq Free)",
        capabilities=("reasoning", "planning", "coding", "debugging", "code_review", "documentation", "tool_calling"),
        context_window=128_000,
        input_cost_per_million=0.0,
        output_cost_per_million=0.0,
        free_tier_verified=True,
        rpm_limit=30,
        daily_request_limit=1000,
        terms_note="Groq Free Developer Tier ($0).",
        priority_rank=15,
    ),
    FreeModelSpec(
        id="groq:meta-llama/llama-4-scout-17b-16e-instruct",
        provider_id="groq",
        upstream_model="meta-llama/llama-4-scout-17b-16e-instruct",
        display_name="Llama 4 Scout 17B Vision (Groq Free)",
        capabilities=("vision", "coding", "documentation", "tool_calling"),
        context_window=128_000,
        input_cost_per_million=0.0,
        output_cost_per_million=0.0,
        free_tier_verified=True,
        rpm_limit=30,
        daily_request_limit=1000,
        terms_note="Groq Free Developer Tier ($0).",
        priority_rank=20,
    ),
    # NVIDIA Build / NIM Free Tier
    FreeModelSpec(
        id="nvidia_nim:qwen/qwen2.5-coder-32b-instruct",
        provider_id="nvidia_nim",
        upstream_model="qwen/qwen2.5-coder-32b-instruct",
        display_name="Qwen 2.5 Coder 32B (NVIDIA NIM Free)",
        capabilities=("coding", "debugging", "code_review", "documentation"),
        context_window=32_768,
        input_cost_per_million=0.0,
        output_cost_per_million=0.0,
        free_tier_verified=True,
        rpm_limit=40,
        daily_request_limit=500,
        terms_note="NVIDIA NIM Free Developer API Tier ($0).",
        priority_rank=18,
    ),
    FreeModelSpec(
        id="nvidia_nim:deepseek-ai/deepseek-r1",
        provider_id="nvidia_nim",
        upstream_model="deepseek-ai/deepseek-r1",
        display_name="DeepSeek R1 (NVIDIA NIM Free)",
        capabilities=("reasoning", "planning", "debugging", "code_review"),
        context_window=64_000,
        input_cost_per_million=0.0,
        output_cost_per_million=0.0,
        free_tier_verified=True,
        rpm_limit=40,
        daily_request_limit=500,
        terms_note="NVIDIA NIM Free Developer API Tier ($0).",
        priority_rank=12,
    ),
    # OpenRouter strictly :free endpoints (also dynamically verified against /api/v1/models)
    FreeModelSpec(
        id="openrouter:qwen/qwen3-coder:free",
        provider_id="openrouter",
        upstream_model="qwen/qwen3-coder:free",
        display_name="Qwen3 Coder (:free)",
        capabilities=("coding", "debugging", "code_review", "tool_calling"),
        context_window=128_000,
        input_cost_per_million=0.0,
        output_cost_per_million=0.0,
        free_tier_verified=True,
        rpm_limit=20,
        daily_request_limit=200,
        terms_note="OpenRouter :free endpoint (verified $0 prompt/completion).",
        priority_rank=22,
    ),
    FreeModelSpec(
        id="openrouter:deepseek/deepseek-r1:free",
        provider_id="openrouter",
        upstream_model="deepseek/deepseek-r1:free",
        display_name="DeepSeek R1 (:free)",
        capabilities=("reasoning", "planning", "debugging", "code_review"),
        context_window=64_000,
        input_cost_per_million=0.0,
        output_cost_per_million=0.0,
        free_tier_verified=True,
        rpm_limit=20,
        daily_request_limit=200,
        terms_note="OpenRouter :free endpoint (verified $0 prompt/completion).",
        priority_rank=24,
    ),
    FreeModelSpec(
        id="openrouter:meta-llama/llama-3.3-70b-instruct:free",
        provider_id="openrouter",
        upstream_model="meta-llama/llama-3.3-70b-instruct:free",
        display_name="Llama 3.3 70B (:free)",
        capabilities=("planning", "coding", "documentation", "tool_calling"),
        context_window=65_536,
        input_cost_per_million=0.0,
        output_cost_per_million=0.0,
        free_tier_verified=True,
        rpm_limit=20,
        daily_request_limit=200,
        terms_note="OpenRouter :free endpoint (verified $0 prompt/completion).",
        priority_rank=26,
    ),
    # Cloudflare Workers AI Free Neurons Tier
    FreeModelSpec(
        id="cloudflare:@cf/meta/llama-3.3-70b-instruct-fp8-fast",
        provider_id="cloudflare",
        upstream_model="@cf/meta/llama-3.3-70b-instruct-fp8-fast",
        display_name="Llama 3.3 70B FP8 (Cloudflare Free)",
        capabilities=("coding", "documentation", "planning", "code_review"),
        context_window=24_000,
        input_cost_per_million=0.0,
        output_cost_per_million=0.0,
        free_tier_verified=True,
        rpm_limit=30,
        daily_request_limit=300,
        terms_note="Cloudflare Workers AI 10,000 free Neurons/day cap ($0).",
        priority_rank=35,
    ),
    # Ollama Local Default Catalog (also augmented dynamically from local /api/tags)
    FreeModelSpec(
        id="ollama:qwen2.5-coder:7b",
        provider_id="ollama",
        upstream_model="qwen2.5-coder:7b",
        display_name="Qwen 2.5 Coder 7B (Local Ollama)",
        capabilities=("coding", "debugging", "code_review", "documentation", "tool_calling"),
        context_window=32_768,
        input_cost_per_million=0.0,
        output_cost_per_million=0.0,
        free_tier_verified=True,
        rpm_limit=None,
        daily_request_limit=None,
        terms_note="Local Ollama inference ($0).",
        priority_rank=40,
    ),
]


def get_static_model_map() -> dict[str, FreeModelSpec]:
    return {spec.id: spec for spec in DEFAULT_FREE_MODELS}
