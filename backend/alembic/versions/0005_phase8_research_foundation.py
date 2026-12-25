"""Phase 8 Milestone 8.1 research lab tasks, ingested sources/papers, and citation-grounded claims."""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = "0005_phase8_research"
down_revision = "0004_phase7_collaboration"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)

    if not insp.has_table("ide_research_tasks"):
        op.create_table(
            "ide_research_tasks",
            sa.Column("id", sa.String(length=36), primary_key=True),
            sa.Column("workspace_id", sa.String(length=36), sa.ForeignKey("ide_workspaces.id", ondelete="CASCADE"), nullable=False),
            sa.Column("user_id", sa.String(length=64), nullable=False),
            sa.Column("title", sa.String(length=240), nullable=False),
            sa.Column("query", sa.Text(), nullable=False),
            sa.Column("problem_category", sa.String(length=48), nullable=False),
            sa.Column("status", sa.String(length=24), nullable=False, server_default="completed"),
            sa.Column("selected_agents_json", sa.JSON(), nullable=True),
            sa.Column("plan_json", sa.JSON(), nullable=True),
            sa.Column("report_markdown", sa.Text(), nullable=False, server_default=""),
            sa.Column("limitations_json", sa.JSON(), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        )
        op.create_index("ix_ide_research_tasks_workspace_id", "ide_research_tasks", ["workspace_id"])
        op.create_index("ix_ide_research_tasks_user_id", "ide_research_tasks", ["user_id"])

    if not insp.has_table("ide_research_sources"):
        op.create_table(
            "ide_research_sources",
            sa.Column("id", sa.String(length=36), primary_key=True),
            sa.Column("workspace_id", sa.String(length=36), sa.ForeignKey("ide_workspaces.id", ondelete="CASCADE"), nullable=False),
            sa.Column("user_id", sa.String(length=64), nullable=False),
            sa.Column("research_task_id", sa.String(length=36), sa.ForeignKey("ide_research_tasks.id", ondelete="CASCADE"), nullable=True),
            sa.Column("source_id", sa.String(length=64), nullable=False),
            sa.Column("source_type", sa.String(length=32), nullable=False, server_default="research_paper"),
            sa.Column("title", sa.String(length=240), nullable=False),
            sa.Column("authors", sa.String(length=240), nullable=False, server_default=""),
            sa.Column("publication_date", sa.String(length=48), nullable=False, server_default=""),
            sa.Column("source_ref", sa.String(length=512), nullable=False),
            sa.Column("content_hash", sa.String(length=64), nullable=False),
            sa.Column("citation", sa.String(length=512), nullable=False, server_default=""),
            sa.Column("passages_json", sa.JSON(), nullable=True),
            sa.Column("structured_paper_json", sa.JSON(), nullable=True),
            sa.Column("retrieved_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        )
        op.create_index("ix_ide_research_sources_workspace_id", "ide_research_sources", ["workspace_id"])

    if not insp.has_table("ide_research_claims"):
        op.create_table(
            "ide_research_claims",
            sa.Column("id", sa.String(length=36), primary_key=True),
            sa.Column("workspace_id", sa.String(length=36), sa.ForeignKey("ide_workspaces.id", ondelete="CASCADE"), nullable=False),
            sa.Column("user_id", sa.String(length=64), nullable=False),
            sa.Column("research_task_id", sa.String(length=36), sa.ForeignKey("ide_research_tasks.id", ondelete="CASCADE"), nullable=True),
            sa.Column("source_row_id", sa.String(length=36), sa.ForeignKey("ide_research_sources.id", ondelete="SET NULL"), nullable=True),
            sa.Column("claim_text", sa.Text(), nullable=False),
            sa.Column("claim_kind", sa.String(length=32), nullable=False, server_default="extracted_fact"),
            sa.Column("confidence", sa.Float(), nullable=False, server_default="0.8"),
            sa.Column("verified_grounded", sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column("evidence_passage", sa.Text(), nullable=False, server_default=""),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        )
        op.create_index("ix_ide_research_claims_workspace_id", "ide_research_claims", ["workspace_id"])


def downgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    for tbl in ("ide_research_claims", "ide_research_sources", "ide_research_tasks"):
        if insp.has_table(tbl):
            op.drop_table(tbl)
