"""Phase 11 Milestone 11.1 structured reasoning session storage."""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = "0008_phase11_reasoning"
down_revision = "0007_phase10_extensions"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)

    if not insp.has_table("ide_reasoning_sessions"):
        op.create_table(
            "ide_reasoning_sessions",
            sa.Column("id", sa.String(length=36), primary_key=True),
            sa.Column("workspace_id", sa.String(length=36), sa.ForeignKey("ide_workspaces.id", ondelete="CASCADE"), nullable=False),
            sa.Column("organization_id", sa.String(length=36), sa.ForeignKey("ide_organizations.id", ondelete="SET NULL"), nullable=True),
            sa.Column("user_id", sa.String(length=64), nullable=False),
            sa.Column("run_id", sa.String(length=36), sa.ForeignKey("ide_agent_runs.id", ondelete="SET NULL"), nullable=True),
            sa.Column("prompt_summary", sa.String(length=320), nullable=False),
            sa.Column("complexity_tier", sa.String(length=24), nullable=False, server_default="moderate"),
            sa.Column("complexity_score", sa.Float(), nullable=False, server_default="0.35"),
            sa.Column("task_type", sa.String(length=64), nullable=False, server_default="feature_implementation"),
            sa.Column("status", sa.String(length=24), nullable=False, server_default="active"),
            sa.Column("requires_human_approval", sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column("uncertainty_level", sa.String(length=16), nullable=False, server_default="medium"),
            sa.Column("evidence_coverage", sa.Float(), nullable=False, server_default="0"),
            sa.Column("budget_json", sa.JSON(), nullable=True),
            sa.Column("classification_json", sa.JSON(), nullable=True),
            sa.Column("artifact_json", sa.JSON(), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        )
        op.create_index("ix_ide_reasoning_sessions_workspace_id", "ide_reasoning_sessions", ["workspace_id"])
        op.create_index("ix_ide_reasoning_sessions_complexity_tier", "ide_reasoning_sessions", ["complexity_tier"])
        op.create_index("ix_ide_reasoning_sessions_status", "ide_reasoning_sessions", ["status"])


def downgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    if insp.has_table("ide_reasoning_sessions"):
        op.drop_table("ide_reasoning_sessions")
