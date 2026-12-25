"""Phase 10 Milestone 10.1 unified Extension Registry and workspace-scoped Extension Installations."""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = "0007_phase10_extensions"
down_revision = "0006_phase9_multitenant"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)

    if not insp.has_table("ide_extensions"):
        op.create_table(
            "ide_extensions",
            sa.Column("id", sa.String(length=36), primary_key=True),
            sa.Column("extension_id", sa.String(length=96), nullable=False),
            sa.Column("name", sa.String(length=120), nullable=False),
            sa.Column("publisher", sa.String(length=80), nullable=False),
            sa.Column("version", sa.String(length=32), nullable=False),
            sa.Column("category", sa.String(length=40), nullable=False),
            sa.Column("description", sa.Text(), nullable=False),
            sa.Column("risk_level", sa.String(length=16), nullable=False, server_default="low"),
            sa.Column("requires_approval", sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column("visibility", sa.String(length=24), nullable=False, server_default="private"),
            sa.Column("owner_user_id", sa.String(length=64), nullable=False),
            sa.Column("organization_id", sa.String(length=36), sa.ForeignKey("ide_organizations.id", ondelete="SET NULL"), nullable=True),
            sa.Column("sha256", sa.String(length=128), nullable=False, server_default=""),
            sa.Column("signature", sa.String(length=256), nullable=True),
            sa.Column("signature_verified", sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column("manifest_json", sa.JSON(), nullable=True),
            sa.Column("status", sa.String(length=24), nullable=False, server_default="published"),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
            sa.UniqueConstraint("extension_id", "version", name="uq_ide_ext_id_version"),
        )
        op.create_index("ix_ide_extensions_extension_id", "ide_extensions", ["extension_id"])
        op.create_index("ix_ide_extensions_category", "ide_extensions", ["category"])

    if not insp.has_table("ide_extension_installations"):
        op.create_table(
            "ide_extension_installations",
            sa.Column("id", sa.String(length=36), primary_key=True),
            sa.Column("workspace_id", sa.String(length=36), sa.ForeignKey("ide_workspaces.id", ondelete="CASCADE"), nullable=False),
            sa.Column("organization_id", sa.String(length=36), sa.ForeignKey("ide_organizations.id", ondelete="SET NULL"), nullable=True),
            sa.Column("user_id", sa.String(length=64), nullable=False),
            sa.Column("extension_record_id", sa.String(length=36), sa.ForeignKey("ide_extensions.id", ondelete="CASCADE"), nullable=False),
            sa.Column("extension_id", sa.String(length=96), nullable=False),
            sa.Column("installed_version", sa.String(length=32), nullable=False),
            sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
            sa.Column("granted_permissions_json", sa.JSON(), nullable=True),
            sa.Column("config_json", sa.JSON(), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
            sa.UniqueConstraint("workspace_id", "extension_id", name="uq_ide_ext_install_ws"),
        )
        op.create_index("ix_ide_ext_inst_workspace_id", "ide_extension_installations", ["workspace_id"])


def downgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    for tbl in ("ide_extension_installations", "ide_extensions"):
        if insp.has_table(tbl):
            op.drop_table(tbl)
