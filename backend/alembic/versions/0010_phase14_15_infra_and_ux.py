"""Phase 14 & Phase 15 distributed workers, task queue, cloud environments, budgets, events, and UX preferences."""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = "0010_phase14_15_infra_ux"
down_revision = "0009_phase13_cybersecurity"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)

    if not insp.has_table("ide_distributed_workers"):
        op.create_table(
            "ide_distributed_workers",
            sa.Column("id", sa.String(length=36), primary_key=True),
            sa.Column("workspace_id", sa.String(length=36), sa.ForeignKey("ide_workspaces.id", ondelete="CASCADE"), nullable=False),
            sa.Column("worker_name", sa.String(length=120), nullable=False),
            sa.Column("pool_role", sa.String(length=40), nullable=False),
            sa.Column("execution_location", sa.String(length=24), nullable=False, server_default="local"),
            sa.Column("capabilities_json", sa.JSON(), nullable=True),
            sa.Column("cpu_pct", sa.Float(), nullable=False, server_default="12"),
            sa.Column("ram_mb", sa.Integer(), nullable=False, server_default="2048"),
            sa.Column("gpu_available", sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column("active_tasks", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("max_concurrency", sa.Integer(), nullable=False, server_default="2"),
            sa.Column("latency_ms", sa.Float(), nullable=False, server_default="15"),
            sa.Column("health_status", sa.String(length=24), nullable=False, server_default="healthy"),
            sa.Column("last_heartbeat_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        )
        op.create_index("ix_ide_dist_workers_ws", "ide_distributed_workers", ["workspace_id"])

    if not insp.has_table("ide_distributed_tasks"):
        op.create_table(
            "ide_distributed_tasks",
            sa.Column("id", sa.String(length=36), primary_key=True),
            sa.Column("workspace_id", sa.String(length=36), sa.ForeignKey("ide_workspaces.id", ondelete="CASCADE"), nullable=False),
            sa.Column("user_id", sa.String(length=64), nullable=False),
            sa.Column("idempotency_key", sa.String(length=64), nullable=False),
            sa.Column("title", sa.String(length=240), nullable=False),
            sa.Column("pool_role", sa.String(length=40), nullable=False),
            sa.Column("execution_target", sa.String(length=32), nullable=False, server_default="local"),
            sa.Column("assigned_worker_id", sa.String(length=36), nullable=True),
            sa.Column("priority", sa.Integer(), nullable=False, server_default="50"),
            sa.Column("status", sa.String(length=24), nullable=False, server_default="queued"),
            sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("max_retries", sa.Integer(), nullable=False, server_default="2"),
            sa.Column("estimated_cost_usd", sa.Float(), nullable=False, server_default="0"),
            sa.Column("scheduled_reason", sa.Text(), nullable=False, server_default=""),
            sa.Column("payload_json", sa.JSON(), nullable=True),
            sa.Column("result_json", sa.JSON(), nullable=True),
            sa.Column("error_message", sa.Text(), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
            sa.UniqueConstraint("workspace_id", "idempotency_key", name="uq_ide_dist_task_ws_idem"),
        )
        op.create_index("ix_ide_dist_tasks_ws", "ide_distributed_tasks", ["workspace_id"])

    if not insp.has_table("ide_cloud_environments"):
        op.create_table(
            "ide_cloud_environments",
            sa.Column("id", sa.String(length=36), primary_key=True),
            sa.Column("workspace_id", sa.String(length=36), sa.ForeignKey("ide_workspaces.id", ondelete="CASCADE"), nullable=False),
            sa.Column("user_id", sa.String(length=64), nullable=False),
            sa.Column("name", sa.String(length=120), nullable=False),
            sa.Column("runtime_image", sa.String(length=120), nullable=False, server_default="python:3.12-slim"),
            sa.Column("cpu_cores", sa.Integer(), nullable=False, server_default="2"),
            sa.Column("memory_mb", sa.Integer(), nullable=False, server_default="2048"),
            sa.Column("status", sa.String(length=24), nullable=False, server_default="running"),
            sa.Column("sandbox_profile", sa.String(length=32), nullable=False, server_default="strict_sandbox"),
            sa.Column("logs_json", sa.JSON(), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        )

    if not insp.has_table("ide_workspace_budgets"):
        op.create_table(
            "ide_workspace_budgets",
            sa.Column("id", sa.String(length=36), primary_key=True),
            sa.Column("workspace_id", sa.String(length=36), sa.ForeignKey("ide_workspaces.id", ondelete="CASCADE"), nullable=False, unique=True),
            sa.Column("monthly_limit_usd", sa.Float(), nullable=False, server_default="10"),
            sa.Column("spent_usd", sa.Float(), nullable=False, server_default="0"),
            sa.Column("hard_enforce", sa.Boolean(), nullable=False, server_default=sa.true()),
            sa.Column("alert_threshold_pct", sa.Integer(), nullable=False, server_default="80"),
            sa.Column("updated_by", sa.String(length=64), nullable=False, server_default="system"),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        )

    if not insp.has_table("ide_platform_events"):
        op.create_table(
            "ide_platform_events",
            sa.Column("id", sa.String(length=36), primary_key=True),
            sa.Column("workspace_id", sa.String(length=36), sa.ForeignKey("ide_workspaces.id", ondelete="CASCADE"), nullable=True),
            sa.Column("user_id", sa.String(length=64), nullable=False),
            sa.Column("event_type", sa.String(length=64), nullable=False),
            sa.Column("schema_version", sa.String(length=16), nullable=False, server_default="v1"),
            sa.Column("severity", sa.String(length=16), nullable=False, server_default="info"),
            sa.Column("read", sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column("title", sa.String(length=200), nullable=False),
            sa.Column("payload_json", sa.JSON(), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        )
        op.create_index("ix_ide_platform_events_user", "ide_platform_events", ["user_id"])

    if not insp.has_table("ide_user_preferences"):
        op.create_table(
            "ide_user_preferences",
            sa.Column("id", sa.String(length=36), primary_key=True),
            sa.Column("user_id", sa.String(length=64), nullable=False, unique=True),
            sa.Column("preferred_language", sa.String(length=40), nullable=False, server_default="TypeScript"),
            sa.Column("preferred_framework", sa.String(length=40), nullable=False, server_default="Next.js + FastAPI"),
            sa.Column("coding_style", sa.String(length=40), nullable=False, server_default="clean_modular"),
            sa.Column("preferred_model_id", sa.String(length=120), nullable=True),
            sa.Column("theme_variant", sa.String(length=32), nullable=False, server_default="system"),
            sa.Column("font_size", sa.Integer(), nullable=False, server_default="14"),
            sa.Column("high_contrast", sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column("reduced_motion", sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column("voice_enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
            sa.Column("layout_json", sa.JSON(), nullable=True),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        )


def downgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    for tbl in (
        "ide_user_preferences",
        "ide_platform_events",
        "ide_workspace_budgets",
        "ide_cloud_environments",
        "ide_distributed_tasks",
        "ide_distributed_workers",
    ):
        if insp.has_table(tbl):
            op.drop_table(tbl)
