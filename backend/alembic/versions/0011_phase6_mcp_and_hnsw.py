"""Phase 6: MCP server allow-list registry and measured pgvector HNSW cosine indexes.

Revision ID: 0011_phase6_mcp_hnsw
Revises: 0010_phase14_15_infra_ux
Create Date: 2026-12-26
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = "0011_phase6_mcp_hnsw"
down_revision = "0010_phase14_15_infra_ux"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)

    if not insp.has_table("ide_mcp_servers"):
        op.create_table(
            "ide_mcp_servers",
            sa.Column("id", sa.String(length=36), primary_key=True),
            sa.Column(
                "workspace_id",
                sa.String(length=36),
                sa.ForeignKey("ide_workspaces.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("owner_user_id", sa.String(length=64), nullable=False),
            sa.Column("name", sa.String(length=120), nullable=False),
            sa.Column("transport", sa.String(length=24), nullable=False, server_default="http"),
            sa.Column("endpoint_or_command", sa.String(length=500), nullable=False),
            sa.Column("args_json", sa.JSON(), nullable=True),
            sa.Column("allowed_tools_json", sa.JSON(), nullable=True),
            sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        )
        op.create_index("ix_ide_mcp_servers_workspace", "ide_mcp_servers", ["workspace_id"])
        op.create_index("ix_ide_mcp_servers_owner", "ide_mcp_servers", ["owner_user_id"])

    if insp.has_table("ide_approval_requests"):
        cols = {c["name"]: c for c in insp.get_columns("ide_approval_requests")}
        if cols.get("run_id") and not cols["run_id"].get("nullable", True):
            with op.batch_alter_table("ide_approval_requests") as batch_op:
                batch_op.alter_column("run_id", existing_type=sa.String(length=36), nullable=True)

    if bind.dialect.name == "postgresql":
        try:
            op.execute(sa.text("CREATE EXTENSION IF NOT EXISTS vector"))
        except Exception:
            pass
        # Create HNSW cosine indexes (m=16, ef_construction=64) across measured embedding dimensions
        for dim in (128, 384, 768, 1536):
            try:
                op.execute(
                    sa.text(
                        f"CREATE INDEX IF NOT EXISTS idx_ide_chunks_hnsw_{dim} "
                        f"ON ide_code_chunks USING hnsw ((embedding::vector({dim})) vector_cosine_ops) "
                        f"WITH (m = 16, ef_construction = 64) "
                        f"WHERE embedding_dim = {dim}"
                    )
                )
            except Exception:
                pass


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        for dim in (128, 384, 768, 1536):
            try:
                op.execute(sa.text(f"DROP INDEX IF EXISTS idx_ide_chunks_hnsw_{dim}"))
            except Exception:
                pass
    insp = sa.inspect(bind)
    if insp.has_table("ide_mcp_servers"):
        op.drop_table("ide_mcp_servers")
