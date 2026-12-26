from __future__ import annotations

from datetime import datetime, timezone
import re
from typing import Any
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.security import AuthenticatedCaller, require_caller
from app.db import get_db
from app.models import (
    IdeWorkspace,
    Organization,
    OrganizationMember,
    SecurityAuditLog,
    Team,
    TeamMember,
)
from app.services.tenancy import (
    ORG_ADMIN_ROLES,
    ORG_ROLES,
    authorize_mutation,
    get_active_org_and_member,
)

router = APIRouter(prefix="/ide/organizations", tags=["organizations"])


def _slugify(raw: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", raw.strip().lower()).strip("-")
    return slug[:100] or "org"


class OrgCreateIn(BaseModel):
    name: str = Field(min_length=2, max_length=160)
    slug: str | None = Field(default=None, min_length=2, max_length=120)
    region: str = Field(default="global-local", max_length=48)


class OrgUpdateIn(BaseModel):
    name: str | None = Field(default=None, min_length=2, max_length=160)
    retention_days: int | None = Field(default=None, ge=7, le=3650)
    settings_json: dict[str, Any] | None = None


class OrgMemberAddIn(BaseModel):
    user_id: str = Field(min_length=1, max_length=64)
    role: str = Field(default="developer")


class OrgMemberRoleIn(BaseModel):
    role: str = Field(min_length=1, max_length=32)


class OwnershipTransferIn(BaseModel):
    target_user_id: str = Field(min_length=1, max_length=64)


class TeamCreateIn(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    slug: str | None = Field(default=None, min_length=2, max_length=120)
    description: str = Field(default="", max_length=400)


class TeamMemberIn(BaseModel):
    user_id: str = Field(min_length=1, max_length=64)
    team_role: str = Field(default="member", max_length=24)


def _serialize_org(org: Organization, role: str) -> dict[str, Any]:
    return {
        "id": org.id,
        "name": org.name,
        "slug": org.slug,
        "owner_user_id": org.owner_user_id,
        "plan_tier": org.plan_tier,
        "region": org.region,
        "retention_days": org.retention_days,
        "settings_json": org.settings_json or {},
        "my_role": role,
        "created_at": org.created_at,
        "updated_at": org.updated_at,
    }


@router.get("")
async def list_my_organizations(
    caller: AuthenticatedCaller = Depends(require_caller),
    db: AsyncSession = Depends(get_db),
) -> list[dict[str, Any]]:
    rows = (
        await db.execute(
            select(Organization, OrganizationMember.role)
            .join(OrganizationMember, OrganizationMember.organization_id == Organization.id)
            .where(
                OrganizationMember.user_id == caller.user_id,
                OrganizationMember.status == "active",
                Organization.deleted_at.is_(None),
            )
            .order_by(Organization.created_at.desc())
        )
    ).all()
    return [_serialize_org(org, role) for org, role in rows]


@router.post("")
async def create_organization(
    body: OrgCreateIn,
    caller: AuthenticatedCaller = Depends(require_caller),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    await authorize_mutation(caller, db)
    base_slug = _slugify(body.slug or body.name)
    existing = await db.scalar(select(Organization).where(Organization.slug == base_slug))
    if existing:
        raise HTTPException(status_code=409, detail="Organization slug already exists")

    org = Organization(
        name=body.name.strip(),
        slug=base_slug,
        owner_user_id=caller.user_id,
        region=body.region,
    )
    db.add(org)
    await db.flush()

    db.add(
        OrganizationMember(
            organization_id=org.id,
            user_id=caller.user_id,
            role="owner",
            status="active",
            invited_by=caller.user_id,
        )
    )
    core_team = Team(
        organization_id=org.id,
        name="Core",
        slug="core",
        description="Default engineering team",
        created_by=caller.user_id,
    )
    db.add(core_team)
    await db.flush()
    db.add(
        TeamMember(
            team_id=core_team.id,
            organization_id=org.id,
            user_id=caller.user_id,
            team_role="lead",
        )
    )
    db.add(
        SecurityAuditLog(
            user_id=caller.user_id,
            organization_id=org.id,
            event_type="org_created",
            risk_level="low",
            target=org.slug,
            allowed=True,
        )
    )
    await db.commit()
    await db.refresh(org)
    return _serialize_org(org, "owner")


@router.get("/{org_id}")
async def get_organization(
    org_id: str,
    caller: AuthenticatedCaller = Depends(require_caller),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    org, member = await get_active_org_and_member(org_id, caller.user_id, db)
    return _serialize_org(org, member.role)


@router.patch("/{org_id}")
async def update_organization(
    org_id: str,
    body: OrgUpdateIn,
    caller: AuthenticatedCaller = Depends(require_caller),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    auth = await authorize_mutation(caller, db, organization_id=org_id, allowed_roles=ORG_ADMIN_ROLES)
    org, member = auth.organization, auth.member
    assert org is not None and member is not None
    if body.name is not None:
        org.name = body.name.strip()
    if body.retention_days is not None:
        org.retention_days = body.retention_days
    if body.settings_json is not None:
        org.settings_json = body.settings_json
    db.add(
        SecurityAuditLog(
            user_id=caller.user_id,
            organization_id=org.id,
            event_type="org_updated",
            risk_level="medium",
            target=org.id,
            allowed=True,
        )
    )
    await db.commit()
    await db.refresh(org)
    return _serialize_org(org, member.role)


@router.delete("/{org_id}")
async def delete_organization(
    org_id: str,
    caller: AuthenticatedCaller = Depends(require_caller),
    db: AsyncSession = Depends(get_db),
) -> dict[str, str]:
    auth = await authorize_mutation(caller, db, organization_id=org_id, allowed_roles=("owner",))
    org = auth.organization
    assert org is not None
    org.deleted_at = datetime.now(timezone.utc)
    db.add(
        SecurityAuditLog(
            user_id=caller.user_id,
            organization_id=org.id,
            event_type="org_soft_deleted",
            risk_level="high",
            target=org.id,
            allowed=True,
        )
    )
    await db.commit()
    return {"status": "deleted", "id": org_id}


@router.post("/{org_id}/transfer-ownership")
async def transfer_ownership(
    org_id: str,
    body: OwnershipTransferIn,
    caller: AuthenticatedCaller = Depends(require_caller),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    auth = await authorize_mutation(caller, db, organization_id=org_id, allowed_roles=("owner",))
    org, current_owner = auth.organization, auth.member
    assert org is not None and current_owner is not None
    target_member = await db.scalar(
        select(OrganizationMember).where(
            OrganizationMember.organization_id == org.id,
            OrganizationMember.user_id == body.target_user_id,
            OrganizationMember.status == "active",
        )
    )
    if not target_member:
        raise HTTPException(status_code=404, detail="Target user is not an active member of this organization")

    current_owner.role = "admin"
    target_member.role = "owner"
    org.owner_user_id = target_member.user_id
    db.add(
        SecurityAuditLog(
            user_id=caller.user_id,
            organization_id=org.id,
            event_type="org_ownership_transferred",
            risk_level="high",
            target=target_member.user_id,
            allowed=True,
        )
    )
    await db.commit()
    return {"organization_id": org.id, "new_owner_user_id": org.owner_user_id}


@router.get("/{org_id}/members")
async def list_org_members(
    org_id: str,
    caller: AuthenticatedCaller = Depends(require_caller),
    db: AsyncSession = Depends(get_db),
) -> list[dict[str, Any]]:
    await get_active_org_and_member(org_id, caller.user_id, db)
    rows = (
        await db.scalars(
            select(OrganizationMember)
            .where(OrganizationMember.organization_id == org_id, OrganizationMember.status != "removed")
            .order_by(OrganizationMember.created_at.asc())
        )
    ).all()
    return [
        {
            "id": r.id,
            "user_id": r.user_id,
            "role": r.role,
            "status": r.status,
            "created_at": r.created_at,
        }
        for r in rows
    ]


@router.post("/{org_id}/members")
async def add_org_member(
    org_id: str,
    body: OrgMemberAddIn,
    caller: AuthenticatedCaller = Depends(require_caller),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    auth = await authorize_mutation(caller, db, organization_id=org_id, allowed_roles=ORG_ADMIN_ROLES)
    actor = auth.member
    assert actor is not None
    if body.role not in ORG_ROLES or body.role == "owner":
        raise HTTPException(status_code=400, detail="Invalid organization role (ownership requires transfer)")
    if actor.role != "owner" and body.role in ("admin", "security_admin"):
        raise HTTPException(status_code=403, detail="Only organization owner can grant admin or security_admin roles")

    existing = await db.scalar(
        select(OrganizationMember).where(
            OrganizationMember.organization_id == org_id,
            OrganizationMember.user_id == body.user_id,
        )
    )
    if existing:
        if existing.role == "owner":
            raise HTTPException(
                status_code=400,
                detail="Cannot modify organization owner role via add_org_member; transfer ownership first",
            )
        existing.role = body.role
        existing.status = "active"
        row = existing
    else:
        row = OrganizationMember(
            organization_id=org_id,
            user_id=body.user_id,
            role=body.role,
            status="active",
            invited_by=caller.user_id,
        )
        db.add(row)
    db.add(
        SecurityAuditLog(
            user_id=caller.user_id,
            organization_id=org_id,
            event_type="org_member_added",
            risk_level="medium",
            target=f"{body.user_id}:{body.role}",
            allowed=True,
        )
    )
    await db.commit()
    await db.refresh(row)
    return {"id": row.id, "user_id": row.user_id, "role": row.role, "status": row.status}


@router.patch("/{org_id}/members/{member_user_id}")
async def update_org_member_role(
    org_id: str,
    member_user_id: str,
    body: OrgMemberRoleIn,
    caller: AuthenticatedCaller = Depends(require_caller),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    auth = await authorize_mutation(caller, db, organization_id=org_id, allowed_roles=ORG_ADMIN_ROLES)
    actor = auth.member
    assert actor is not None
    if body.role not in ORG_ROLES or body.role == "owner":
        raise HTTPException(status_code=400, detail="Invalid role (use transfer-ownership for owner)")
    target = await db.scalar(
        select(OrganizationMember).where(
            OrganizationMember.organization_id == org_id,
            OrganizationMember.user_id == member_user_id,
            OrganizationMember.status == "active",
        )
    )
    if not target:
        raise HTTPException(status_code=404, detail="Member not found")
    if target.role == "owner":
        raise HTTPException(status_code=400, detail="Cannot demote sole organization owner; transfer ownership first")
    if actor.role != "owner" and body.role in ("admin", "security_admin"):
        raise HTTPException(status_code=403, detail="Only organization owner can assign admin roles")

    target.role = body.role
    db.add(
        SecurityAuditLog(
            user_id=caller.user_id,
            organization_id=org_id,
            event_type="org_member_role_updated",
            risk_level="medium",
            target=f"{member_user_id}:{body.role}",
            allowed=True,
        )
    )
    await db.commit()
    return {"id": target.id, "user_id": target.user_id, "role": target.role, "status": target.status}


@router.delete("/{org_id}/members/{member_user_id}")
async def remove_org_member(
    org_id: str,
    member_user_id: str,
    caller: AuthenticatedCaller = Depends(require_caller),
    db: AsyncSession = Depends(get_db),
) -> dict[str, str]:
    await authorize_mutation(caller, db, organization_id=org_id, allowed_roles=ORG_ADMIN_ROLES)
    target = await db.scalar(
        select(OrganizationMember).where(
            OrganizationMember.organization_id == org_id,
            OrganizationMember.user_id == member_user_id,
            OrganizationMember.status == "active",
        )
    )
    if not target:
        raise HTTPException(status_code=404, detail="Member not found")
    if target.role == "owner":
        raise HTTPException(status_code=400, detail="Cannot remove organization owner without transferring ownership")
    target.status = "removed"
    db.add(
        SecurityAuditLog(
            user_id=caller.user_id,
            organization_id=org_id,
            event_type="org_member_removed",
            risk_level="high",
            target=member_user_id,
            allowed=True,
        )
    )
    await db.commit()
    return {"status": "removed", "user_id": member_user_id}


@router.get("/{org_id}/teams")
async def list_org_teams(
    org_id: str,
    caller: AuthenticatedCaller = Depends(require_caller),
    db: AsyncSession = Depends(get_db),
) -> list[dict[str, Any]]:
    await get_active_org_and_member(org_id, caller.user_id, db)
    teams = (
        await db.scalars(select(Team).where(Team.organization_id == org_id).order_by(Team.created_at.asc()))
    ).all()
    return [
        {"id": t.id, "organization_id": t.organization_id, "name": t.name, "slug": t.slug, "description": t.description}
        for t in teams
    ]


@router.post("/{org_id}/teams")
async def create_org_team(
    org_id: str,
    body: TeamCreateIn,
    caller: AuthenticatedCaller = Depends(require_caller),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    await authorize_mutation(caller, db, organization_id=org_id, allowed_roles=("owner", "admin", "team_admin"))
    slug = _slugify(body.slug or body.name)
    dup = await db.scalar(select(Team).where(Team.organization_id == org_id, Team.slug == slug))
    if dup:
        raise HTTPException(status_code=409, detail="Team slug already exists in organization")
    team = Team(
        organization_id=org_id,
        name=body.name.strip(),
        slug=slug,
        description=body.description,
        created_by=caller.user_id,
    )
    db.add(team)
    await db.flush()
    db.add(TeamMember(team_id=team.id, organization_id=org_id, user_id=caller.user_id, team_role="lead"))
    await db.commit()
    return {"id": team.id, "organization_id": team.organization_id, "name": team.name, "slug": team.slug}


@router.post("/{org_id}/teams/{team_id}/members")
async def add_team_member(
    org_id: str,
    team_id: str,
    body: TeamMemberIn,
    caller: AuthenticatedCaller = Depends(require_caller),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    await authorize_mutation(caller, db, organization_id=org_id, allowed_roles=("owner", "admin", "team_admin"))
    team = await db.scalar(select(Team).where(Team.id == team_id, Team.organization_id == org_id))
    if not team:
        raise HTTPException(status_code=404, detail="Team not found")
    # Ensure target user is already an active member of the parent organization
    await get_active_org_and_member(org_id, body.user_id, db)

    existing = await db.scalar(select(TeamMember).where(TeamMember.team_id == team_id, TeamMember.user_id == body.user_id))
    if existing:
        existing.team_role = body.team_role
        row = existing
    else:
        row = TeamMember(team_id=team_id, organization_id=org_id, user_id=body.user_id, team_role=body.team_role)
        db.add(row)
    await db.commit()
    return {"team_id": team_id, "user_id": row.user_id, "team_role": row.team_role}


@router.post("/{org_id}/migrate-workspaces")
async def migrate_personal_workspaces_to_org(
    org_id: str,
    caller: AuthenticatedCaller = Depends(require_caller),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """Non-destructively attaches the caller's personal workspaces (organization_id IS NULL) to this organization."""
    await authorize_mutation(caller, db, organization_id=org_id, allowed_roles=("owner", "admin", "team_admin", "developer"))
    personal = (
        await db.scalars(
            select(IdeWorkspace).where(
                IdeWorkspace.user_id == caller.user_id,
                IdeWorkspace.organization_id.is_(None),
            )
        )
    ).all()
    for ws in personal:
        ws.organization_id = org_id
    await db.commit()
    return {"organization_id": org_id, "migrated_workspaces": len(personal)}
