from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from sqlalchemy import Boolean, DateTime, Float, ForeignKey, Index, Integer, JSON, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.types import TypeDecorator

from app.db import Base


class PortableVector(TypeDecorator):
    """Stores native pgvector VECTOR on PostgreSQL and compact JSON float array on SQLite."""

    impl = JSON
    cache_ok = True

    def __init__(self, dim: int | None = None) -> None:
        super().__init__()
        self.dim = dim

    def load_dialect_impl(self, dialect):
        if dialect.name == "postgresql":
            try:
                from pgvector.sqlalchemy import Vector
                return dialect.type_descriptor(Vector(self.dim))
            except Exception:
                return dialect.type_descriptor(JSON())
        return dialect.type_descriptor(JSON())

    def process_bind_param(self, value, dialect):
        if value is None:
            return None
        if dialect.name == "postgresql":
            return [float(x) for x in value]
        return [round(float(x), 6) for x in value]

    def process_result_value(self, value, dialect):
        if value is None:
            return None
        if isinstance(value, str):
            return [float(x) for x in json.loads(value)]
        return [float(x) for x in value]


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def new_uuid() -> str:
    return str(uuid.uuid4())


class LocalAgentDevice(Base):
    __tablename__ = "ide_local_agents"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    user_id: Mapped[str] = mapped_column(String(64), index=True)
    name: Mapped[str] = mapped_column(String(120))
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    token_prefix: Mapped[str] = mapped_column(String(24))
    authorized_folders: Mapped[list[str]] = mapped_column(JSON, default=list)
    status: Mapped[str] = mapped_column(String(20), default="offline")
    hostname: Mapped[str | None] = mapped_column(String(120), nullable=True)
    os_info: Mapped[str | None] = mapped_column(String(120), nullable=True)
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    workspaces: Mapped[list["IdeWorkspace"]] = relationship(back_populates="agent")


class IdeWorkspace(Base):
    __tablename__ = "ide_workspaces"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    user_id: Mapped[str] = mapped_column(String(64), index=True)
    organization_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("ide_organizations.id", ondelete="SET NULL"), nullable=True, index=True
    )
    team_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    agent_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("ide_local_agents.id", ondelete="SET NULL"), nullable=True
    )
    name: Mapped[str] = mapped_column(String(160))
    root_path: Mapped[str] = mapped_column(String(1024))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    git_branch: Mapped[str | None] = mapped_column(String(120), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    agent: Mapped[LocalAgentDevice | None] = relationship(back_populates="workspaces")
    runs: Mapped[list["AgentRun"]] = relationship(back_populates="workspace", cascade="all, delete-orphan")


class ProviderConfig(Base):
    __tablename__ = "ide_provider_configs"
    __table_args__ = (
        UniqueConstraint("user_id", "provider_id", name="uq_ide_provider_user_provider"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    user_id: Mapped[str] = mapped_column(String(64), index=True)
    provider_id: Mapped[str] = mapped_column(String(40), index=True)
    encrypted_api_key: Mapped[str | None] = mapped_column(Text, nullable=True)
    key_prefix: Mapped[str | None] = mapped_column(String(24), nullable=True)
    base_url: Mapped[str | None] = mapped_column(String(512), nullable=True)
    account_identifier: Mapped[str | None] = mapped_column(String(128), nullable=True)
    is_enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    verified_free_tier: Mapped[bool] = mapped_column(Boolean, default=False)
    status_message: Mapped[str | None] = mapped_column(String(512), nullable=True)
    quota_metadata: Mapped[dict] = mapped_column(JSON, default=dict)
    last_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class AgentRun(Base):
    __tablename__ = "ide_agent_runs"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    user_id: Mapped[str] = mapped_column(String(64), index=True)
    organization_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("ide_organizations.id", ondelete="SET NULL"), nullable=True, index=True
    )
    team_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    workspace_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("ide_workspaces.id", ondelete="CASCADE"), index=True
    )
    prompt: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(32), default="queued", index=True)
    state_machine_state: Mapped[str] = mapped_column(String(32), default="CREATED", index=True)
    current_phase: Mapped[str | None] = mapped_column(String(64), nullable=True)
    intent_json: Mapped[dict] = mapped_column(JSON, default=dict)
    checkpoint_version: Mapped[int] = mapped_column(Integer, default=0)
    routing_mode: Mapped[str] = mapped_column(String(20), default="auto")
    approval_policy: Mapped[str] = mapped_column(String(32), default="default")
    selected_model_id: Mapped[str | None] = mapped_column(String(160), nullable=True)
    active_model_id: Mapped[str | None] = mapped_column(String(160), nullable=True)
    active_provider_id: Mapped[str | None] = mapped_column(String(40), nullable=True)
    plan_json: Mapped[list[dict]] = mapped_column(JSON, default=list)
    summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    iterations_used: Mapped[int] = mapped_column(Integer, default=0)
    max_iterations: Mapped[int] = mapped_column(Integer, default=3)
    progress_percent: Mapped[int] = mapped_column(Integer, default=0)
    current_step_title: Mapped[str | None] = mapped_column(String(200), nullable=True)
    worker_id: Mapped[str | None] = mapped_column(String(120), nullable=True, index=True)
    lease_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True, index=True)
    cancel_requested: Mapped[bool] = mapped_column(Boolean, default=False)
    retry_count: Mapped[int] = mapped_column(Integer, default=0)
    timeout_seconds: Mapped[int] = mapped_column(Integer, default=900)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    workspace: Mapped[IdeWorkspace] = relationship(back_populates="runs")
    messages: Mapped[list["RunMessage"]] = relationship(back_populates="run", cascade="all, delete-orphan")
    tool_executions: Mapped[list["ToolExecution"]] = relationship(back_populates="run", cascade="all, delete-orphan")
    approvals: Mapped[list["ApprovalRequest"]] = relationship(back_populates="run", cascade="all, delete-orphan")


