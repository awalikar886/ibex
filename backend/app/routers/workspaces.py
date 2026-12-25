from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.security import AuthenticatedCaller, require_caller
from app.db import get_db
from app.models import IdeWorkspace, LocalAgentDevice, Team
from app.schemas.ide import (
    FileWriteIn,
    SearchCodeIn,
    TerminalExecIn,
    WorkspaceCreateIn,
    WorkspaceOut,
)
from app.services.agent_gateway import agent_gateway
from app.services.tenancy import (
    WRITE_CAPABLE_ROLES,
    list_accessible_workspaces,
    require_org_role,
    resolve_workspace_for_caller,
)

router = APIRouter(prefix="/ide/workspaces", tags=["workspaces"])


class GitRollbackIn(BaseModel):
    paths: list[str] | None = None
    target_ref: str | None = None


def _serialize_workspace(ws: IdeWorkspace) -> WorkspaceOut:
    return WorkspaceOut(
        id=ws.id,
        name=ws.name,
        root_path=ws.root_path,
        organization_id=getattr(ws, "organization_id", None),
        team_id=getattr(ws, "team_id", None),
        agent_id=ws.agent_id,
        agent_status="online" if agent_gateway.is_online(ws.agent_id) else "offline",
        is_active=ws.is_active,
        git_branch=ws.git_branch,
        created_at=ws.created_at,
        updated_at=ws.updated_at,
    )


async def resolve_workspace_and_agent(
    workspace_id: str,
    user_id: str,
    db: AsyncSession,
    *,
    require_write: bool = False,
) -> tuple[IdeWorkspace, str]:
    ws = await resolve_workspace_for_caller(
        workspace_id,
        AuthenticatedCaller(user_id=user_id),
        db,
        require_write=require_write,
    )

    agent_id = ws.agent_id
    if not agent_id or not agent_gateway.is_online(agent_id):
        live = agent_gateway.find_user_agent(user_id)
        if live:
            agent_id = live.agent_id
            ws.agent_id = agent_id
            await db.commit()
    if not agent_id or not agent_gateway.is_online(agent_id):
        raise HTTPException(
            status_code=503,
            detail="No online Windows Local Agent attached to this workspace",
        )
    return ws, agent_id


@router.get("", response_model=list[WorkspaceOut])
async def list_workspaces(
    caller: AuthenticatedCaller = Depends(require_caller),
    db: AsyncSession = Depends(get_db),
) -> list[WorkspaceOut]:
    rows = await list_accessible_workspaces(caller, db)
    return [_serialize_workspace(row) for row in rows]


@router.post("", response_model=WorkspaceOut)
async def create_workspace(
    body: WorkspaceCreateIn,
    caller: AuthenticatedCaller = Depends(require_caller),
    db: AsyncSession = Depends(get_db),
) -> WorkspaceOut:
    if body.organization_id:
        await require_org_role(body.organization_id, caller.user_id, db, WRITE_CAPABLE_ROLES)
        if body.team_id:
            team = await db.scalar(
                select(Team).where(Team.id == body.team_id, Team.organization_id == body.organization_id)
            )
            if not team:
                raise HTTPException(status_code=404, detail="Team not found in organization")
    agent_id = body.agent_id
    if agent_id:
        agent = await db.scalar(
            select(LocalAgentDevice).where(
                LocalAgentDevice.id == agent_id,
                LocalAgentDevice.user_id == caller.user_id,
                LocalAgentDevice.revoked_at.is_(None),
            )
        )
        if not agent:
            raise HTTPException(status_code=404, detail="Selected local agent not found")
    else:
        live = agent_gateway.find_user_agent(caller.user_id)
        if live:
            agent_id = live.agent_id

    root_path = body.root_path.strip()
    if agent_id and agent_gateway.is_online(agent_id):
        auth_res = await agent_gateway.call_tool(
            agent_id,
            "authorize_folder",
            {"folder": root_path},
            timeout=15.0,
        )
        updated_folders = auth_res.get("authorized_folders")
        if isinstance(updated_folders, list):
            live_conn = agent_gateway.get_agent(agent_id)
            if live_conn:
                live_conn.authorized_folders = updated_folders
            device = await db.get(LocalAgentDevice, agent_id)
            if device:
                device.authorized_folders = updated_folders
        if auth_res.get("added"):
            root_path = str(auth_res["added"])

    ws = IdeWorkspace(
        user_id=caller.user_id,
        organization_id=body.organization_id,
        team_id=body.team_id or caller.team_id,
        agent_id=agent_id,
        name=body.name.strip(),
        root_path=root_path,
    )
    db.add(ws)
    await db.commit()
    await db.refresh(ws)
    return _serialize_workspace(ws)


@router.delete("/{workspace_id}")
async def delete_workspace(
    workspace_id: str,
    caller: AuthenticatedCaller = Depends(require_caller),
    db: AsyncSession = Depends(get_db),
) -> dict[str, str]:
    ws = await db.scalar(
        select(IdeWorkspace).where(
            IdeWorkspace.id == workspace_id,
            IdeWorkspace.user_id == caller.user_id,
        )
    )
    if not ws:
        raise HTTPException(status_code=404, detail="Workspace not found")
    await db.delete(ws)
    await db.commit()
    return {"status": "deleted", "id": workspace_id}


