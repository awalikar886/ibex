from __future__ import annotations

import hashlib
import json
from typing import Any
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import and_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.security import AuthenticatedCaller, require_caller
from app.config import get_settings
from app.db import get_db
from app.models import (
    ExtensionInstallationRecord,
    ExtensionRecord,
    OrganizationMember,
    SecurityAuditLog,
)
from app.services.tenancy import (
    authorize_mutation,
    require_org_role,
    resolve_workspace_for_caller,
)
from hermes.extension_sdk import (
    sign_manifest_digest,
    validate_manifest_dict,
    verify_manifest_signature,
)

router = APIRouter(prefix="/ide/extensions", tags=["extensions"])


class ManifestValidateIn(BaseModel):
    manifest: dict[str, Any]


class ExtensionPublishIn(BaseModel):
    manifest: dict[str, Any]
    visibility: str = Field(default="private")  # private | organization | public
    organization_id: str | None = None
    sha256: str | None = None
    signature: str | None = None


class ExtensionInstallIn(BaseModel):
    workspace_id: str
    version: str | None = None
    explicit_approval: bool = False
    config_json: dict[str, Any] = Field(default_factory=dict)


class ExtensionToggleIn(BaseModel):
    workspace_id: str
    enabled: bool


def _serialize_extension(ext: ExtensionRecord) -> dict[str, Any]:
    return {
        "id": ext.id,
        "extension_id": ext.extension_id,
        "name": ext.name,
        "publisher": ext.publisher,
        "version": ext.version,
        "category": ext.category,
        "description": ext.description,
        "risk_level": ext.risk_level,
        "requires_approval": ext.requires_approval,
        "visibility": ext.visibility,
        "organization_id": ext.organization_id,
        "sha256": ext.sha256,
        "signature_verified": ext.signature_verified,
        "status": ext.status,
        "manifest": ext.manifest_json or {},
        "created_at": ext.created_at,
    }


@router.get("")
async def list_extensions(
    category: str | None = Query(default=None),
    q: str | None = Query(default=None),
    caller: AuthenticatedCaller = Depends(require_caller),
    db: AsyncSession = Depends(get_db),
) -> list[dict[str, Any]]:
    member_orgs = list(
        (
            await db.scalars(
                select(OrganizationMember.organization_id).where(
                    OrganizationMember.user_id == caller.user_id,
                    OrganizationMember.status == "active",
                )
            )
        ).all()
    )
    visibility_filter = [
        ExtensionRecord.owner_user_id == caller.user_id,
        ExtensionRecord.visibility == "public",
    ]
    if member_orgs:
        visibility_filter.append(
            and_(ExtensionRecord.visibility == "organization", ExtensionRecord.organization_id.in_(member_orgs))
        )
    stmt = select(ExtensionRecord).where(
        ExtensionRecord.status == "published",
        or_(*visibility_filter),
    )
    if category:
        stmt = stmt.where(ExtensionRecord.category == category)
    rows = (await db.scalars(stmt.order_by(ExtensionRecord.created_at.desc()).limit(100))).all()
    if q and q.strip():
        ql = q.strip().lower()
        rows = [
            r
            for r in rows
            if ql in r.extension_id.lower() or ql in r.name.lower() or ql in r.description.lower()
        ]
    return [_serialize_extension(r) for r in rows]