class RunMessage(Base):
    __tablename__ = "ide_run_messages"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    run_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("ide_agent_runs.id", ondelete="CASCADE"), index=True
    )
    role: Mapped[str] = mapped_column(String(24))
    content: Mapped[str] = mapped_column(Text)
    model_used: Mapped[str | None] = mapped_column(String(160), nullable=True)
    provider_used: Mapped[str | None] = mapped_column(String(40), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    run: Mapped[AgentRun] = relationship(back_populates="messages")


class ToolExecution(Base):
    __tablename__ = "ide_tool_executions"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    run_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("ide_agent_runs.id", ondelete="CASCADE"), index=True
    )
    step_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    tool_name: Mapped[str] = mapped_column(String(64), index=True)
    arguments_json: Mapped[dict] = mapped_column(JSON, default=dict)
    status: Mapped[str] = mapped_column(String(24), default="pending")
    output_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    duration_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    run: Mapped[AgentRun] = relationship(back_populates="tool_executions")


class ApprovalRequest(Base):
    __tablename__ = "ide_approval_requests"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    run_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("ide_agent_runs.id", ondelete="CASCADE"), nullable=True, index=True
    )
    workspace_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    user_id: Mapped[str] = mapped_column(String(64), index=True)
    tool_execution_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    action_type: Mapped[str] = mapped_column(String(64))
    operation_hash: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    title: Mapped[str] = mapped_column(String(200))
    description: Mapped[str] = mapped_column(Text)
    risk_level: Mapped[str] = mapped_column(String(16), default="high")
    payload_json: Mapped[dict] = mapped_column(JSON, default=dict)
    status: Mapped[str] = mapped_column(String(20), default="pending", index=True)
    decision_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    decision_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True, index=True)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    run: Mapped[AgentRun] = relationship(back_populates="approvals")


