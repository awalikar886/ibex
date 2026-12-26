from __future__ import annotations

from datetime import datetime
from typing import Any, Literal
from pydantic import BaseModel, Field


class WsTokenOut(BaseModel):
    token: str
    expires_at: int
    ws_base_url: str


class AgentCreateIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    authorized_folders: list[str] = Field(default_factory=list)


class AgentCreateOut(BaseModel):
    id: str
    name: str
    token: str
    token_prefix: str
    authorized_folders: list[str]


class AgentOut(BaseModel):
    id: str
    name: str
    token_prefix: str
    authorized_folders: list[str]
    status: str
    hostname: str | None = None
    os_info: str | None = None
    last_seen_at: datetime | None = None
    revoked_at: datetime | None = None
    created_at: datetime


class WorkspaceCreateIn(BaseModel):
    name: str = Field(min_length=1, max_length=160)
    root_path: str = Field(min_length=1, max_length=1024)
    agent_id: str | None = None
    organization_id: str | None = None
    team_id: str | None = None


class WorkspaceOut(BaseModel):
    id: str
    name: str
    root_path: str
    organization_id: str | None = None
    team_id: str | None = None
    agent_id: str | None
    agent_status: str = "offline"
    is_active: bool
    git_branch: str | None = None
    created_at: datetime
    updated_at: datetime


class FileWriteIn(BaseModel):
    path: str = Field(min_length=1)
    content: str
    expected_sha256: str | None = None


class SearchCodeIn(BaseModel):
    query: str = Field(min_length=1)
    glob: str | None = None
    max_results: int = Field(default=100, ge=1, le=500)


class TerminalExecIn(BaseModel):
    command: str = Field(min_length=1, max_length=2000)
    timeout_seconds: int = Field(default=30, ge=1, le=120)
    confirmation_nonce: str | None = Field(default=None, max_length=128)


class ProviderUpsertIn(BaseModel):
    provider_id: Literal[
        "nvidia_nim",
        "gemini",
        "groq",
        "openrouter",
        "cloudflare",
        "ollama",
    ]
    api_key: str | None = None
    base_url: str | None = None
    account_identifier: str | None = None
    is_enabled: bool = True


class ProviderOut(BaseModel):
    provider_id: str
    display_name: str
    has_key: bool
    key_prefix: str | None = None
    base_url: str | None = None
    account_identifier: str | None = None
    is_enabled: bool
    verified_free_tier: bool
    status_message: str | None = None
    quota_metadata: dict[str, Any] = Field(default_factory=dict)
    last_checked_at: datetime | None = None


class FreeModelOut(BaseModel):
    id: str
    provider_id: str
    display_name: str
    capabilities: list[str]
    context_window: int
    input_cost_per_million: float = 0.0
    output_cost_per_million: float = 0.0
    free_tier_verified: bool = True
    rpm_limit: int | None = None
    daily_request_limit: int | None = None
    terms_note: str
    available: bool = True
    unavailable_reason: str | None = None


class RunCreateIn(BaseModel):
    workspace_id: str
    prompt: str = Field(min_length=1, max_length=10000)
    routing_mode: Literal["auto", "manual"] = "auto"
    approval_policy: Literal["default", "confirm_all"] = "default"
    selected_model_id: str | None = None
    max_iterations: int = Field(default=3, ge=1, le=8)


class RunMessageIn(BaseModel):
    content: str = Field(min_length=1, max_length=10000)


class RunOut(BaseModel):
    id: str
    workspace_id: str
    prompt: str
    status: str
    state_machine_state: str = "CREATED"
    current_phase: str | None = None
    intent_json: dict[str, Any] = Field(default_factory=dict)
    checkpoint_version: int = 0
    routing_mode: str
    approval_policy: str = "default"
    selected_model_id: str | None = None
    active_model_id: str | None = None
    active_provider_id: str | None = None
    plan_json: list[dict[str, Any]] = Field(default_factory=list)
    summary: str | None = None
    error_message: str | None = None
    iterations_used: int = 0
    max_iterations: int = 3
    progress_percent: int = 0
    current_step_title: str | None = None
    worker_id: str | None = None
    cancel_requested: bool = False
    retry_count: int = 0
    timeout_seconds: int = 900
    started_at: datetime | None = None
    created_at: datetime
    updated_at: datetime
    completed_at: datetime | None = None


class ApprovalDecisionIn(BaseModel):
    decision: Literal["approved", "rejected"]
    note: str | None = Field(default=None, max_length=1000)


class ApprovalOut(BaseModel):
    id: str
    run_id: str | None = None
    workspace_id: str | None = None
    action_type: str
    operation_hash: str | None = None
    title: str
    description: str
    risk_level: str
    payload_json: dict[str, Any]
    status: str
    decision_note: str | None = None
    expires_at: datetime | None = None
    decided_at: datetime | None = None
    created_at: datetime
