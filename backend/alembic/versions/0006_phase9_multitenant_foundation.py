"""Phase 9 Milestone 9.1 multi-tenant organizations, teams, memberships, and workspace tenant scope."""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = "0006_phase9_multitenant"
down_revision = "0005_phase8_research"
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

    if not insp.has_table("ide_organizations"):
        op.create_table(
            "ide_organizations",
            sa.Column("id", sa.String(length=36), primary_key=True),
            sa.Column("name", sa.String(length=160), nullable=False),
            sa.Column("slug", sa.String(length=120), nullable=False, unique=True),
            sa.Column("owner_user_id", sa.String(length=64), nullable=False),
            sa.Column("plan_tier", sa.String(length=32), nullable=False, server_default="free"),
            sa.Column("region", sa.String(length=48), nullable=False, server_default="global-local"),
            sa.Column("retention_days", sa.Integer(), nullable=False, server_default="90"),
            sa.Column("settings_json", sa.JSON(), nullable=True),
            sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        )
        op.create_index("ix_ide_organizations_owner_user_id", "ide_organizations", ["owner_user_id"])

    if not insp.has_table("ide_org_members"):
        op.create_table(
            "ide_org_members",
            sa.Column("id", sa.String(length=36), primary_key=True),
            sa.Column("organization_id", sa.String(length=36), sa.ForeignKey("ide_organizations.id", ondelete="CASCADE"), nullable=False),
            sa.Column("user_id", sa.String(length=64), nullable=False),
            sa.Column("role", sa.String(length=32), nullable=False, server_default="developer"),
            sa.Column("status", sa.String(length=24), nullable=False, server_default="active"),
            sa.Column("invited_by", sa.String(length=64), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
            sa.UniqueConstraint("organization_id", "user_id", name="uq_ide_org_member_user"),
        )
        op.create_index("ix_ide_org_members_user_id", "ide_org_members", ["user_id"])

    if not insp.has_table("ide_teams"):
        op.create_table(
            "ide_teams",
            sa.Column("id", sa.String(length=36), primary_key=True),
            sa.Column("organization_id", sa.String(length=36), sa.ForeignKey("ide_organizations.id", ondelete="CASCADE"), nullable=False),
            sa.Column("name", sa.String(length=120), nullable=False),
            sa.Column("slug", sa.String(length=120), nullable=False),
            sa.Column("description", sa.String(length=400), nullable=False, server_default=""),
            sa.Column("created_by", sa.String(length=64), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
            sa.UniqueConstraint("organization_id", "slug", name="uq_ide_team_org_slug"),
        )

    if not insp.has_table("ide_team_members"):
        op.create_table(
            "ide_team_members",
            sa.Column("id", sa.String(length=36), primary_key=True),
            sa.Column("team_id", sa.String(length=36), sa.ForeignKey("ide_teams.id", ondelete="CASCADE"), nullable=False),
            sa.Column("organization_id", sa.String(length=36), sa.ForeignKey("ide_organizations.id", ondelete="CASCADE"), nullable=False),
            sa.Column("user_id", sa.String(length=64), nullable=False),
            sa.Column("team_role", sa.String(length=24), nullable=False, server_default="member"),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.UniqueConstraint("team_id", "user_id", name="uq_ide_team_member_user"),
        )
        op.create_index("ix_ide_team_members_user_id", "ide_team_members", ["user_id"])

    for tbl in ("ide_workspaces", "ide_agent_runs", "ide_memory_entries", "ide_security_audit_logs"):
        if not _has_column(tbl, "organization_id"):
            op.add_column(tbl, sa.Column("organization_id", sa.String(length=36), nullable=True))
        ix = f"ix_{tbl}_organization_id"
        if not _has_index(tbl, ix):
            op.create_index(ix, tbl, ["organization_id"])


def downgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    for tbl in ("ide_security_audit_logs", "ide_memory_entries", "ide_agent_runs", "ide_workspaces"):
        ix = f"ix_{tbl}_organization_id"
        if _has_index(tbl, ix):
            op.drop_index(ix, table_name=tbl)
        if _has_column(tbl, "organization_id"):
            with op.batch_alter_table(tbl, recreate="always") as batch_op:
                batch_op.drop_column("organization_id")

    for tbl in ("ide_team_members", "ide_teams", "ide_org_members", "ide_organizations"):
        if insp.has_table(tbl):
            op.drop_table(tbl)
