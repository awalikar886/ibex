from __future__ import annotations

from typing import Any
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.security import AuthenticatedCaller, require_caller
from app.db import get_db
from app.models import MCPServerRecord
from app.services.mcp_client import (
    mcp_client,
    validate_mcp_allowlist,
    validate_mcp_server_config,
)
from app.services.tenancy import authorize_mutation, resolve_workspace_for_caller

router = APIRouter(prefix="/ide/mcp", tags=["mcp"])


class MCPServerCreateIn(BaseModel):
    workspace_id: str
    name: str = Field(min_length=2, max_length=120)
    transport: str = Field(default="http")  # http | stdio
    endpoint_or_command: str = Field(min_length=2, max_length=500)
    args: list[str] = Field(default_factory=list)
    allowed_tools: list[str] = Field(min_length=1)


class MCPApprovalIn(BaseModel):
    tool_name: str = Field(min_length=1, max_length=160)
    arguments: dict[str, Any] = Field(default_factory=dict)
    run_id: str | None = None


class MCPCallIn(BaseModel):
    tool_name: str = Field(min_length=1, max_length=160)
    arguments: dict[str, Any] = Field(default_factory=dict)
    approval_id: str | None = None
    run_id: str | None = None


def _serialize_server(s: MCPServerRecord) -> dict[str, Any]:
    return {
        "id": s.id,
        "workspace_id": s.workspace_id,
        "name": s.name,
        "transport": s.transport,
        "endpoint_or_command": s.endpoint_or_command,
        "args": list(s.args_json or []),
        "allowed_tools": list(s.allowed_tools_json or []),
        "enabled": s.enabled,
        "created_at": s.created_at,
    }


@router.get("/servers")
async def list_mcp_servers(
    workspace_id: str,
    caller: AuthenticatedCaller = Depends(require_caller),
    db: AsyncSession = Depends(get_db),
) -> list[dict[str, Any]]:
    ws = await resolve_workspace_for_caller(workspace_id, caller, db)
    rows = (
        await db.scalars(
            select(MCPServerRecord)
            .where(MCPServerRecord.workspace_id == ws.id)
            .order_by(MCPServerRecord.created_at.desc())
        )
    ).all()
    return [_serialize_server(r) for r in rows]


@router.post("/servers")
async def register_mcp_server(
    body: MCPServerCreateIn,
    caller: AuthenticatedCaller = Depends(require_caller),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    await authorize_mutation(caller, db, workspace_id=body.workspace_id)
    try:
        validate_mcp_server_config(body.transport, body.endpoint_or_command, body.args)
        allowlist = validate_mcp_allowlist(body.allowed_tools)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    server = MCPServerRecord(
        workspace_id=body.workspace_id,
        owner_user_id=caller.user_id,
        name=body.name.strip(),
        transport=body.transport.strip().lower(),
        endpoint_or_command=body.endpoint_or_command.strip(),
        args_json=[str(a) for a in body.args],
        allowed_tools_json=allowlist,
        enabled=True,
    )
    db.add(server)
    await db.commit()
    await db.refresh(server)
    return _serialize_server(server)


@router.get("/servers/{server_id}/tools")
async def list_mcp_server_tools(
    server_id: str,
    caller: AuthenticatedCaller = Depends(require_caller),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    server = await db.get(MCPServerRecord, server_id)
    if not server:
        await authorize_mutation(caller, db)
        raise HTTPException(status_code=404, detail="MCP server not found")
    await resolve_workspace_for_caller(server.workspace_id, caller, db)
    tools = await mcp_client.list_allowed_tools(server)
    return {"server_id": server.id, "allowed_tools": list(server.allowed_tools_json or []), "tools": tools}


@router.post("/servers/{server_id}/request-approval")
async def request_mcp_call_approval(
    server_id: str,
    body: MCPApprovalIn,
    caller: AuthenticatedCaller = Depends(require_caller),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    server = await db.get(MCPServerRecord, server_id)
    if not server:
        await authorize_mutation(caller, db)
        raise HTTPException(status_code=404, detail="MCP server not found")
    await authorize_mutation(caller, db, workspace_id=server.workspace_id)
    try:
        req = await mcp_client.create_call_approval(
            db,
            server=server,
            user_id=caller.user_id,
            tool_name=body.tool_name,
            arguments=body.arguments,
            run_id=body.run_id,
        )
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    return {
        "approval_id": req.id,
        "status": req.status,
        "operation_hash": req.operation_hash,
        "expires_at": req.expires_at,
    }


@router.post("/servers/{server_id}/call")
async def call_mcp_server_tool(
    server_id: str,
    body: MCPCallIn,
    caller: AuthenticatedCaller = Depends(require_caller),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    server = await db.get(MCPServerRecord, server_id)
    if not server:
        await authorize_mutation(caller, db)
        raise HTTPException(status_code=404, detail="MCP server not found")
    await authorize_mutation(caller, db, workspace_id=server.workspace_id)
    try:
        result = await mcp_client.call_tool(
            db,
            server=server,
            user_id=caller.user_id,
            tool_name=body.tool_name,
            arguments=body.arguments,
            approval_id=body.approval_id,
            run_id=body.run_id,
        )
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return {"server_id": server.id, "tool_name": body.tool_name, "result": result}


@router.delete("/servers/{server_id}")
async def delete_mcp_server(
    server_id: str,
    caller: AuthenticatedCaller = Depends(require_caller),
    db: AsyncSession = Depends(get_db),
) -> dict[str, str]:
    server = await db.get(MCPServerRecord, server_id)
    if not server:
        await authorize_mutation(caller, db)
        raise HTTPException(status_code=404, detail="MCP server not found")
    await authorize_mutation(caller, db, workspace_id=server.workspace_id)
    await db.delete(server)
    await db.commit()
    return {"status": "deleted", "id": server_id}