@router.post("/validate")
async def validate_extension_manifest_api(
    body: ManifestValidateIn,
    caller: AuthenticatedCaller = Depends(require_caller),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    await authorize_mutation(caller, db)
    return validate_manifest_dict(body.manifest)


@router.post("/publish")
async def publish_extension(
    body: ExtensionPublishIn,
    caller: AuthenticatedCaller = Depends(require_caller),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    await authorize_mutation(caller, db, organization_id=body.organization_id)
    if body.visibility not in ("private", "organization", "public"):
        raise HTTPException(status_code=400, detail="visibility must be private, organization, or public")

    val = validate_manifest_dict(body.manifest)
    if not val["valid"]:
        raise HTTPException(status_code=400, detail={"errors": val["errors"]})
    manifest = val["manifest"]

    dup = await db.scalar(
        select(ExtensionRecord).where(
            ExtensionRecord.extension_id == manifest["extension_id"],
            ExtensionRecord.version == manifest["version"],
        )
    )
    if dup:
        raise HTTPException(status_code=409, detail="Extension version already published")

    canonical = json.dumps(manifest, sort_keys=True, separators=(",", ":")).encode("utf-8")
    digest = body.sha256 or hashlib.sha256(canonical).hexdigest()
    signing_secret = get_settings().backend_auth_secret
    if body.signature:
        sig_ok = verify_manifest_signature(digest, body.signature, signing_secret)
        if not sig_ok:
            raise HTTPException(status_code=400, detail="Invalid extension package signature")
        signature = body.signature
        sig_verified = True
    else:
        signature = sign_manifest_digest(digest, signing_secret)
        sig_verified = True

    rec = ExtensionRecord(
        extension_id=manifest["extension_id"],
        name=manifest["name"],
        publisher=manifest["publisher"],
        version=manifest["version"],
        category=manifest["category"],
        description=manifest["description"],
        risk_level=val["risk_level"],
        requires_approval=bool(val["requires_approval"]),
        visibility=body.visibility,
        owner_user_id=caller.user_id,
        organization_id=body.organization_id,
        sha256=digest,
        signature=signature,
        signature_verified=sig_verified,
        manifest_json=manifest,
        status="published",
    )
    db.add(rec)
    db.add(
        SecurityAuditLog(
            user_id=caller.user_id,
            organization_id=body.organization_id,
            event_type="extension_published",
            risk_level=val["risk_level"],
            target=f"{rec.extension_id}@{rec.version}",
            allowed=True,
        )
    )
    await db.commit()
    await db.refresh(rec)
    return _serialize_extension(rec)


@router.get("/installations/{workspace_id}")
async def list_workspace_installations(
    workspace_id: str,
    caller: AuthenticatedCaller = Depends(require_caller),
    db: AsyncSession = Depends(get_db),
) -> list[dict[str, Any]]:
    await resolve_workspace_for_caller(workspace_id, caller, db)
    rows = (
        await db.scalars(
            select(ExtensionInstallationRecord).where(ExtensionInstallationRecord.workspace_id == workspace_id)
        )
    ).all()
    return [
        {
            "id": r.id,
            "workspace_id": r.workspace_id,
            "extension_id": r.extension_id,
            "installed_version": r.installed_version,
            "enabled": r.enabled,
            "granted_permissions": r.granted_permissions_json or [],
            "created_at": r.created_at,
        }
        for r in rows
    ]


@router.post("/{extension_id}/install")
async def install_extension(
    extension_id: str,
    body: ExtensionInstallIn,
    caller: AuthenticatedCaller = Depends(require_caller),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    ws = (await authorize_mutation(caller, db, workspace_id=body.workspace_id)).workspace
    assert ws is not None
    stmt = select(ExtensionRecord).where(
        ExtensionRecord.extension_id == extension_id,
        ExtensionRecord.status == "published",
    )
    if body.version:
        stmt = stmt.where(ExtensionRecord.version == body.version)
    ext = await db.scalar(stmt.order_by(ExtensionRecord.created_at.desc()))
    if not ext:
        raise HTTPException(status_code=404, detail="Published extension not found")

    if ext.visibility == "private" and ext.owner_user_id != caller.user_id:
        raise HTTPException(status_code=404, detail="Published extension not found")
    if ext.visibility == "organization" and ext.organization_id:
        await require_org_role(ext.organization_id, caller.user_id, db, ("owner", "admin", "team_admin", "developer", "agent_operator", "readonly"))

    if ext.requires_approval and not body.explicit_approval:
        db.add(
            SecurityAuditLog(
                user_id=caller.user_id,
                organization_id=ws.organization_id,
                workspace_id=ws.id,
                event_type="extension_install_approval_required",
                risk_level="high",
                target=f"{ext.extension_id}@{ext.version}",
                allowed=False,
                reason="High-risk permissions require explicit user approval.",
            )
        )
        await db.commit()
        raise HTTPException(
            status_code=403,
            detail="High-risk extension requires explicit_approval=true after permission review.",
        )

    perms = list((ext.manifest_json or {}).get("permissions") or [])
    existing = await db.scalar(
        select(ExtensionInstallationRecord).where(
            ExtensionInstallationRecord.workspace_id == ws.id,
            ExtensionInstallationRecord.extension_id == ext.extension_id,
        )
    )
    if existing:
        existing.extension_record_id = ext.id
        existing.installed_version = ext.version
        existing.enabled = True
        existing.granted_permissions_json = perms
        existing.config_json = body.config_json
        inst = existing
    else:
        inst = ExtensionInstallationRecord(
            workspace_id=ws.id,
            organization_id=ws.organization_id,
            user_id=caller.user_id,
            extension_record_id=ext.id,
            extension_id=ext.extension_id,
            installed_version=ext.version,
            enabled=True,
            granted_permissions_json=perms,
            config_json=body.config_json,
        )
        db.add(inst)

    db.add(
        SecurityAuditLog(
            user_id=caller.user_id,
            organization_id=ws.organization_id,
            workspace_id=ws.id,
            event_type="extension_installed",
            risk_level=ext.risk_level,
            target=f"{ext.extension_id}@{ext.version}",
            allowed=True,
        )
    )
    await db.commit()
    await db.refresh(inst)
    return {
        "id": inst.id,
        "workspace_id": inst.workspace_id,
        "extension_id": inst.extension_id,
        "installed_version": inst.installed_version,
        "enabled": inst.enabled,
        "granted_permissions": inst.granted_permissions_json,
    }


@router.post("/{extension_id}/toggle")
async def toggle_extension(
    extension_id: str,
    body: ExtensionToggleIn,
    caller: AuthenticatedCaller = Depends(require_caller),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    await authorize_mutation(caller, db, workspace_id=body.workspace_id)
    inst = await db.scalar(
        select(ExtensionInstallationRecord).where(
            ExtensionInstallationRecord.workspace_id == body.workspace_id,
            ExtensionInstallationRecord.extension_id == extension_id,
        )
    )
    if not inst:
        raise HTTPException(status_code=404, detail="Extension is not installed in this workspace")
    inst.enabled = body.enabled
    await db.commit()
    return {"workspace_id": inst.workspace_id, "extension_id": inst.extension_id, "enabled": inst.enabled}


@router.delete("/{extension_id}/install/{workspace_id}")
async def uninstall_extension(
    extension_id: str,
    workspace_id: str,
    caller: AuthenticatedCaller = Depends(require_caller),
    db: AsyncSession = Depends(get_db),
) -> dict[str, str]:
    await authorize_mutation(caller, db, workspace_id=workspace_id)
    inst = await db.scalar(
        select(ExtensionInstallationRecord).where(
            ExtensionInstallationRecord.workspace_id == workspace_id,
            ExtensionInstallationRecord.extension_id == extension_id,
        )
    )
    if not inst:
        raise HTTPException(status_code=404, detail="Extension installation not found")
    await db.delete(inst)
    await db.commit()
    return {"status": "uninstalled", "extension_id": extension_id}