class QuotaUsageRecord(Base):
    __tablename__ = "ide_quota_usage"
    __table_args__ = (
        UniqueConstraint(
            "user_id",
            "provider_id",
            "model_id",
            "window_date",
            name="uq_ide_quota_daily",
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    user_id: Mapped[str] = mapped_column(String(64), index=True)
    provider_id: Mapped[str] = mapped_column(String(40), index=True)
    model_id: Mapped[str] = mapped_column(String(160), index=True)
    window_date: Mapped[str] = mapped_column(String(10), index=True)
    requests_count: Mapped[int] = mapped_column(Integer, default=0)
    prompt_tokens: Mapped[int] = mapped_column(Integer, default=0)
    completion_tokens: Mapped[int] = mapped_column(Integer, default=0)
    exhausted: Mapped[bool] = mapped_column(Boolean, default=False)
    cooldown_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class ProjectSnapshot(Base):
    __tablename__ = "ide_project_snapshots"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    workspace_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("ide_workspaces.id", ondelete="CASCADE"), unique=True, index=True
    )
    user_id: Mapped[str] = mapped_column(String(64), index=True)
    fingerprint: Mapped[str] = mapped_column(String(64), index=True)
    overview_json: Mapped[dict] = mapped_column(JSON, default=dict)
    dependency_graph_json: Mapped[dict] = mapped_column(JSON, default=dict)
    mermaid_diagrams_json: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class TaskCheckpoint(Base):
    __tablename__ = "ide_task_checkpoints"
    __table_args__ = (
        UniqueConstraint("run_id", "version", name="uq_ide_checkpoint_run_version"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    run_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("ide_agent_runs.id", ondelete="CASCADE"), index=True
    )
    version: Mapped[int] = mapped_column(Integer)
    state_machine_state: Mapped[str] = mapped_column(String(32), index=True)
    plan_version: Mapped[int] = mapped_column(Integer, default=1)
    current_agent: Mapped[str | None] = mapped_column(String(48), nullable=True)
    subtask_states_json: Mapped[list[dict]] = mapped_column(JSON, default=list)
    execution_state_json: Mapped[dict] = mapped_column(JSON, default=dict)
    patch_refs_json: Mapped[list[str]] = mapped_column(JSON, default=list)
    validation_results_json: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class MemoryEntry(Base):
    __tablename__ = "ide_memory_entries"
    __table_args__ = (
        Index("idx_ide_memory_ws_layer_cat", "workspace_id", "memory_layer", "category"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    user_id: Mapped[str] = mapped_column(String(64), index=True)
    organization_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("ide_organizations.id", ondelete="SET NULL"), nullable=True, index=True
    )
    workspace_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("ide_workspaces.id", ondelete="CASCADE"), nullable=True, index=True
    )
    run_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    tier: Mapped[str] = mapped_column(String(24), index=True)  # short_term | project | long_term
    memory_layer: Mapped[str] = mapped_column(String(24), default="semantic", index=True)  # working | episodic | semantic | procedural
    category: Mapped[str] = mapped_column(String(48), index=True)
    title: Mapped[str] = mapped_column(String(200))
    content: Mapped[str] = mapped_column(Text)
    source_files_json: Mapped[list[str]] = mapped_column(JSON, default=list)
    content_hash: Mapped[str] = mapped_column(String(64), index=True)
    relevance_weight: Mapped[float] = mapped_column(Float, default=1.0)
    importance: Mapped[float] = mapped_column(Float, default=1.0)
    confidence: Mapped[float] = mapped_column(Float, default=0.8)
    verified_fact: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    stale: Mapped[bool] = mapped_column(Boolean, default=False)
    version: Mapped[int] = mapped_column(Integer, default=1)
    provenance: Mapped[str] = mapped_column(String(120), default="hermes")
    superseded_by: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    metadata_json: Mapped[dict] = mapped_column(JSON, default=dict)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True, index=True)
    last_accessed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class MemoryRelationship(Base):
    __tablename__ = "ide_memory_links"
    __table_args__ = (
        Index("idx_ide_mem_link_ws_src", "workspace_id", "src_memory_id"),
        Index("idx_ide_mem_link_ws_dst", "workspace_id", "dst_memory_id"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    workspace_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("ide_workspaces.id", ondelete="CASCADE"), nullable=True, index=True
    )
    user_id: Mapped[str] = mapped_column(String(64), index=True)
    src_memory_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("ide_memory_entries.id", ondelete="CASCADE"), index=True
    )
    dst_memory_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("ide_memory_entries.id", ondelete="CASCADE"), index=True
    )
    rel_type: Mapped[str] = mapped_column(String(32), default="relates_to")
    weight: Mapped[float] = mapped_column(Float, default=1.0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class StagedPatchSet(Base):
    __tablename__ = "ide_staged_patch_sets"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    run_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("ide_agent_runs.id", ondelete="CASCADE"), nullable=True, index=True
    )
    workspace_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("ide_workspaces.id", ondelete="CASCADE"), index=True
    )
    user_id: Mapped[str] = mapped_column(String(64), index=True)
    title: Mapped[str] = mapped_column(String(200))
    description: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(24), default="pending", index=True)
    risk_level: Mapped[str] = mapped_column(String(16), default="medium")
    items_json: Mapped[list[dict]] = mapped_column(JSON, default=list)
    rollback_snapshot_json: Mapped[list[dict]] = mapped_column(JSON, default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class ProviderHealthMetric(Base):
    __tablename__ = "ide_provider_health"
    __table_args__ = (
        UniqueConstraint("user_id", "provider_id", "model_id", name="uq_ide_provider_health_model"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    user_id: Mapped[str] = mapped_column(String(64), index=True)
    provider_id: Mapped[str] = mapped_column(String(40), index=True)
    model_id: Mapped[str] = mapped_column(String(160), index=True)
    success_count: Mapped[int] = mapped_column(Integer, default=0)
    failure_count: Mapped[int] = mapped_column(Integer, default=0)
    rate_limit_count: Mapped[int] = mapped_column(Integer, default=0)
    permanent_error_count: Mapped[int] = mapped_column(Integer, default=0)
    latency_ema_ms: Mapped[float] = mapped_column(Float, default=0.0)
    circuit_state: Mapped[str] = mapped_column(String(16), default="closed")
    circuit_open_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_error_class: Mapped[str | None] = mapped_column(String(48), nullable=True)
    last_error_message: Mapped[str | None] = mapped_column(String(500), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class SecurityAuditLog(Base):
    __tablename__ = "ide_security_audit_logs"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    user_id: Mapped[str] = mapped_column(String(64), index=True)
    organization_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("ide_organizations.id", ondelete="SET NULL"), nullable=True, index=True
    )
    workspace_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    run_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    event_type: Mapped[str] = mapped_column(String(64), index=True)
    risk_level: Mapped[str] = mapped_column(String(16), default="low")
    tool_name: Mapped[str | None] = mapped_column(String(64), nullable=True)
    target: Mapped[str | None] = mapped_column(String(512), nullable=True)
    allowed: Mapped[bool] = mapped_column(Boolean, default=True)
    reason: Mapped[str | None] = mapped_column(String(500), nullable=True)
    metadata_json: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class CodeChunkRecord(Base):
    __tablename__ = "ide_code_chunks"
    __table_args__ = (
        UniqueConstraint("workspace_id", "chunk_id", "embedding_model", name="uq_ide_chunk_ws_id_model"),
        Index("idx_ide_code_chunks_ws_file", "workspace_id", "file_path"),
        Index("idx_ide_code_chunks_ws_lang", "workspace_id", "language"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    workspace_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("ide_workspaces.id", ondelete="CASCADE"), index=True
    )
    user_id: Mapped[str] = mapped_column(String(64), index=True)
    repo_id: Mapped[str] = mapped_column(String(160), default="default")
    chunk_id: Mapped[str] = mapped_column(String(512), index=True)
    file_path: Mapped[str] = mapped_column(String(512), index=True)
    language: Mapped[str] = mapped_column(String(40), default="unknown", index=True)
    symbol_name: Mapped[str | None] = mapped_column(String(200), nullable=True, index=True)
    symbol_type: Mapped[str] = mapped_column(String(32), default="module_block", index=True)
    parent_symbol: Mapped[str | None] = mapped_column(String(200), nullable=True)
    start_line: Mapped[int] = mapped_column(Integer, default=1)
    end_line: Mapped[int] = mapped_column(Integer, default=1)
    content_hash: Mapped[str] = mapped_column(String(64), index=True)
    index_version: Mapped[int] = mapped_column(Integer, default=1)
    embedding_model: Mapped[str] = mapped_column(String(120), default="lexical-hash-128d", index=True)
    embedding_version: Mapped[str] = mapped_column(String(32), default="1")
    embedding_dim: Mapped[int] = mapped_column(Integer, default=128)
    imports_json: Mapped[list[str]] = mapped_column(JSON, default=list)
    calls_json: Mapped[list[str]] = mapped_column(JSON, default=list)
    snippet: Mapped[str] = mapped_column(Text)
    embedding: Mapped[list[float] | None] = mapped_column(PortableVector(None), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class KnowledgeGraphNode(Base):
    __tablename__ = "ide_kg_nodes"
    __table_args__ = (
        UniqueConstraint("workspace_id", "node_key", name="uq_ide_kg_node_ws_key"),
        Index("idx_ide_kg_nodes_ws_type", "workspace_id", "entity_type"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    workspace_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("ide_workspaces.id", ondelete="CASCADE"), index=True
    )
    user_id: Mapped[str] = mapped_column(String(64), index=True)
    node_key: Mapped[str] = mapped_column(String(512), index=True)
    entity_type: Mapped[str] = mapped_column(String(40), index=True)
    name: Mapped[str] = mapped_column(String(240))
    file_path: Mapped[str | None] = mapped_column(String(512), nullable=True, index=True)
    metadata_json: Mapped[dict] = mapped_column(JSON, default=dict)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class KnowledgeGraphEdge(Base):
    __tablename__ = "ide_kg_edges"
    __table_args__ = (
        Index("idx_ide_kg_edges_ws_src", "workspace_id", "src_key"),
        Index("idx_ide_kg_edges_ws_dst", "workspace_id", "dst_key"),
        Index("idx_ide_kg_edges_ws_rel", "workspace_id", "rel_type"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    workspace_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("ide_workspaces.id", ondelete="CASCADE"), index=True
    )
    user_id: Mapped[str] = mapped_column(String(64), index=True)
    src_key: Mapped[str] = mapped_column(String(512))
    dst_key: Mapped[str] = mapped_column(String(512))
    rel_type: Mapped[str] = mapped_column(String(32))
    is_direct: Mapped[bool] = mapped_column(Boolean, default=True)
    evidence: Mapped[str] = mapped_column(String(512), default="")
    confidence: Mapped[float] = mapped_column(Float, default=1.0)
    metadata_json: Mapped[dict] = mapped_column(JSON, default=dict)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class IndexingJobRecord(Base):
    __tablename__ = "ide_indexing_jobs"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    workspace_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("ide_workspaces.id", ondelete="CASCADE"), index=True
    )
    user_id: Mapped[str] = mapped_column(String(64), index=True)
    status: Mapped[str] = mapped_column(String(24), default="queued", index=True)
    trigger: Mapped[str] = mapped_column(String(32), default="manual")
    embedding_model: Mapped[str] = mapped_column(String(120), default="Xenova/bge-small-en-v1.5")
    embedding_version: Mapped[str] = mapped_column(String(32), default="1-int8")
    index_version: Mapped[int] = mapped_column(Integer, default=1)
    files_total: Mapped[int] = mapped_column(Integer, default=0)
    files_updated: Mapped[int] = mapped_column(Integer, default=0)
    files_removed: Mapped[int] = mapped_column(Integer, default=0)
    chunks_total: Mapped[int] = mapped_column(Integer, default=0)
    graph_nodes: Mapped[int] = mapped_column(Integer, default=0)
    graph_edges: Mapped[int] = mapped_column(Integer, default=0)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class AgentTeamRunRecord(Base):
    __tablename__ = "ide_agent_teams"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    workspace_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("ide_workspaces.id", ondelete="CASCADE"), index=True
    )
    user_id: Mapped[str] = mapped_column(String(64), index=True)
    run_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    workflow_kind: Mapped[str] = mapped_column(String(48), index=True)
    goal: Mapped[str] = mapped_column(Text)
    selected_roles_json: Mapped[list[str]] = mapped_column(JSON, default=list)
    critical_path_json: Mapped[list[str]] = mapped_column(JSON, default=list)
    dag_nodes_json: Mapped[list[dict]] = mapped_column(JSON, default=list)
    status: Mapped[str] = mapped_column(String(24), default="planned", index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class AgentConflictRecord(Base):
    __tablename__ = "ide_agent_conflicts"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    workspace_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("ide_workspaces.id", ondelete="CASCADE"), index=True
    )
    user_id: Mapped[str] = mapped_column(String(64), index=True)
    team_run_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    conflict_type: Mapped[str] = mapped_column(String(48), index=True)
    involved_agents_json: Mapped[list[str]] = mapped_column(JSON, default=list)
    affected_files_json: Mapped[list[str]] = mapped_column(JSON, default=list)
    description: Mapped[str] = mapped_column(Text)
    resolved: Mapped[bool] = mapped_column(Boolean, default=False)
    chosen_proposal_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    chosen_agent_role: Mapped[str | None] = mapped_column(String(64), nullable=True)
    resolution_strategy: Mapped[str] = mapped_column(String(64))
    requires_approval: Mapped[bool] = mapped_column(Boolean, default=False)
    rationale: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class AgentMessageRecord(Base):
    __tablename__ = "ide_agent_messages"
    __table_args__ = (
        Index("idx_ide_agent_msg_ws_task", "workspace_id", "task_id"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    workspace_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("ide_workspaces.id", ondelete="CASCADE"), index=True
    )
    user_id: Mapped[str] = mapped_column(String(64), index=True)
    task_id: Mapped[str] = mapped_column(String(64), index=True)
    correlation_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    sender_role: Mapped[str] = mapped_column(String(64))
    receiver_role: Mapped[str] = mapped_column(String(64))
    message_type: Mapped[str] = mapped_column(String(48), index=True)
    status: Mapped[str] = mapped_column(String(24), default="sent")
    payload_json: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class ResearchTaskRecord(Base):
    __tablename__ = "ide_research_tasks"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    workspace_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("ide_workspaces.id", ondelete="CASCADE"), index=True
    )
    user_id: Mapped[str] = mapped_column(String(64), index=True)
    title: Mapped[str] = mapped_column(String(240))
    query: Mapped[str] = mapped_column(Text)
    problem_category: Mapped[str] = mapped_column(String(48), index=True)
    status: Mapped[str] = mapped_column(String(24), default="completed", index=True)
    selected_agents_json: Mapped[list[str]] = mapped_column(JSON, default=list)
    plan_json: Mapped[list[dict]] = mapped_column(JSON, default=list)
    report_markdown: Mapped[str] = mapped_column(Text, default="")
    limitations_json: Mapped[list[str]] = mapped_column(JSON, default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class ResearchSourceRecord(Base):
    __tablename__ = "ide_research_sources"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    workspace_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("ide_workspaces.id", ondelete="CASCADE"), index=True
    )
    user_id: Mapped[str] = mapped_column(String(64), index=True)
    research_task_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("ide_research_tasks.id", ondelete="CASCADE"), nullable=True, index=True
    )
    source_id: Mapped[str] = mapped_column(String(64), index=True)
    source_type: Mapped[str] = mapped_column(String(32), default="research_paper")
    title: Mapped[str] = mapped_column(String(240))
    authors: Mapped[str] = mapped_column(String(240), default="")
    publication_date: Mapped[str] = mapped_column(String(48), default="")
    source_ref: Mapped[str] = mapped_column(String(512))
    content_hash: Mapped[str] = mapped_column(String(64), index=True)
    citation: Mapped[str] = mapped_column(String(512), default="")
    passages_json: Mapped[list[str]] = mapped_column(JSON, default=list)
    structured_paper_json: Mapped[dict] = mapped_column(JSON, default=dict)
    retrieved_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class ResearchClaimRecord(Base):
    __tablename__ = "ide_research_claims"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    workspace_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("ide_workspaces.id", ondelete="CASCADE"), index=True
    )
    user_id: Mapped[str] = mapped_column(String(64), index=True)
    research_task_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("ide_research_tasks.id", ondelete="CASCADE"), nullable=True, index=True
    )
    source_row_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("ide_research_sources.id", ondelete="SET NULL"), nullable=True, index=True
    )
    claim_text: Mapped[str] = mapped_column(Text)
    claim_kind: Mapped[str] = mapped_column(String(32), default="extracted_fact", index=True)
    confidence: Mapped[float] = mapped_column(Float, default=0.8)
    verified_grounded: Mapped[bool] = mapped_column(Boolean, default=False)
    evidence_passage: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Organization(Base):
    __tablename__ = "ide_organizations"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    name: Mapped[str] = mapped_column(String(160))
    slug: Mapped[str] = mapped_column(String(120), unique=True, index=True)
    owner_user_id: Mapped[str] = mapped_column(String(64), index=True)
    plan_tier: Mapped[str] = mapped_column(String(32), default="free")
    region: Mapped[str] = mapped_column(String(48), default="global-local")
    retention_days: Mapped[int] = mapped_column(Integer, default=90)
    settings_json: Mapped[dict] = mapped_column(JSON, default=dict)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class OrganizationMember(Base):
    __tablename__ = "ide_org_members"
    __table_args__ = (
        UniqueConstraint("organization_id", "user_id", name="uq_ide_org_member_user"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    organization_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("ide_organizations.id", ondelete="CASCADE"), index=True
    )
    user_id: Mapped[str] = mapped_column(String(64), index=True)
    role: Mapped[str] = mapped_column(String(32), default="developer", index=True)
    status: Mapped[str] = mapped_column(String(24), default="active", index=True)
    invited_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class Team(Base):
    __tablename__ = "ide_teams"
    __table_args__ = (
        UniqueConstraint("organization_id", "slug", name="uq_ide_team_org_slug"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    organization_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("ide_organizations.id", ondelete="CASCADE"), index=True
    )
    name: Mapped[str] = mapped_column(String(120))
    slug: Mapped[str] = mapped_column(String(120))
    description: Mapped[str] = mapped_column(String(400), default="")
    created_by: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class TeamMember(Base):
    __tablename__ = "ide_team_members"
    __table_args__ = (
        UniqueConstraint("team_id", "user_id", name="uq_ide_team_member_user"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    team_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("ide_teams.id", ondelete="CASCADE"), index=True
    )
    organization_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("ide_organizations.id", ondelete="CASCADE"), index=True
    )
    user_id: Mapped[str] = mapped_column(String(64), index=True)
    team_role: Mapped[str] = mapped_column(String(24), default="member")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class ExtensionRecord(Base):
    __tablename__ = "ide_extensions"
    __table_args__ = (
        UniqueConstraint("extension_id", "version", name="uq_ide_ext_id_version"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    extension_id: Mapped[str] = mapped_column(String(96), index=True)
    name: Mapped[str] = mapped_column(String(120))
    publisher: Mapped[str] = mapped_column(String(80), index=True)
    version: Mapped[str] = mapped_column(String(32))
    category: Mapped[str] = mapped_column(String(40), index=True)
    description: Mapped[str] = mapped_column(Text)
    risk_level: Mapped[str] = mapped_column(String(16), default="low", index=True)
    requires_approval: Mapped[bool] = mapped_column(Boolean, default=False)
    visibility: Mapped[str] = mapped_column(String(24), default="private", index=True)  # public | organization | private
    owner_user_id: Mapped[str] = mapped_column(String(64), index=True)
    organization_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("ide_organizations.id", ondelete="SET NULL"), nullable=True, index=True
    )
    sha256: Mapped[str] = mapped_column(String(128), default="")
    signature: Mapped[str | None] = mapped_column(String(256), nullable=True)
    signature_verified: Mapped[bool] = mapped_column(Boolean, default=False)
    manifest_json: Mapped[dict] = mapped_column(JSON, default=dict)
    status: Mapped[str] = mapped_column(String(24), default="published", index=True)  # published | quarantined | revoked
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class ExtensionInstallationRecord(Base):
    __tablename__ = "ide_extension_installations"
    __table_args__ = (
        UniqueConstraint("workspace_id", "extension_id", name="uq_ide_ext_install_ws"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    workspace_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("ide_workspaces.id", ondelete="CASCADE"), index=True
    )
    organization_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("ide_organizations.id", ondelete="SET NULL"), nullable=True, index=True
    )
    user_id: Mapped[str] = mapped_column(String(64), index=True)
    extension_record_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("ide_extensions.id", ondelete="CASCADE"), index=True
    )
    extension_id: Mapped[str] = mapped_column(String(96), index=True)
    installed_version: Mapped[str] = mapped_column(String(32))
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    granted_permissions_json: Mapped[list[str]] = mapped_column(JSON, default=list)
    config_json: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class ReasoningSessionRecord(Base):
    """Phase 11 Milestone 11.1 structured non-CoT reasoning session persisted per workspace."""

    __tablename__ = "ide_reasoning_sessions"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    workspace_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("ide_workspaces.id", ondelete="CASCADE"), index=True
    )
    organization_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("ide_organizations.id", ondelete="SET NULL"), nullable=True, index=True
    )
    user_id: Mapped[str] = mapped_column(String(64), index=True)
    run_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("ide_agent_runs.id", ondelete="SET NULL"), nullable=True, index=True
    )
    prompt_summary: Mapped[str] = mapped_column(String(320))
    complexity_tier: Mapped[str] = mapped_column(String(24), default="moderate", index=True)
    complexity_score: Mapped[float] = mapped_column(Float, default=0.35)
    task_type: Mapped[str] = mapped_column(String(64), default="feature_implementation", index=True)
    status: Mapped[str] = mapped_column(String(24), default="active", index=True)
    requires_human_approval: Mapped[bool] = mapped_column(Boolean, default=False)
    uncertainty_level: Mapped[str] = mapped_column(String(16), default="medium", index=True)
    evidence_coverage: Mapped[float] = mapped_column(Float, default=0.0)
    budget_json: Mapped[dict] = mapped_column(JSON, default=dict)
    classification_json: Mapped[dict] = mapped_column(JSON, default=dict)
    artifact_json: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class SecurityFindingRecord(Base):
    """Phase 13 correlated security vulnerability or exposure finding."""

    __tablename__ = "ide_security_findings"
    __table_args__ = (
        UniqueConstraint("workspace_id", "finding_key", name="uq_ide_sec_finding_ws_key"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    workspace_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("ide_workspaces.id", ondelete="CASCADE"), index=True
    )
    organization_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("ide_organizations.id", ondelete="SET NULL"), nullable=True, index=True
    )
    finding_key: Mapped[str] = mapped_column(String(64), index=True)
    engine: Mapped[str] = mapped_column(String(24), index=True)  # sast | dast | sca | iac | secret | prompt_defense
    rule_id: Mapped[str] = mapped_column(String(48), index=True)
    category: Mapped[str] = mapped_column(String(64), index=True)
    severity: Mapped[str] = mapped_column(String(16), index=True)  # critical | high | medium | low | info
    risk_score: Mapped[float] = mapped_column(Float, default=50.0)
    cwe_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    cve_id: Mapped[str | None] = mapped_column(String(48), nullable=True)
    owasp_ref: Mapped[str | None] = mapped_column(String(32), nullable=True)
    file_path: Mapped[str] = mapped_column(String(512))
    line_number: Mapped[int] = mapped_column(Integer, default=1)
    title: Mapped[str] = mapped_column(String(240))
    description: Mapped[str] = mapped_column(Text)
    remediation: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(24), default="open", index=True)  # open | awaiting_approval | remediated | rolled_back | suppressed
    metadata_json: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class SecurityIncidentRecord(Base):
    """Phase 13 structured incident response & forensic containment record."""

    __tablename__ = "ide_security_incidents"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    workspace_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("ide_workspaces.id", ondelete="CASCADE"), index=True
    )
    organization_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("ide_organizations.id", ondelete="SET NULL"), nullable=True, index=True
    )
    reported_by: Mapped[str] = mapped_column(String(64), index=True)
    title: Mapped[str] = mapped_column(String(240))
    severity: Mapped[str] = mapped_column(String(16), default="high", index=True)
    stage: Mapped[str] = mapped_column(String(24), default="detected", index=True)
    trigger_type: Mapped[str] = mapped_column(String(64), default="behavioral_anomaly")
    affected_resources_json: Mapped[list[str]] = mapped_column(JSON, default=list)
    timeline_json: Mapped[list[dict]] = mapped_column(JSON, default=list)
    containment_actions_json: Mapped[list[str]] = mapped_column(JSON, default=list)
    recovery_notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class SecurityPolicyRecord(Base):
    """Phase 13 configurable workspace execution profile, network allowlist, and granular agent policy."""

    __tablename__ = "ide_security_policies"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    workspace_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("ide_workspaces.id", ondelete="CASCADE"), unique=True, index=True
    )
    organization_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("ide_organizations.id", ondelete="SET NULL"), nullable=True, index=True
    )
    sandbox_profile: Mapped[str] = mapped_column(String(32), default="standard_dev")  # strict_sandbox | standard_dev | isolated_audit
    network_allowlist_json: Mapped[list[str]] = mapped_column(JSON, default=list)
    blocked_tools_json: Mapped[list[str]] = mapped_column(JSON, default=list)
    agent_permissions_json: Mapped[dict] = mapped_column(JSON, default=dict)
    revoked_agents_json: Mapped[list[str]] = mapped_column(JSON, default=list)
    block_on_critical_sast: Mapped[bool] = mapped_column(Boolean, default=True)
    block_on_secret_leak: Mapped[bool] = mapped_column(Boolean, default=True)
    prompt_defense_mode: Mapped[str] = mapped_column(String(24), default="strict")
    updated_by: Mapped[str] = mapped_column(String(64), default="system")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class SecurityScanRecord(Base):
    """Phase 13 historical scan & posture benchmark snapshot."""

    __tablename__ = "ide_security_scans"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    workspace_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("ide_workspaces.id", ondelete="CASCADE"), index=True
    )
    user_id: Mapped[str] = mapped_column(String(64), index=True)
    scan_type: Mapped[str] = mapped_column(String(32), default="full")
    files_scanned: Mapped[int] = mapped_column(Integer, default=0)
    posture_score: Mapped[int] = mapped_column(Integer, default=100)
    posture_grade: Mapped[str] = mapped_column(String(4), default="A")
    critical_count: Mapped[int] = mapped_column(Integer, default=0)
    high_count: Mapped[int] = mapped_column(Integer, default=0)
    medium_count: Mapped[int] = mapped_column(Integer, default=0)
    low_count: Mapped[int] = mapped_column(Integer, default=0)
    duration_ms: Mapped[float] = mapped_column(Float, default=0.0)
    summary_json: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class UserSessionRecord(Base):
    """Phase 13 active session/device management, revocation, and MFA verification state."""

    __tablename__ = "ide_user_sessions"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    user_id: Mapped[str] = mapped_column(String(64), index=True)
    session_token_hash: Mapped[str] = mapped_column(String(128), unique=True, index=True)
    device_label: Mapped[str] = mapped_column(String(120), default="IDE Workbench")
    ip_hint: Mapped[str] = mapped_column(String(64), default="local")
    mfa_verified: Mapped[bool] = mapped_column(Boolean, default=False)
    revoked: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class DistributedWorkerRecord(Base):
    """Phase 14 distributed agent pool worker registration and live resource telemetry."""

    __tablename__ = "ide_distributed_workers"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    workspace_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("ide_workspaces.id", ondelete="CASCADE"), index=True
    )
    worker_name: Mapped[str] = mapped_column(String(120), index=True)
    pool_role: Mapped[str] = mapped_column(String(40), index=True)
    execution_location: Mapped[str] = mapped_column(String(24), default="local")  # local | remote | cloud
    capabilities_json: Mapped[list[str]] = mapped_column(JSON, default=list)
    cpu_pct: Mapped[float] = mapped_column(Float, default=12.0)
    ram_mb: Mapped[int] = mapped_column(Integer, default=2048)
    gpu_available: Mapped[bool] = mapped_column(Boolean, default=False)
    active_tasks: Mapped[int] = mapped_column(Integer, default=0)
    max_concurrency: Mapped[int] = mapped_column(Integer, default=2)
    latency_ms: Mapped[float] = mapped_column(Float, default=15.0)
    health_status: Mapped[str] = mapped_column(String(24), default="healthy", index=True)
    last_heartbeat_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class DistributedTaskRecord(Base):
    """Phase 14 idempotent distributed task queue entry with retries and dead-letter queue status."""

    __tablename__ = "ide_distributed_tasks"
    __table_args__ = (
        UniqueConstraint("workspace_id", "idempotency_key", name="uq_ide_dist_task_ws_idem"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    workspace_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("ide_workspaces.id", ondelete="CASCADE"), index=True
    )
    user_id: Mapped[str] = mapped_column(String(64), index=True)
    idempotency_key: Mapped[str] = mapped_column(String(64), index=True)
    title: Mapped[str] = mapped_column(String(240))
    pool_role: Mapped[str] = mapped_column(String(40), index=True)
    execution_target: Mapped[str] = mapped_column(String(32), default="local")
    assigned_worker_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    priority: Mapped[int] = mapped_column(Integer, default=50, index=True)
    status: Mapped[str] = mapped_column(String(24), default="queued", index=True)  # queued | running | completed | failed | dlq | cancelled
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    max_retries: Mapped[int] = mapped_column(Integer, default=2)
    estimated_cost_usd: Mapped[float] = mapped_column(Float, default=0.0)
    scheduled_reason: Mapped[str] = mapped_column(Text, default="")
    payload_json: Mapped[dict] = mapped_column(JSON, default=dict)
    result_json: Mapped[dict] = mapped_column(JSON, default=dict)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class CloudEnvironmentRecord(Base):
    """Phase 14 isolated cloud/remote execution environment."""

    __tablename__ = "ide_cloud_environments"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    workspace_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("ide_workspaces.id", ondelete="CASCADE"), index=True
    )
    user_id: Mapped[str] = mapped_column(String(64), index=True)
    name: Mapped[str] = mapped_column(String(120))
    runtime_image: Mapped[str] = mapped_column(String(120), default="python:3.12-slim")
    cpu_cores: Mapped[int] = mapped_column(Integer, default=2)
    memory_mb: Mapped[int] = mapped_column(Integer, default=2048)
    status: Mapped[str] = mapped_column(String(24), default="running", index=True)  # running | stopped | terminated
    sandbox_profile: Mapped[str] = mapped_column(String(32), default="strict_sandbox")
    logs_json: Mapped[list[str]] = mapped_column(JSON, default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class WorkspaceBudgetRecord(Base):
    """Phase 14 hard infrastructure & model cost ceiling per workspace."""

    __tablename__ = "ide_workspace_budgets"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    workspace_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("ide_workspaces.id", ondelete="CASCADE"), unique=True, index=True
    )
    monthly_limit_usd: Mapped[float] = mapped_column(Float, default=10.0)
    spent_usd: Mapped[float] = mapped_column(Float, default=0.0)
    hard_enforce: Mapped[bool] = mapped_column(Boolean, default=True)
    alert_threshold_pct: Mapped[int] = mapped_column(Integer, default=80)
    updated_by: Mapped[str] = mapped_column(String(64), default="system")
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class PlatformEventRecord(Base):
    """Phase 14/15 versioned typed event persistence powering Event Replay & Notification Center."""

    __tablename__ = "ide_platform_events"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    workspace_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("ide_workspaces.id", ondelete="CASCADE"), nullable=True, index=True
    )
    user_id: Mapped[str] = mapped_column(String(64), index=True)
    event_type: Mapped[str] = mapped_column(String(64), index=True)
    schema_version: Mapped[str] = mapped_column(String(16), default="v1")
    severity: Mapped[str] = mapped_column(String(16), default="info", index=True)  # info | warning | critical | approval
    read: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    title: Mapped[str] = mapped_column(String(200))
    payload_json: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class UserPreferenceRecord(Base):
    """Phase 15 explicit developer personalization, accessibility, layout & workflow preferences."""

    __tablename__ = "ide_user_preferences"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    user_id: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    preferred_language: Mapped[str] = mapped_column(String(40), default="TypeScript")
    preferred_framework: Mapped[str] = mapped_column(String(40), default="Next.js + FastAPI")
    coding_style: Mapped[str] = mapped_column(String(40), default="clean_modular")
    preferred_model_id: Mapped[str | None] = mapped_column(String(120), nullable=True)
    theme_variant: Mapped[str] = mapped_column(String(32), default="system")
    font_size: Mapped[int] = mapped_column(Integer, default=14)
    high_contrast: Mapped[bool] = mapped_column(Boolean, default=False)
    reduced_motion: Mapped[bool] = mapped_column(Boolean, default=False)
    voice_enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    layout_json: Mapped[dict] = mapped_column(JSON, default=dict)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class MCPServerRecord(Base):
    """Phase 6 MCP server configuration with explicit per-tool allow-list."""

    __tablename__ = "ide_mcp_servers"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    workspace_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("ide_workspaces.id", ondelete="CASCADE"), index=True
    )
    owner_user_id: Mapped[str] = mapped_column(String(64), index=True)
    name: Mapped[str] = mapped_column(String(120))
    transport: Mapped[str] = mapped_column(String(24), default="http")  # http | stdio
    endpoint_or_command: Mapped[str] = mapped_column(String(500))
    args_json: Mapped[list] = mapped_column(JSON, default=list)
    allowed_tools_json: Mapped[list] = mapped_column(JSON, default=list)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)
