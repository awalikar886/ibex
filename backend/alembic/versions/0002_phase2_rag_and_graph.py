"""Phase 2: Code chunk pgvector storage, Knowledge Graph nodes/edges, and indexing jobs.

Revision ID: 0002_phase2_rag_and_graph
Revises: 0001_phase1_durable
Create Date: 2026-12-25
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "0002_phase2_rag_and_graph"
down_revision = "0001_phase1_durable"
branch_labels = None
depends_on = None


def upgrade() -> None:
    from app.db import Base
    import app.models  # noqa: F401

    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        try:
            op.execute(sa.text("CREATE EXTENSION IF NOT EXISTS vector"))
        except Exception:
            pass
    Base.metadata.create_all(bind=bind)

    if bind.dialect.name == "postgresql":
        # Create partial HNSW cosine indexes for default embedding dimensions (384 & 768)
        for dim in (384, 768):
            try:
                op.execute(
                    sa.text(
                        f"CREATE INDEX IF NOT EXISTS idx_ide_chunks_hnsw_{dim} "
                        f"ON ide_code_chunks USING hnsw ((embedding::vector({dim})) vector_cosine_ops) "
                        f"WHERE embedding_dim = {dim}"
                    )
                )
            except Exception:
                pass


def downgrade() -> None:
    bind = op.get_bind()
    for tbl in ("ide_indexing_jobs", "ide_kg_edges", "ide_kg_nodes", "ide_code_chunks"):
        insp = sa.inspect(bind)
        if insp.has_table(tbl):
            op.drop_table(tbl)
