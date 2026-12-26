from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from fastapi import APIRouter, Query, WebSocket, WebSocketDisconnect
from sqlalchemy import select

from app.auth.security import hash_agent_token, verify_ws_token
from app.config import get_settings
from app.db import get_session_factory
from app.models import AgentRun, IdeWorkspace, LocalAgentDevice
from app.services.agent_gateway import ConnectedAgent, agent_gateway
from app.services.event_bus import event_bus

router = APIRouter(tags=["websockets"])


@router.websocket("/ws/agent")
async def local_agent_ws(
    websocket: WebSocket,
    token: str | None = Query(default=None),
) -> None:
    auth_header = websocket.headers.get("authorization", "")
    raw_token = token or (
        auth_header[7:].strip() if auth_header.lower().startswith("bearer ") else ""
    )
    if not raw_token:
        await websocket.close(code=4401, reason="Missing agent token")
        return

    token_hash = hash_agent_token(raw_token)
    factory = get_session_factory()
    async with factory() as db:
        device = await db.scalar(
            select(LocalAgentDevice).where(
                LocalAgentDevice.token_hash == token_hash,
                LocalAgentDevice.revoked_at.is_(None),
            )
        )
        if not device:
            await websocket.close(code=4401, reason="Invalid or revoked agent token")
            return

        await websocket.accept()
        hello = await websocket.receive_json()
        folders = hello.get("authorized_folders") or device.authorized_folders or []
        hostname = hello.get("hostname")
        os_info = hello.get("os_info")

        device.status = "online"
        device.hostname = hostname
        device.os_info = os_info
        device.authorized_folders = folders
        device.last_seen_at = datetime.now(timezone.utc)
        await db.commit()
        agent_id = device.id
        user_id = device.user_id

    conn = ConnectedAgent(
        agent_id=agent_id,
        user_id=user_id,
        websocket=websocket,
        authorized_folders=folders,
        hostname=hostname,
        os_info=os_info,
    )
    await agent_gateway.register_redis(conn)

    try:
        while True:
            raw = await websocket.receive_text()
            await agent_gateway.handle_agent_message(agent_id, raw)
    except WebSocketDisconnect:
        pass
    finally:
        await agent_gateway.unregister_redis(agent_id, user_id)
        async with factory() as db:
            device = await db.get(LocalAgentDevice, agent_id)
            if device and device.revoked_at is None:
                device.status = "offline"
                device.last_seen_at = datetime.now(timezone.utc)
                await db.commit()


async def _stream_channel(websocket: WebSocket, channel: str) -> None:
    queue = event_bus.subscribe_local(channel)
    try:
        while True:
            try:
                event = await asyncio.wait_for(queue.get(), timeout=20.0)
                await websocket.send_json(event)
            except TimeoutError:
                await websocket.send_json({"type": "heartbeat"})
    finally:
        event_bus.unsubscribe_local(channel, queue)


@router.websocket("/ws/ide/runs/{run_id}")
async def run_events_ws(
    websocket: WebSocket,
    run_id: str,
    token: str = Query(...),
) -> None:
    settings = get_settings()
    origin = (websocket.headers.get("origin") or "").strip().rstrip("/")
    if settings.is_production and origin and origin not in settings.parsed_cors_origins():
        await websocket.close(code=4403, reason="WebSocket origin not allowed")
        return
    try:
        caller = verify_ws_token(token)
    except Exception:
        await websocket.close(code=4401, reason="Invalid WebSocket token")
        return

    factory = get_session_factory()
    async with factory() as db:
        run = await db.scalar(
            select(AgentRun).where(
                AgentRun.id == run_id,
                AgentRun.user_id == caller.user_id,
            )
        )
        if not run:
            await websocket.close(code=4404, reason="Run not found")
            return

    await websocket.accept()
    try:
        await _stream_channel(websocket, f"ide:run:{run_id}")
    except WebSocketDisconnect:
        pass


@router.websocket("/ws/ide/workspaces/{workspace_id}")
async def workspace_events_ws(
    websocket: WebSocket,
    workspace_id: str,
    token: str = Query(...),
) -> None:
    settings = get_settings()
    origin = (websocket.headers.get("origin") or "").strip().rstrip("/")
    if settings.is_production and origin and origin not in settings.parsed_cors_origins():
        await websocket.close(code=4403, reason="WebSocket origin not allowed")
        return
    try:
        caller = verify_ws_token(token)
    except Exception:
        await websocket.close(code=4401, reason="Invalid WebSocket token")
        return

    factory = get_session_factory()
    async with factory() as db:
        ws = await db.scalar(
            select(IdeWorkspace).where(
                IdeWorkspace.id == workspace_id,
                IdeWorkspace.user_id == caller.user_id,
            )
        )
        if not ws:
            await websocket.close(code=4404, reason="Workspace not found")
            return

    await websocket.accept()
    try:
        await _stream_channel(websocket, f"ide:workspace:{workspace_id}")
    except WebSocketDisconnect:
        pass
