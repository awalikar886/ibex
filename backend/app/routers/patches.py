from __future__ import annotations

from datetime import datetime, timezone
import hashlib
from typing import Any
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.security import AuthenticatedCaller, require_caller
from app.db import get_db
from app.models import IdeWorkspace, StagedPatchSet
from app.routers.workspaces import resolve_workspace_and_agent
from app.services.agent_gateway import agent_gateway
from app.services.event_bus import event_bus
from hermes.patching import validate_syntax
from hermes.security import review_code_changes

router = APIRouter(prefix="/ide", tags=["patches"])


class PatchItemIn(BaseModel):
    path: str = Field(min_length=1)
    proposed_content: str
    description: str = ""


class StagePatchSetIn(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    description: str = ""
    run_id: str | None = None
    items: list[PatchItemIn] = Field(min_length=1)


class ApplyPatchSetIn(BaseModel):
    selected_paths: list[str] | None = None
    rejected_paths: list[str] | None = None


def _serialize_patch_set(row: StagedPatchSet) -> dict[str, Any]:
    return {
        "id": row.id,
        "run_id": row.run_id,
        "workspace_id": row.workspace_id,
        "title": row.title,
        "description": row.description,
        "status": row.status,
        "risk_level": row.risk_level,
        "items": row.items_json or [],
        "has_rollback": bool(row.rollback_snapshot_json),
        "created_at": row.created_at,
        "updated_at": row.updated_at,
    }


@router.get("/workspaces/{workspace_id}/patches")
async def list_workspace_patches(
    workspace_id: str,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    caller: AuthenticatedCaller = Depends(require_caller),
    db: AsyncSession = Depends(get_db),
) -> list[dict[str, Any]]:
    ws = await db.scalar(
        select(IdeWorkspace).where(
            IdeWorkspace.id == workspace_id,
            IdeWorkspace.user_id == caller.user_id,
        )
    )
    if not ws:
        raise HTTPException(status_code=404, detail="Workspace not found")
    rows = (
        await db.scalars(
            select(StagedPatchSet)
            .where(StagedPatchSet.workspace_id == workspace_id)
            .order_by(StagedPatchSet.created_at.desc())
            .offset(offset)
            .limit(limit)
        )
    ).all()
    return [_serialize_patch_set(r) for r in rows]


@router.post("/workspaces/{workspace_id}/patches")
async def stage_patch_set(
    workspace_id: str,
    body: StagePatchSetIn,
    caller: AuthenticatedCaller = Depends(require_caller),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    import difflib
    import hashlib

    ws, agent_id = await resolve_workspace_and_agent(workspace_id, caller, db, require_write=True)
    staged_items: list[dict[str, Any]] = []
    highest_risk = "low"

    for item in body.items:
        rel = item.path.replace("\\", "/").lstrip("/")
        existed = True
        original_content = ""
        try:
            read_res = await agent_gateway.call_tool(
                agent_id,
                "read_file",
                {"root_path": ws.root_path, "path": rel},
                timeout=20.0,
            )
            original_content = str(read_res.get("content") or "")
        except HTTPException:
            existed = False

        original_hash = hashlib.sha256(original_content.encode("utf-8")).hexdigest()
        diff_lines = list(
            difflib.unified_diff(
                original_content.splitlines(keepends=True),
                item.proposed_content.splitlines(keepends=True),
                fromfile=f"a/{rel}",
                tofile=f"b/{rel}",
            )
        )
        additions = sum(1 for ln in diff_lines if ln.startswith("+") and not ln.startswith("+++"))
        deletions = sum(1 for ln in diff_lines if ln.startswith("-") and not ln.startswith("---"))
        syntax_ok, syntax_err = validate_syntax(rel, item.proposed_content)
        sec_res = review_code_changes({rel: item.proposed_content})
        sensitive = any(m in rel.lower() for m in (".env", "package.json", "pyproject.toml", "schema.prisma"))
        if sec_res["critical_count"] > 0:
            risk = "critical"
            highest_risk = "critical"
        elif sensitive or sec_res["high_count"] > 0:
            risk = "high"
            if highest_risk != "critical":
                highest_risk = "high"
        else:
            risk = "medium"
            if highest_risk == "low":
                highest_risk = "medium"

        staged_items.append(
            {
                "path": rel,
                "action": "modify" if existed else "create",
                "original_hash": original_hash,
                "original_content": original_content,
                "proposed_content": item.proposed_content,
                "diff": "".join(diff_lines),
                "additions": additions,
                "deletions": deletions,
                "description": item.description or f"Proposed edit to {rel}",
                "risk_level": risk,
                "syntax_valid": syntax_ok,
                "validation_error": syntax_err,
                "security_review": sec_res,
                "status": "pending",
            }
        )

    patch_set = StagedPatchSet(
        run_id=body.run_id,
        workspace_id=ws.id,
        user_id=caller.user_id,
        title=body.title,
        description=body.description,
        status="pending",
        risk_level=highest_risk,
        items_json=staged_items,
        rollback_snapshot_json=[],
    )
    db.add(patch_set)
    await db.commit()
    await db.refresh(patch_set)

    payload = _serialize_patch_set(patch_set)
    await event_bus.publish(f"ide:workspace:{ws.id}", {"type": "patch_staged", "patch_set": payload})
    if body.run_id:
        await event_bus.publish(f"ide:run:{body.run_id}", {"type": "patch_staged", "patch_set": payload})
    return payload


@router.post("/patches/{patch_id}/apply")
async def apply_staged_patch_set(
    patch_id: str,
    body: ApplyPatchSetIn,
    caller: AuthenticatedCaller = Depends(require_caller),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    from app.services.tenancy import authorize_mutation

    await authorize_mutation(caller, db)
    patch_set = await db.scalar(
        select(StagedPatchSet).where(
            StagedPatchSet.id == patch_id,
            StagedPatchSet.user_id == caller.user_id,
        )
    )
    if not patch_set:
        raise HTTPException(status_code=404, detail="Staged patch set not found")

    ws, agent_id = await resolve_workspace_and_agent(patch_set.workspace_id, caller, db, require_write=True)
    rejected = set(body.rejected_paths or [])
    items = [dict(i) for i in (patch_set.items_json or [])]

    for item in items:
        if item["path"] in rejected:
            item["status"] = "rejected"

    selected = set(body.selected_paths) if body.selected_paths is not None else {
        i["path"] for i in items if i.get("status") != "rejected"
    }

    # Validate syntax first
    for item in items:
        if item["path"] in selected and not item.get("syntax_valid", True):
            raise HTTPException(
                status_code=400,
                detail=f"Syntax validation failed for {item['path']}: {item.get('validation_error')}",
            )

    rollback_snapshot: list[dict[str, Any]] = list(patch_set.rollback_snapshot_json or [])
    applied_paths: list[str] = []

    for item in items:
        if item["path"] not in selected or item.get("status") == "rejected":
            continue
        rel = item["path"]
        prev_exists = True
        prev_content = ""
        prev_sha256 = hashlib.sha256(b"").hexdigest()
        try:
            current = await agent_gateway.call_tool(
                agent_id,
                "read_file",
                {"root_path": ws.root_path, "path": rel},
                timeout=20.0,
            )
            prev_content = str(current.get("content") or "")
            prev_sha256 = str(
                current.get("sha256") or hashlib.sha256(prev_content.encode("utf-8")).hexdigest()
            )
        except HTTPException:
            prev_exists = False

        write_res = await agent_gateway.call_tool(
            agent_id,
            "write_file",
            {
                "root_path": ws.root_path,
                "path": rel,
                "content": str(item["proposed_content"]),
                "expected_sha256": prev_sha256,
            },
            timeout=30.0,
        )
        if not any(s.get("path") == rel for s in rollback_snapshot):
            rollback_snapshot.append(
                {
                    "path": rel,
                    "existed": prev_exists,
                    "previous_content": prev_content,
                    "previous_sha256": prev_sha256,
                    "after_sha256": write_res.get("sha256"),
                    "snapshot_id": write_res.get("snapshot_id"),
                }
            )
        item["status"] = "applied"
        applied_paths.append(rel)

    all_rejected = all(i.get("status") == "rejected" for i in items)
    all_applied = all(i.get("status") == "applied" for i in items)
    patch_set.items_json = items
    patch_set.rollback_snapshot_json = rollback_snapshot
    patch_set.status = (
        "rejected"
        if all_rejected
        else ("applied" if all_applied else ("partially_applied" if applied_paths else "pending"))
    )
    patch_set.updated_at = datetime.now(timezone.utc)
    await db.commit()
    await db.refresh(patch_set)

    payload = _serialize_patch_set(patch_set)
    await event_bus.publish(f"ide:workspace:{ws.id}", {"type": "patch_updated", "patch_set": payload})
    return payload


@router.post("/patches/{patch_id}/rollback")
async def rollback_staged_patch_set(
    patch_id: str,
    caller: AuthenticatedCaller = Depends(require_caller),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    from app.services.tenancy import authorize_mutation

    await authorize_mutation(caller, db)
    patch_set = await db.scalar(
        select(StagedPatchSet).where(
            StagedPatchSet.id == patch_id,
            StagedPatchSet.user_id == caller.user_id,
        )
    )
    if not patch_set:
        raise HTTPException(status_code=404, detail="Staged patch set not found")
    ws, agent_id = await resolve_workspace_and_agent(patch_set.workspace_id, caller, db, require_write=True)

    snapshots = list(patch_set.rollback_snapshot_json or [])
    for snap in reversed(snapshots):
        rel = str(snap["path"])
        snap_id = snap.get("snapshot_id")
        if snap_id:
            try:
                rb = await agent_gateway.call_tool(
                    agent_id,
                    "rollback_snapshot",
                    {"root_path": ws.root_path, "snapshot_id": snap_id, "path": rel},
                    timeout=30.0,
                )
                if isinstance(rb, dict) and rb.get("rolled_back") is True:
                    continue
            except HTTPException:
                pass
        if snap.get("existed"):
            write_args: dict[str, Any] = {
                "root_path": ws.root_path,
                "path": rel,
                "content": str(snap.get("previous_content", "")),
            }
            if snap.get("after_sha256"):
                write_args["expected_sha256"] = snap["after_sha256"]
            await agent_gateway.call_tool(
                agent_id,
                "write_file",
                write_args,
                timeout=30.0,
            )
        else:
            await agent_gateway.call_tool(
                agent_id,
                "delete_file",
                {"root_path": ws.root_path, "path": rel},
                timeout=30.0,
            )

    items = [dict(i) for i in (patch_set.items_json or [])]
    for item in items:
        if item.get("status") == "applied":
            item["status"] = "rolled_back"
    patch_set.items_json = items
    patch_set.status = "rolled_back"
    patch_set.updated_at = datetime.now(timezone.utc)
    await db.commit()
    await db.refresh(patch_set)

    payload = _serialize_patch_set(patch_set)
    await event_bus.publish(f"ide:workspace:{ws.id}", {"type": "patch_updated", "patch_set": payload})
    return payload
