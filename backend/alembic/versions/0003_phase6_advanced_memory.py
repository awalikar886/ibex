"""Phase 6 Milestone 6.1 advanced cognitive memory layers and relationship links."""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = "0003_phase6_advanced_memory"
down_revision = "0002_phase2_rag_and_graph"
branch_labels = None
depends_on = None


def _has_column(table_name: str, column_name: str) -> bool:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    if not insp.has_table(table_name):
        return False
    return any(col["name"] == column_name for col in insp.get_columns(table_name))


def _has_index(table_name: str, index_name: str) -> bool:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    if not insp.has_table(table_name):
        return False
    return any(ix["name"] == index_name for ix in insp.get_indexes(table_name))


def upgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)

    columns = [
        ("memory_layer", sa.String(length=24), False, "semantic"),
        ("importance", sa.Float(), False, "1.0"),
        ("confidence", sa.Float(), False, "0.8"),
        ("verified_fact", sa.Boolean(), False, "0"),
        ("version", sa.Integer(), False, "1"),
        ("provenance", sa.String(length=120), False, "hermes"),
        ("superseded_by", sa.String(length=36), True, None),
        ("metadata_json", sa.JSON(), True, None),
        ("expires_at", sa.DateTime(timezone=True), True, None),
    ]
    for col_name, col_type, nullable, server_def in columns:
        if not _has_column("ide_memory_entries", col_name):
            op.add_column(
                "ide_memory_entries",
                sa.Column(col_name, col_type, nullable=nullable, server_default=server_def),
            )

    if not _has_index("ide_memory_entries", "idx_ide_memory_ws_layer_cat"):
        op.create_index("idx_ide_memory_ws_layer_cat", "ide_memory_entries", ["workspace_id", "memory_layer", "category"])

    if not insp.has_table("ide_memory_links"):
        op.create_table(
            "ide_memory_links",
            sa.Column("id", sa.String(length=36), primary_key=True),
            sa.Column("workspace_id", sa.String(length=36), sa.ForeignKey("ide_workspaces.id", ondelete="CASCADE"), nullable=True),
            sa.Column("user_id", sa.String(length=64), nullable=False),
            sa.Column("src_memory_id", sa.String(length=36), sa.ForeignKey("ide_memory_entries.id", ondelete="CASCADE"), nullable=False),
            sa.Column("dst_memory_id", sa.String(length=36), sa.ForeignKey("ide_memory_entries.id", ondelete="CASCADE"), nullable=False),
            sa.Column("rel_type", sa.String(length=32), nullable=False, server_default="relates_to"),
            sa.Column("weight", sa.Float(), nullable=False, server_default="1.0"),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        )
    if not _has_index("ide_memory_links", "idx_ide_mem_link_ws_src"):
        op.create_index("idx_ide_mem_link_ws_src", "ide_memory_links", ["workspace_id", "src_memory_id"])
    if not _has_index("ide_memory_links", "idx_ide_mem_link_ws_dst"):
        op.create_index("idx_ide_mem_link_ws_dst", "ide_memory_links", ["workspace_id", "dst_memory_id"])


def downgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    if insp.has_table("ide_memory_links"):
        if _has_index("ide_memory_links", "idx_ide_mem_link_ws_dst"):
            op.drop_index("idx_ide_mem_link_ws_dst", table_name="ide_memory_links")
        if _has_index("ide_memory_links", "idx_ide_mem_link_ws_src"):
            op.drop_index("idx_ide_mem_link_ws_src", table_name="ide_memory_links")
        op.drop_table("ide_memory_links")
    if _has_index("ide_memory_entries", "idx_ide_memory_ws_layer_cat"):
        op.drop_index("idx_ide_memory_ws_layer_cat", table_name="ide_memory_entries")
    with op.batch_alter_table("ide_memory_entries", recreate="always") as batch_op:
        for col_name in (
            "expires_at",
            "metadata_json",
            "superseded_by",
            "provenance",
            "version",
            "verified_fact",
            "confidence",
            "importance",
            "memory_layer",
        ):
            if _has_column("ide_memory_entries", col_name):
                batch_op.drop_column(col_name)
