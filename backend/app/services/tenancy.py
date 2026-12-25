from __future__ import annotations

from typing import Iterable
from fastapi import HTTPException
from sqlalchemy import and_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.security import AuthenticatedCaller
from app.models import (
    IdeWorkspace,
    Organization,
    OrganizationMember,
    TeamMember,
)

ORG_ROLES: frozenset[str] = frozenset(
    {
        "owner",
        "admin",
        "security_admin",
        "billing_admin",
        "team_admin",
        "developer",
        "agent_operator",
        "readonly",
        "guest",
    }
)
ORG_ADMIN_ROLES: frozenset[str] = frozenset({"owner", "admin"})
WRITE_CAPABLE_ROLES: frozenset[str] = frozenset({"owner", "admin", "team_admin", "developer", "agent_operator"})


def scoped_redis_key(tenant_scope_id: str, namespace: str, resource_id: str) -> str:
    """Namespaces Redis keys and background cache buckets cleanly per tenant/organization."""
    safe_tenant = tenant_scope_id.replace(":", "_")
    return f"ibex:t:{safe_tenant}:{namespace}:{resource_id}"


async def get_active_org_and_member(
    org_id: str,
    user_id: str,
    db: AsyncSession,
) -> tuple[Organization, OrganizationMember]:
    """Verifies active non-deleted organization membership; returns 404 on non-member to prevent IDOR enumeration."""
    row = (
        await db.execute(
            select(Organization, OrganizationMember)
            .join(OrganizationMember, OrganizationMember.organization_id == Organization.id)
            .where(
                Organization.id == org_id,
                Organization.deleted_at.is_(None),
                OrganizationMember.user_id == user_id,
                OrganizationMember.status == "active",
            )
        )
    ).first()
    if not row:
        raise HTTPException(status_code=404, detail="Organization not found")
    return row[0], row[1]


async def require_org_role(
    org_id: str,
    user_id: str,
    db: AsyncSession,
    allowed_roles: Iterable[str],
) -> tuple[Organization, OrganizationMember]:
    org, member = await get_active_org_and_member(org_id, user_id, db)
    if member.role not in set(allowed_roles):
        raise HTTPException(status_code=403, detail="Insufficient organization permissions")
    return org, member


async def resolve_workspace_for_caller(
    workspace_id: str,
    caller: AuthenticatedCaller,
    db: AsyncSession,
    *,
    require_write: bool = False,
) -> IdeWorkspace:
    """Enforces strict personal OR organization/team boundary authorization for workspaces."""
    ws = await db.get(IdeWorkspace, workspace_id)
    if not ws:
        raise HTTPException(status_code=404, detail="Workspace not found")

    # Personal single-developer local workspace
    if not ws.organization_id:
        if ws.user_id != caller.user_id:
            raise HTTPException(status_code=404, detail="Workspace not found")
        return ws

    # Organization-owned workspace
    _, member = await get_active_org_and_member(ws.organization_id, caller.user_id, db)
    if ws.team_id and member.role not in ORG_ADMIN_ROLES:
        tm = await db.scalar(
            select(TeamMember).where(
                TeamMember.team_id == ws.team_id,
                TeamMember.user_id == caller.user_id,
            )
        )
        if not tm and ws.user_id != caller.user_id:
            raise HTTPException(status_code=404, detail="Workspace not found")

    if require_write and member.role not in WRITE_CAPABLE_ROLES:
        raise HTTPException(status_code=403, detail="Read-only organization role cannot mutate workspace resources")
    return ws


async def list_accessible_workspaces(
    caller: AuthenticatedCaller,
    db: AsyncSession,
) -> list[IdeWorkspace]:
    """Returns caller's personal workspaces plus active organization workspaces (team-scoped where applicable)."""
    member_org_ids = list(
        (
            await db.scalars(
                select(OrganizationMember.organization_id)
                .join(Organization, Organization.id == OrganizationMember.organization_id)
                .where(
                    OrganizationMember.user_id == caller.user_id,
                    OrganizationMember.status == "active",
                    Organization.deleted_at.is_(None),
                )
            )
        ).all()
    )
    if not member_org_ids:
        return list(
            (
                await db.scalars(
                    select(IdeWorkspace)
                    .where(IdeWorkspace.user_id == caller.user_id, IdeWorkspace.organization_id.is_(None))
                    .order_by(IdeWorkspace.updated_at.desc())
                )
            ).all()
        )

    rows = (
        await db.scalars(
            select(IdeWorkspace)
            .where(
                or_(
                    and_(IdeWorkspace.user_id == caller.user_id, IdeWorkspace.organization_id.is_(None)),
                    IdeWorkspace.organization_id.in_(member_org_ids),
                )
            )
            .order_by(IdeWorkspace.updated_at.desc())
        )
    ).all()
    return list(rows)
