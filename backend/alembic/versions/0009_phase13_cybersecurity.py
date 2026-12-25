"""Phase 13 cybersecurity findings, incidents, policies, scans, and session management tables."""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = "0009_phase13_cybersecurity"
down_revision = "0008_phase11_reasoning"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)

    if not insp.has_table("ide_security_findings"):
        op.create_table(
            "ide_security_findings",
            sa.Column("id", sa.String(length=36), primary_key=True),
            sa.Column("workspace_id", sa.String(length=36), sa.ForeignKey("ide_workspaces.id", ondelete="CASCADE"), nullable=False),
            sa.Column("organization_id", sa.String(length=36), sa.ForeignKey("ide_organizations.id", ondelete="SET NULL"), nullable=True),
            sa.Column("finding_key", sa.String(length=64), nullable=False),
            sa.Column("engine", sa.String(length=24), nullable=False),
            sa.Column("rule_id", sa.String(length=48), nullable=False),
            sa.Column("category", sa.String(length=64), nullable=False),
            sa.Column("severity", sa.String(length=16), nullable=False),
            sa.Column("risk_score", sa.Float(), nullable=False, server_default="50"),
            sa.Column("cwe_id", sa.String(length=32), nullable=True),
            sa.Column("cve_id", sa.String(length=48), nullable=True),
            sa.Column("owasp_ref", sa.String(length=32), nullable=True),
            sa.Column("file_path", sa.String(length=512), nullable=False),
            sa.Column("line_number", sa.Integer(), nullable=False, server_default="1"),
            sa.Column("title", sa.String(length=240), nullable=False),
            sa.Column("description", sa.Text(), nullable=False),
            sa.Column("remediation", sa.Text(), nullable=False),
            sa.Column("status", sa.String(length=24), nullable=False, server_default="open"),
            sa.Column("metadata_json", sa.JSON(), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
            sa.UniqueConstraint("workspace_id", "finding_key", name="uq_ide_sec_finding_ws_key"),
        )
        op.create_index("ix_ide_sec_findings_ws", "ide_security_findings", ["workspace_id"])
        op.create_index("ix_ide_sec_findings_sev", "ide_security_findings", ["severity"])

    if not insp.has_table("ide_security_incidents"):
        op.create_table(
            "ide_security_incidents",
            sa.Column("id", sa.String(length=36), primary_key=True),
            sa.Column("workspace_id", sa.String(length=36), sa.ForeignKey("ide_workspaces.id", ondelete="CASCADE"), nullable=False),
            sa.Column("organization_id", sa.String(length=36), sa.ForeignKey("ide_organizations.id", ondelete="SET NULL"), nullable=True),
            sa.Column("reported_by", sa.String(length=64), nullable=False),
            sa.Column("title", sa.String(length=240), nullable=False),
            sa.Column("severity", sa.String(length=16), nullable=False, server_default="high"),
            sa.Column("stage", sa.String(length=24), nullable=False, server_default="detected"),
            sa.Column("trigger_type", sa.String(length=64), nullable=False, server_default="behavioral_anomaly"),
            sa.Column("affected_resources_json", sa.JSON(), nullable=True),
            sa.Column("timeline_json", sa.JSON(), nullable=True),
            sa.Column("containment_actions_json", sa.JSON(), nullable=True),
            sa.Column("recovery_notes", sa.Text(), nullable=True),
            sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        )
        op.create_index("ix_ide_sec_incidents_ws", "ide_security_incidents", ["workspace_id"])

    if not insp.has_table("ide_security_policies"):
        op.create_table(
            "ide_security_policies",
            sa.Column("id", sa.String(length=36), primary_key=True),
            sa.Column("workspace_id", sa.String(length=36), sa.ForeignKey("ide_workspaces.id", ondelete="CASCADE"), nullable=False, unique=True),
            sa.Column("organization_id", sa.String(length=36), sa.ForeignKey("ide_organizations.id", ondelete="SET NULL"), nullable=True),
            sa.Column("sandbox_profile", sa.String(length=32), nullable=False, server_default="standard_dev"),
            sa.Column("network_allowlist_json", sa.JSON(), nullable=True),
            sa.Column("blocked_tools_json", sa.JSON(), nullable=True),
            sa.Column("agent_permissions_json", sa.JSON(), nullable=True),
            sa.Column("revoked_agents_json", sa.JSON(), nullable=True),
            sa.Column("block_on_critical_sast", sa.Boolean(), nullable=False, server_default=sa.true()),
            sa.Column("block_on_secret_leak", sa.Boolean(), nullable=False, server_default=sa.true()),
            sa.Column("prompt_defense_mode", sa.String(length=24), nullable=False, server_default="strict"),
            sa.Column("updated_by", sa.String(length=64), nullable=False, server_default="system"),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        )

    if not insp.has_table("ide_security_scans"):
        op.create_table(
            "ide_security_scans",
            sa.Column("id", sa.String(length=36), primary_key=True),
            sa.Column("workspace_id", sa.String(length=36), sa.ForeignKey("ide_workspaces.id", ondelete="CASCADE"), nullable=False),
            sa.Column("user_id", sa.String(length=64), nullable=False),
            sa.Column("scan_type", sa.String(length=32), nullable=False, server_default="full"),
            sa.Column("files_scanned", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("posture_score", sa.Integer(), nullable=False, server_default="100"),
            sa.Column("posture_grade", sa.String(length=4), nullable=False, server_default="A"),
            sa.Column("critical_count", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("high_count", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("medium_count", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("low_count", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("duration_ms", sa.Float(), nullable=False, server_default="0"),
            sa.Column("summary_json", sa.JSON(), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        )
        op.create_index("ix_ide_sec_scans_ws", "ide_security_scans", ["workspace_id"])

    if not insp.has_table("ide_user_sessions"):
        op.create_table(
            "ide_user_sessions",
            sa.Column("id", sa.String(length=36), primary_key=True),
            sa.Column("user_id", sa.String(length=64), nullable=False),
            sa.Column("session_token_hash", sa.String(length=128), nullable=False, unique=True),
            sa.Column("device_label", sa.String(length=120), nullable=False, server_default="IDE Workbench"),
            sa.Column("ip_hint", sa.String(length=64), nullable=False, server_default="local"),
            sa.Column("mfa_verified", sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column("revoked", sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        )
        op.create_index("ix_ide_user_sessions_user", "ide_user_sessions", ["user_id"])


def downgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    for tbl in (
        "ide_user_sessions",
        "ide_security_scans",
        "ide_security_policies",
        "ide_security_incidents",
        "ide_security_findings",
    ):
        if insp.has_table(tbl):
            op.drop_table(tbl)
