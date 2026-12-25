from __future__ import annotations

from datetime import datetime, timezone
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.security import AuthenticatedCaller, generate_agent_token, require_caller
from app.db import get_db
from app.models import LocalAgentDevice
from app.schemas.ide import AgentCreateIn, AgentCreateOut, AgentOut
from app.services.agent_gateway import agent_gateway

router = APIRouter(prefix="/ide/agents", tags=["local-agents"])


class AgentFoldersUpdateIn(BaseModel):
    authorized_folders: list[str]


def _serialize_agent(device: LocalAgentDevice) -> AgentOut:
    online = agent_gateway.is_online(device.id)
    live = agent_gateway.get_agent(device.id)
    return AgentOut(
        id=device.id,
        name=device.name,
        token_prefix=device.token_prefix,
        authorized_folders=live.authorized_folders if live and live.authorized_folders else (device.authorized_folders or []),
        status="online" if online else "offline",
        hostname=device.hostname,
        os_info=device.os_info,
        last_seen_at=device.last_seen_at,
        revoked_at=device.revoked_at,
        created_at=device.created_at,
    )


@router.get("", response_model=list[AgentOut])
async def list_agents(
    caller: AuthenticatedCaller = Depends(require_caller),
    db: AsyncSession = Depends(get_db),
) -> list[AgentOut]:
    rows = (
        await db.scalars(
            select(LocalAgentDevice)
            .where(LocalAgentDevice.user_id == caller.user_id)
            .order_by(LocalAgentDevice.created_at.desc())
        )
    ).all()
    return [_serialize_agent(row) for row in rows]


@router.get("/browse")
async def browse_local_folders(
    path: str = Query(default=""),
    caller: AuthenticatedCaller = Depends(require_caller),
) -> dict:
    live = agent_gateway.find_user_agent(caller.user_id)
    if not live:
        raise HTTPException(
            status_code=503,
            detail="Windows Local Agent is offline. Start the local agent to browse folders.",
        )
    return await agent_gateway.call_tool(
        live.agent_id,
        "browse_directories",
        {"path": path},
        timeout=20.0,
    )


@router.post("/pick-folder")
async def pick_local_folder(
    caller: AuthenticatedCaller = Depends(require_caller),
) -> dict:
    live = agent_gateway.find_user_agent(caller.user_id)
    if not live:
        raise HTTPException(
            status_code=503,
            detail="Windows Local Agent is offline. Start the local agent to open the folder picker.",
        )
    return await agent_gateway.call_tool(
        live.agent_id,
        "pick_folder",
        {},
        timeout=120.0,
    )


@router.post("", response_model=AgentCreateOut)
async def create_agent_pairing(
    body: AgentCreateIn,
    caller: AuthenticatedCaller = Depends(require_caller),
    db: AsyncSession = Depends(get_db),
) -> AgentCreateOut:
    raw_token, token_hash, prefix = generate_agent_token()
    device = LocalAgentDevice(
        user_id=caller.user_id,
        name=body.name.strip(),
        token_hash=token_hash,
        token_prefix=prefix,
        authorized_folders=body.authorized_folders,
        status="offline",
    )
    db.add(device)
    await db.commit()
    await db.refresh(device)
    return AgentCreateOut(
        id=device.id,
        name=device.name,
        token=raw_token,
        token_prefix=device.token_prefix,
        authorized_folders=device.authorized_folders or [],
    )


@router.post("/{agent_id}/folders", response_model=AgentOut)
async def update_agent_folders(
    agent_id: str,
    body: AgentFoldersUpdateIn,
    caller: AuthenticatedCaller = Depends(require_caller),
    db: AsyncSession = Depends(get_db),
) -> AgentOut:
    device = await db.scalar(
        select(LocalAgentDevice).where(
            LocalAgentDevice.id == agent_id,
            LocalAgentDevice.user_id == caller.user_id,
        )
    )
    if not device or device.revoked_at is not None:
        raise HTTPException(status_code=404, detail="Local agent not found")

    device.authorized_folders = body.authorized_folders
    await db.commit()
    await db.refresh(device)
    return _serialize_agent(device)


@router.delete("/{agent_id}")
async def revoke_agent(
    agent_id: str,
    caller: AuthenticatedCaller = Depends(require_caller),
    db: AsyncSession = Depends(get_db),
) -> dict[str, str]:
    device = await db.scalar(
        select(LocalAgentDevice).where(
            LocalAgentDevice.id == agent_id,
            LocalAgentDevice.user_id == caller.user_id,
        )
    )
    if not device:
        raise HTTPException(status_code=404, detail="Local agent not found")

    device.revoked_at = datetime.now(timezone.utc)
    device.status = "revoked"
    await db.commit()
    agent_gateway.unregister(device.id)
    return {"status": "revoked", "id": device.id}
