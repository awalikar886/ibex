from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.security import AuthenticatedCaller, require_caller
from app.db import get_db
from app.models import (
    IdeWorkspace,
    MemoryEntry,
    ProjectSnapshot,
    SecurityAuditLog,
)
from app.routers.workspaces import resolve_workspace_and_agent
from app.services.agent_gateway import agent_gateway
from hermes.intelligence import CodebaseIndex, HybridRetriever, onboard_project
from hermes.memory import content_digest, redact_secrets
from hermes.visualizer import generate_architecture_mermaid

router = APIRouter(prefix="/ide", tags=["intelligence"])


class HybridSearchIn(BaseModel):
    query: str = Field(min_length=1, max_length=2000)
    focus_files: list[str] = Field(default_factory=list)
    token_budget: int = Field(default=6000, ge=500, le=32000)
    top_k: int = Field(default=12, ge=1, le=30)


class BrowserTestIn(BaseModel):
    url: str = Field(min_length=7, max_length=500)
    routes: list[str] = Field(default_factory=lambda: ["/"])
    actions: list[dict[str, Any]] = Field(default_factory=list)
    check_mobile: bool = True


class MemoryCreateIn(BaseModel):
    tier: str = Field(default="project")
    category: str = Field(default="decision")
    title: str = Field(min_length=1, max_length=200)
    content: str = Field(min_length=1, max_length=4000)
    source_files: list[str] = Field(default_factory=list)


async def _get_owned_workspace(workspace_id: str, user_id: str, db: AsyncSession) -> IdeWorkspace:
    ws = await db.scalar(
        select(IdeWorkspace).where(
            IdeWorkspace.id == workspace_id,
            IdeWorkspace.user_id == user_id,
        )
    )
    if not ws:
        raise HTTPException(status_code=404, detail="Workspace not found")
    return ws


async def _build_or_load_snapshot(
    ws: IdeWorkspace,
    db: AsyncSession,
    *,
    force: bool = False,
) -> ProjectSnapshot:
    snap = await db.scalar(select(ProjectSnapshot).where(ProjectSnapshot.workspace_id == ws.id))
    root = Path(ws.root_path)
    if not root.exists() or not root.is_dir():
        if snap:
            return snap
        raise HTTPException(status_code=400, detail="Workspace directory not accessible locally for indexing.")

    prev = (
        {"fingerprint": snap.fingerprint, "overview": snap.overview_json}
        if snap
        else None
    )
    overview = onboard_project(root, previous_snapshot=prev, force=force)
    if snap and overview.get("incremental_hit") and snap.mermaid_diagrams_json:
        return snap

    idx = CodebaseIndex(root)
    idx.update_incremental()
    dep_graph = idx.dependency_graph_summary()
    mermaid_data = generate_architecture_mermaid(overview, idx)

    # Strip large per-file hash blob from stored JSON summary while keeping fingerprint
    stored_overview = dict(overview)
    stored_overview.pop("file_hashes", None)

    if not snap:
        snap = ProjectSnapshot(
            workspace_id=ws.id,
            user_id=ws.user_id,
            fingerprint=overview["fingerprint"],
            overview_json=stored_overview,
            dependency_graph_json=dep_graph,
            mermaid_diagrams_json=mermaid_data,
        )
        db.add(snap)
    else:
        snap.fingerprint = overview["fingerprint"]
        snap.overview_json = stored_overview
        snap.dependency_graph_json = dep_graph
        snap.mermaid_diagrams_json = mermaid_data
        snap.updated_at = datetime.now(timezone.utc)

    await db.commit()
    await db.refresh(snap)
    return snap


