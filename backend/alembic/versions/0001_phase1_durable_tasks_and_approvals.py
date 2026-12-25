"""Phase 1: Durable tasks, worker leases, approval hashes, and expiration.

Revision ID: 0001_phase1_durable
Revises:
Create Date: 2026-12-25
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "0001_phase1_durable"
down_revision = None
branch_labels = None
depends_on = None


def _has_column(table_name: str, column_name: str) -> bool:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    if not insp.has_table(table_name):
        return True
    return any(col["name"] == column_name for col in insp.get_columns(table_name))


def upgrade() -> None:
    from app.db import Base
    import app.models  # noqa: F401

    bind = op.get_bind()
    Base.metadata.create_all(bind=bind)

    run_columns = [
        ("progress_percent", sa.Integer(), "0"),
        ("current_step_title", sa.String(200), None),
        ("worker_id", sa.String(120), None),
        ("lease_expires_at", sa.DateTime(timezone=True), None),
        ("cancel_requested", sa.Boolean(), "0"),
        ("retry_count", sa.Integer(), "0"),
        ("timeout_seconds", sa.Integer(), "900"),
        ("started_at", sa.DateTime(timezone=True), None),
    ]
    for name, col_type, server_def in run_columns:
        if not _has_column("ide_agent_runs", name):
            op.add_column("ide_agent_runs", sa.Column(name, col_type, nullable=True, server_default=server_def))

    approval_columns = [
        ("workspace_id", sa.String(36), None),
        ("operation_hash", sa.String(64), None),
        ("expires_at", sa.DateTime(timezone=True), None),
    ]
    for name, col_type, _ in approval_columns:
        if not _has_column("ide_approval_requests", name):
            op.add_column("ide_approval_requests", sa.Column(name, col_type, nullable=True))


def downgrade() -> None:
    for col in ("expires_at", "operation_hash", "workspace_id"):
        if _has_column("ide_approval_requests", col):
            op.drop_column("ide_approval_requests", col)
    for col in ("started_at", "timeout_seconds", "retry_count", "cancel_requested", "lease_expires_at", "worker_id", "current_step_title", "progress_percent"):
        if _has_column("ide_agent_runs", col):
            op.drop_column("ide_agent_runs", col)
