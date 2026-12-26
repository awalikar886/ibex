from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol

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


@dataclass
class ToolCallRequest:
    id: str
    name: str
    arguments: dict[str, Any]


@dataclass
class LLMResponse:
    content: str
    model_id: str
    provider_id: str
    tool_calls: list[ToolCallRequest] = field(default_factory=list)
    prompt_tokens: int = 0
    completion_tokens: int = 0
    ttft_ms: float | None = None
    total_ms: float | None = None
    tokens_per_sec: float | None = None
    routing_explanation: str | None = None


@dataclass
class PlanStep:
    id: str
    title: str
    description: str
    capability: Capability = "coding"
    status: Literal["pending", "in_progress", "done", "failed", "skipped"] = "pending"

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "title": self.title,
            "description": self.description,
            "capability": self.capability,
            "status": self.status,
        }


@dataclass
class HermesOutcome:
    summary: str
    plan: list[dict[str, Any]]
    changed_files: list[str]
    tests_passed: bool | None
    review_notes: str
    iterations_used: int
    stage_timings_ms: dict[str, float] = field(default_factory=dict)
    critic_report: dict[str, Any] = field(default_factory=dict)
    verification_report: dict[str, Any] = field(default_factory=dict)
    rejected_paths: list[str] = field(default_factory=list)
    reasoning_summary: dict[str, Any] = field(default_factory=dict)
    worktree_report: dict[str, Any] = field(default_factory=dict)


class LLMClientProtocol(Protocol):
    async def complete(
        self,
        *,
        capability: Capability,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        temperature: float = 0.2,
    ) -> LLMResponse: ...


ToolExecutor = Callable[[str, dict[str, Any], str | None], Awaitable[dict[str, Any]]]