@router.get("/workspaces/{workspace_id}/onboarding")
async def get_workspace_onboarding(
    workspace_id: str,
    force: bool = Query(default=False),
    caller: AuthenticatedCaller = Depends(require_caller),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    ws = await _get_owned_workspace(workspace_id, caller.user_id, db)
    snap = await _build_or_load_snapshot(ws, db, force=force)
    return {
        "workspace_id": ws.id,
        "fingerprint": snap.fingerprint,
        "overview": snap.overview_json,
        "dependency_graph": {
            "node_count": (snap.dependency_graph_json or {}).get("node_count", 0),
            "edge_count": (snap.dependency_graph_json or {}).get("edge_count", 0),
            "circular_dependencies": (snap.dependency_graph_json or {}).get("circular_dependencies", []),
        },
        "updated_at": snap.updated_at,
    }


@router.get("/workspaces/{workspace_id}/architecture")
async def get_workspace_architecture(
    workspace_id: str,
    refresh: bool = Query(default=False),
    caller: AuthenticatedCaller = Depends(require_caller),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    ws = await _get_owned_workspace(workspace_id, caller.user_id, db)
    snap = await _build_or_load_snapshot(ws, db, force=refresh)
    return {
        "workspace_id": ws.id,
        "fingerprint": snap.fingerprint,
        **(snap.mermaid_diagrams_json or {}),
        "updated_at": snap.updated_at,
    }


@router.post("/workspaces/{workspace_id}/search-hybrid")
async def search_workspace_hybrid(
    workspace_id: str,
    body: HybridSearchIn,
    caller: AuthenticatedCaller = Depends(require_caller),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    ws = await _get_owned_workspace(workspace_id, caller.user_id, db)
    root = Path(ws.root_path)
    if not root.exists():
        raise HTTPException(status_code=400, detail="Workspace directory not accessible")
    idx = CodebaseIndex(root)
    idx.update_incremental()
    retriever = HybridRetriever(idx)
    return retriever.search(
        body.query,
        focus_files=body.focus_files,
        token_budget=body.token_budget,
        top_k=body.top_k,
    )


@router.post("/workspaces/{workspace_id}/browser-test")
async def trigger_browser_verification(
    workspace_id: str,
    body: BrowserTestIn,
    caller: AuthenticatedCaller = Depends(require_caller),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    _, agent_id = await resolve_workspace_and_agent(workspace_id, caller.user_id, db)
    res = await agent_gateway.call_tool(
        agent_id,
        "browser_test",
        {
            "url": body.url,
            "routes": body.routes,
            "actions": body.actions,
            "check_mobile": body.check_mobile,
        },
        timeout=60.0,
    )
    db.add(
        SecurityAuditLog(
            user_id=caller.user_id,
            workspace_id=workspace_id,
            event_type="browser_verification",
            risk_level="low",
            tool_name="browser_test",
            target=body.url,
            allowed=not bool(res.get("blocked")),
            reason=res.get("error"),
            metadata_json={"routes": body.routes, "passed": res.get("passed")},
        )
    )
    await db.commit()
    return res


@router.get("/workspaces/{workspace_id}/memory")
async def list_workspace_memory(
    workspace_id: str,
    caller: AuthenticatedCaller = Depends(require_caller),
    db: AsyncSession = Depends(get_db),
) -> list[dict[str, Any]]:
    await _get_owned_workspace(workspace_id, caller.user_id, db)
    rows = (
        await db.scalars(
            select(MemoryEntry)
            .where(MemoryEntry.user_id == caller.user_id, MemoryEntry.workspace_id == workspace_id)
            .order_by(MemoryEntry.updated_at.desc())
        )
    ).all()
    return [
        {
            "id": r.id,
            "tier": r.tier,
            "category": r.category,
            "title": r.title,
            "content": r.content,
            "source_files": r.source_files_json or [],
            "stale": r.stale,
            "relevance_weight": r.relevance_weight,
            "created_at": r.created_at,
            "updated_at": r.updated_at,
        }
        for r in rows
    ]


@router.post("/workspaces/{workspace_id}/memory")
async def create_workspace_memory(
    workspace_id: str,
    body: MemoryCreateIn,
    caller: AuthenticatedCaller = Depends(require_caller),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    await _get_owned_workspace(workspace_id, caller.user_id, db)
    safe_title = redact_secrets(body.title)[:200]
    safe_content = redact_secrets(body.content)[:4000]
    digest = content_digest(safe_title, safe_content)

    existing = await db.scalar(
        select(MemoryEntry).where(
            MemoryEntry.user_id == caller.user_id,
            MemoryEntry.workspace_id == workspace_id,
            MemoryEntry.content_hash == digest,
        )
    )
    if existing:
        return {
            "id": existing.id,
            "tier": existing.tier,
            "category": existing.category,
            "title": existing.title,
            "content": existing.content,
            "deduplicated": True,
        }

    row = MemoryEntry(
        user_id=caller.user_id,
        workspace_id=workspace_id,
        tier=body.tier if body.tier in ("short_term", "project", "long_term") else "project",
        category=body.category,
        title=safe_title,
        content=safe_content,
        source_files_json=body.source_files,
        content_hash=digest,
    )
    db.add(row)
    await db.commit()
    await db.refresh(row)
    return {
        "id": row.id,
        "tier": row.tier,
        "category": row.category,
        "title": row.title,
        "content": row.content,
        "deduplicated": False,
    }


@router.delete("/memory/{memory_id}")
async def delete_memory_entry(
    memory_id: str,
    caller: AuthenticatedCaller = Depends(require_caller),
    db: AsyncSession = Depends(get_db),
) -> dict[str, str]:
    row = await db.scalar(
        select(MemoryEntry).where(MemoryEntry.id == memory_id, MemoryEntry.user_id == caller.user_id)
    )
    if not row:
        raise HTTPException(status_code=404, detail="Memory entry not found")
    await db.delete(row)
    await db.commit()
    return {"status": "deleted", "id": memory_id}


@router.get("/security/audit")
async def list_security_audit_logs(
    limit: int = Query(default=50, ge=1, le=200),
    caller: AuthenticatedCaller = Depends(require_caller),
    db: AsyncSession = Depends(get_db),
) -> list[dict[str, Any]]:
    rows = (
        await db.scalars(
            select(SecurityAuditLog)
            .where(SecurityAuditLog.user_id == caller.user_id)
            .order_by(SecurityAuditLog.created_at.desc())
            .limit(limit)
        )
    ).all()
    return [
        {
            "id": r.id,
            "workspace_id": r.workspace_id,
            "run_id": r.run_id,
            "event_type": r.event_type,
            "risk_level": r.risk_level,
            "tool_name": r.tool_name,
            "target": r.target,
            "allowed": r.allowed,
            "reason": r.reason,
            "metadata_json": r.metadata_json,
            "created_at": r.created_at,
        }
        for r in rows
    ]
