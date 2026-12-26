from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from datetime import datetime, timezone
import json
import time
from typing import Any
import uuid

from fastapi import HTTPException, WebSocket

from app.config import get_settings
from app.redis_client import get_redis
from app.services.event_bus import event_bus
from app.telemetry import PerformanceSpan, telemetry_store

MAX_PENDING_RPC = 256
AGENT_REGISTRY_TTL_SECONDS = 90


@dataclass
class ConnectedAgent:
    agent_id: str
    user_id: str
    websocket: WebSocket
    authorized_folders: list[str] = field(default_factory=list)
    hostname: str | None = None
    os_info: str | None = None


class AgentGateway:
    """Tracks live Windows Local Agent WS connections, syncs registry to Redis, and executes bounded RPC calls."""

    def __init__(self, *, max_pending: int = MAX_PENDING_RPC) -> None:
        self._agents: dict[str, ConnectedAgent] = {}
        self._pending: dict[str, tuple[str, asyncio.Future[dict[str, Any]]]] = {}
        self._max_pending = max(1, int(max_pending))

    def register(self, conn: ConnectedAgent) -> None:
        self._agents[conn.agent_id] = conn

    async def register_redis(self, conn: ConnectedAgent) -> None:
        self.register(conn)
        payload = {
            "agent_id": conn.agent_id,
            "user_id": conn.user_id,
            "worker_id": get_settings().worker_id,
            "authorized_folders": list(conn.authorized_folders or []),
            "hostname": conn.hostname,
            "os_info": conn.os_info,
            "status": "online",
            "last_seen_at": datetime.now(timezone.utc).isoformat(),
        }
        try:
            redis = get_redis()
            await redis.set(
                f"ibex:agent:online:{conn.agent_id}",
                json.dumps(payload),
                ex=AGENT_REGISTRY_TTL_SECONDS,
            )
            await redis.sadd("ibex:agents:online", conn.agent_id)
            await redis.sadd(f"ibex:user:{conn.user_id}:agents", conn.agent_id)
        except Exception:
            pass

    async def heartbeat_redis(self, agent_id: str) -> None:
        conn = self._agents.get(agent_id)
        try:
            redis = get_redis()
            key = f"ibex:agent:online:{agent_id}"
            raw = await redis.get(key)
            if raw:
                data = json.loads(raw)
                data["last_seen_at"] = datetime.now(timezone.utc).isoformat()
                if conn:
                    data["authorized_folders"] = list(conn.authorized_folders or [])
                await redis.set(key, json.dumps(data), ex=AGENT_REGISTRY_TTL_SECONDS)
            elif conn:
                await self.register_redis(conn)
        except Exception:
            pass

    def unregister(self, agent_id: str) -> None:
        self._agents.pop(agent_id, None)
        for req_id, (owner_id, future) in list(self._pending.items()):
            if owner_id != agent_id:
                continue
            if not future.done():
                future.set_exception(
                    HTTPException(status_code=503, detail="Windows Local Agent disconnected")
                )
            self._pending.pop(req_id, None)

    async def unregister_redis(self, agent_id: str, user_id: str | None = None) -> None:
        conn = self._agents.get(agent_id)
        uid = user_id or (conn.user_id if conn else None)
        self.unregister(agent_id)
        try:
            redis = get_redis()
            await redis.delete(f"ibex:agent:online:{agent_id}")
            await redis.srem("ibex:agents:online", agent_id)
            if uid:
                await redis.srem(f"ibex:user:{uid}:agents", agent_id)
        except Exception:
            pass

    async def get_redis_agent(self, agent_id: str) -> dict[str, Any] | None:
        local = self._agents.get(agent_id)
        if local:
            return {
                "agent_id": local.agent_id,
                "user_id": local.user_id,
                "authorized_folders": list(local.authorized_folders or []),
                "hostname": local.hostname,
                "os_info": local.os_info,
                "status": "online",
            }
        try:
            redis = get_redis()
            raw = await redis.get(f"ibex:agent:online:{agent_id}")
            if raw:
                return json.loads(raw)
        except Exception:
            pass
        return None

    async def list_online_for_user(self, user_id: str) -> list[dict[str, Any]]:
        out: dict[str, dict[str, Any]] = {}
        for conn in self._agents.values():
            if conn.user_id == user_id:
                out[conn.agent_id] = {
                    "agent_id": conn.agent_id,
                    "user_id": conn.user_id,
                    "authorized_folders": list(conn.authorized_folders or []),
                    "hostname": conn.hostname,
                    "os_info": conn.os_info,
                    "status": "online",
                }
        try:
            redis = get_redis()
            ids = await redis.smembers(f"ibex:user:{user_id}:agents")
            for aid in ids:
                aid_str = aid.decode("utf-8") if isinstance(aid, bytes) else str(aid)
                raw = await redis.get(f"ibex:agent:online:{aid_str}")
                if raw:
                    out.setdefault(aid_str, json.loads(raw))
                else:
                    await redis.srem(f"ibex:user:{user_id}:agents", aid_str)
                    await redis.srem("ibex:agents:online", aid_str)
        except Exception:
            pass
        return list(out.values())

    def is_online(self, agent_id: str | None) -> bool:
        return bool(agent_id and agent_id in self._agents)

    async def is_online_anywhere(self, agent_id: str | None) -> bool:
        if not agent_id:
            return False
        if self.is_online(agent_id):
            return True
        return (await self.get_redis_agent(agent_id)) is not None

    def get_agent(self, agent_id: str) -> ConnectedAgent | None:
        return self._agents.get(agent_id)

    def find_user_agent(self, user_id: str) -> ConnectedAgent | None:
        for conn in self._agents.values():
            if conn.user_id == user_id:
                return conn
        return None

    async def handle_agent_message(self, agent_id: str, raw: str) -> None:
        data = json.loads(raw)
        msg_type = data.get("type")
        await self.heartbeat_redis(agent_id)
        if msg_type == "rpc_response":
            req_id = data.get("request_id")
            entry = self._pending.pop(req_id, None)
            future = entry[1] if entry else None
            if future and not future.done():
                future.set_result(data)
        elif msg_type == "file_event":
            workspace_id = data.get("workspace_id")
            if workspace_id:
                await event_bus.publish(f"ide:workspace:{workspace_id}", data)
                asyncio.create_task(self._schedule_watcher_sync(str(workspace_id)))
        elif msg_type == "terminal_chunk":
            run_id = data.get("run_id")
            workspace_id = data.get("workspace_id")
            if run_id:
                await event_bus.publish(f"ide:run:{run_id}", data)
            if workspace_id:
                await event_bus.publish(f"ide:workspace:{workspace_id}", data)

    async def _schedule_watcher_sync(self, workspace_id: str) -> None:
        try:
            from app.db import get_session_factory
            from app.models import IdeWorkspace
            from app.services.indexing_service import schedule_background_indexing

            async with get_session_factory()() as db:
                ws = await db.get(IdeWorkspace, workspace_id)
                if ws:
                    schedule_background_indexing(
                        workspace_id=ws.id,
                        user_id=ws.user_id,
                        root_path=ws.root_path,
                        trigger="watcher",
                    )
        except Exception:
            pass

    async def call_tool(
        self,
        agent_id: str,
        tool_name: str,
        arguments: dict[str, Any],
        timeout: float = 60.0,
    ) -> dict[str, Any]:
        conn = self._agents.get(agent_id)
        if not conn:
            raise HTTPException(
                status_code=503,
                detail="Windows Local Agent is offline. Start the local agent and verify pairing.",
            )
        if len(self._pending) >= self._max_pending:
            raise HTTPException(
                status_code=429,
                detail=f"Local agent RPC queue capacity ({self._max_pending}) reached; retry shortly.",
            )

        request_id = str(uuid.uuid4())
        loop = asyncio.get_running_loop()
        future: asyncio.Future[dict[str, Any]] = loop.create_future()
        self._pending[request_id] = (agent_id, future)

        started = time.perf_counter()
        try:
            await conn.websocket.send_json(
                {
                    "type": "rpc_request",
                    "request_id": request_id,
                    "tool": tool_name,
                    "arguments": arguments,
                }
            )
            response = await asyncio.wait_for(future, timeout=timeout)
        except TimeoutError as exc:
            self._pending.pop(request_id, None)
            telemetry_store.record_span(
                PerformanceSpan(
                    category="local_tool",
                    name=tool_name,
                    duration_ms=(time.perf_counter() - started) * 1000.0,
                    run_id=arguments.get("run_id"),
                    status="timeout",
                    metadata={"agent_id": agent_id},
                )
            )
            raise HTTPException(
                status_code=504,
                detail=f"Local agent tool '{tool_name}' timed out after {timeout}s",
            ) from exc
        except Exception:
            self._pending.pop(request_id, None)
            telemetry_store.record_span(
                PerformanceSpan(
                    category="local_tool",
                    name=tool_name,
                    duration_ms=(time.perf_counter() - started) * 1000.0,
                    run_id=arguments.get("run_id"),
                    status="error",
                    metadata={"agent_id": agent_id},
                )
            )
            raise

        elapsed_ms = (time.perf_counter() - started) * 1000.0
        telemetry_store.record_span(
            PerformanceSpan(
                category="local_tool",
                name=tool_name,
                duration_ms=elapsed_ms,
                run_id=arguments.get("run_id"),
                status="ok" if response.get("ok", False) else "error",
                metadata={"agent_id": agent_id},
            )
        )
        if not response.get("ok", False):
            raise HTTPException(
                status_code=400,
                detail=response.get("error") or f"Local agent tool '{tool_name}' failed",
            )
        return response.get("result") or {}


agent_gateway = AgentGateway()