@router.get("/{workspace_id}/files")
async def list_workspace_files(
    workspace_id: str,
    subpath: str = Query(default=""),
    max_depth: int = Query(default=4, ge=1, le=10),
    caller: AuthenticatedCaller = Depends(require_caller),
    db: AsyncSession = Depends(get_db),
) -> dict:
    ws, agent_id = await resolve_workspace_and_agent(workspace_id, caller.user_id, db)
    return await agent_gateway.call_tool(
        agent_id,
        "list_files",
        {"root_path": ws.root_path, "subpath": subpath, "max_depth": max_depth},
    )


@router.get("/{workspace_id}/file")
async def read_workspace_file(
    workspace_id: str,
    path: str = Query(..., min_length=1),
    start_line: int | None = Query(default=None, ge=1),
    end_line: int | None = Query(default=None, ge=1),
    caller: AuthenticatedCaller = Depends(require_caller),
    db: AsyncSession = Depends(get_db),
) -> dict:
    ws, agent_id = await resolve_workspace_and_agent(workspace_id, caller.user_id, db)
    return await agent_gateway.call_tool(
        agent_id,
        "read_file",
        {
            "root_path": ws.root_path,
            "path": path,
            "start_line": start_line,
            "end_line": end_line,
        },
    )


@router.put("/{workspace_id}/file")
async def write_workspace_file(
    workspace_id: str,
    body: FileWriteIn,
    caller: AuthenticatedCaller = Depends(require_caller),
    db: AsyncSession = Depends(get_db),
) -> dict:
    ws, agent_id = await resolve_workspace_and_agent(workspace_id, caller.user_id, db)
    return await agent_gateway.call_tool(
        agent_id,
        "write_file",
        {"root_path": ws.root_path, "path": body.path, "content": body.content},
    )


@router.post("/{workspace_id}/search")
async def search_workspace_code(
    workspace_id: str,
    body: SearchCodeIn,
    caller: AuthenticatedCaller = Depends(require_caller),
    db: AsyncSession = Depends(get_db),
) -> dict:
    ws, agent_id = await resolve_workspace_and_agent(workspace_id, caller.user_id, db)
    return await agent_gateway.call_tool(
        agent_id,
        "search_code",
        {
            "root_path": ws.root_path,
            "query": body.query,
            "glob": body.glob,
            "max_results": body.max_results,
        },
    )


@router.get("/{workspace_id}/git/status")
async def workspace_git_status(
    workspace_id: str,
    caller: AuthenticatedCaller = Depends(require_caller),
    db: AsyncSession = Depends(get_db),
) -> dict:
    ws, agent_id = await resolve_workspace_and_agent(workspace_id, caller.user_id, db)
    result = await agent_gateway.call_tool(
        agent_id,
        "git_status",
        {"root_path": ws.root_path},
    )
    branch = result.get("branch")
    if branch and branch != ws.git_branch:
        ws.git_branch = branch
        await db.commit()
    return result


@router.get("/{workspace_id}/git/diff")
async def workspace_git_diff(
    workspace_id: str,
    staged: bool = Query(default=False),
    path: str | None = Query(default=None),
    caller: AuthenticatedCaller = Depends(require_caller),
    db: AsyncSession = Depends(get_db),
) -> dict:
    ws, agent_id = await resolve_workspace_and_agent(workspace_id, caller.user_id, db)
    return await agent_gateway.call_tool(
        agent_id,
        "git_diff",
        {"root_path": ws.root_path, "staged": staged, "path": path},
    )


@router.post("/{workspace_id}/git/rollback")
async def workspace_git_rollback(
    workspace_id: str,
    body: GitRollbackIn,
    caller: AuthenticatedCaller = Depends(require_caller),
    db: AsyncSession = Depends(get_db),
) -> dict:
    ws, agent_id = await resolve_workspace_and_agent(workspace_id, caller.user_id, db)
    return await agent_gateway.call_tool(
        agent_id,
        "git_rollback",
        {
            "root_path": ws.root_path,
            "paths": body.paths,
            "target_ref": body.target_ref or "HEAD",
        },
        timeout=30.0,
    )


@router.post("/{workspace_id}/terminal/exec")
async def workspace_terminal_exec(
    workspace_id: str,
    body: TerminalExecIn,
    caller: AuthenticatedCaller = Depends(require_caller),
    db: AsyncSession = Depends(get_db),
) -> dict:
    from hermes.brain.algorithms import assess_operation_risk

    assessment = assess_operation_risk("run_command", {"command": body.command})
    if assessment.blocked:
        raise HTTPException(status_code=403, detail=assessment.block_reason or "Command blocked by security policy")

    ws, agent_id = await resolve_workspace_and_agent(workspace_id, caller.user_id, db)
    return await agent_gateway.call_tool(
        agent_id,
        "run_command",
        {
            "root_path": ws.root_path,
            "command": body.command,
            "timeout_seconds": body.timeout_seconds,
            "workspace_id": ws.id,
        },
        timeout=float(body.timeout_seconds) + 10.0,
    )
