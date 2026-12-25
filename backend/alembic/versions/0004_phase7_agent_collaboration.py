"""Phase 7 Milestone 7.1 agent team workflows, protocol messages, and conflict resolution audit."""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = "0004_phase7_collaboration"
down_revision = "0003_phase6_advanced_memory"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)

    if not insp.has_table("ide_agent_teams"):
        op.create_table(
            "ide_agent_teams",
            sa.Column("id", sa.String(length=36), primary_key=True),
            sa.Column("workspace_id", sa.String(length=36), sa.ForeignKey("ide_workspaces.id", ondelete="CASCADE"), nullable=False),
            sa.Column("user_id", sa.String(length=64), nullable=False),
            sa.Column("run_id", sa.String(length=36), nullable=True),
            sa.Column("workflow_kind", sa.String(length=48), nullable=False),
            sa.Column("goal", sa.Text(), nullable=False),
            sa.Column("selected_roles_json", sa.JSON(), nullable=True),
            sa.Column("critical_path_json", sa.JSON(), nullable=True),
            sa.Column("dag_nodes_json", sa.JSON(), nullable=True),
            sa.Column("status", sa.String(length=24), nullable=False, server_default="planned"),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        )
        op.create_index("ix_ide_agent_teams_workspace_id", "ide_agent_teams", ["workspace_id"])
        op.create_index("ix_ide_agent_teams_user_id", "ide_agent_teams", ["user_id"])

    if not insp.has_table("ide_agent_conflicts"):
        op.create_table(
            "ide_agent_conflicts",
            sa.Column("id", sa.String(length=36), primary_key=True),
            sa.Column("workspace_id", sa.String(length=36), sa.ForeignKey("ide_workspaces.id", ondelete="CASCADE"), nullable=False),
            sa.Column("user_id", sa.String(length=64), nullable=False),
            sa.Column("team_run_id", sa.String(length=36), nullable=True),
            sa.Column("conflict_type", sa.String(length=48), nullable=False),
            sa.Column("involved_agents_json", sa.JSON(), nullable=True),
            sa.Column("affected_files_json", sa.JSON(), nullable=True),
            sa.Column("description", sa.Text(), nullable=False),
            sa.Column("resolved", sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column("chosen_proposal_id", sa.String(length=64), nullable=True),
            sa.Column("chosen_agent_role", sa.String(length=64), nullable=True),
            sa.Column("resolution_strategy", sa.String(length=64), nullable=False),
            sa.Column("requires_approval", sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column("rationale", sa.Text(), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        )
        op.create_index("ix_ide_agent_conflicts_workspace_id", "ide_agent_conflicts", ["workspace_id"])

    if not insp.has_table("ide_agent_messages"):
        op.create_table(
            "ide_agent_messages",
            sa.Column("id", sa.String(length=36), primary_key=True),
            sa.Column("workspace_id", sa.String(length=36), sa.ForeignKey("ide_workspaces.id", ondelete="CASCADE"), nullable=False),
            sa.Column("user_id", sa.String(length=64), nullable=False),
            sa.Column("task_id", sa.String(length=64), nullable=False),
            sa.Column("correlation_id", sa.String(length=64), nullable=True),
            sa.Column("sender_role", sa.String(length=64), nullable=False),
            sa.Column("receiver_role", sa.String(length=64), nullable=False),
            sa.Column("message_type", sa.String(length=48), nullable=False),
            sa.Column("status", sa.String(length=24), nullable=False, server_default="sent"),
            sa.Column("payload_json", sa.JSON(), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        )
        op.create_index("idx_ide_agent_msg_ws_task", "ide_agent_messages", ["workspace_id", "task_id"])


def downgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    for tbl in ("ide_agent_messages", "ide_agent_conflicts", "ide_agent_teams"):
        if insp.has_table(tbl):
            op.drop_table(tbl)
