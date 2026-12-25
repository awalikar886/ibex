from __future__ import annotations

import asyncio
import json
import uuid
from dataclasses import dataclass, field
from typing import Any
from fastapi import HTTPException, WebSocket

from app.services.event_bus import event_bus


@dataclass
class ConnectedAgent:
    agent_id: str
    user_id: str
    websocket: WebSocket
    authorized_folders: list[str] = field(default_factory=list)
    hostname: str | None = None
    os_info: str | None = None


class AgentGateway:
    """Tracks live Windows Local Agent WebSocket connections and executes RPC tool calls."""

    def __init__(self) -> None:
        self._agents: dict[str, ConnectedAgent] = {}
        self._pending: dict[str, tuple[str, asyncio.Future[dict[str, Any]]]] = {}

    def register(self, conn: ConnectedAgent) -> None:
        self._agents[conn.agent_id] = conn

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

    def is_online(self, agent_id: str | None) -> bool:
        return bool(agent_id and agent_id in self._agents)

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
        elif msg_type == "terminal_chunk":
            run_id = data.get("run_id")
            workspace_id = data.get("workspace_id")
            if run_id:
                await event_bus.publish(f"ide:run:{run_id}", data)
            if workspace_id:
                await event_bus.publish(f"ide:workspace:{workspace_id}", data)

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

        request_id = str(uuid.uuid4())
        loop = asyncio.get_running_loop()
        future: asyncio.Future[dict[str, Any]] = loop.create_future()
        self._pending[request_id] = (agent_id, future)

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
            raise HTTPException(
                status_code=504,
                detail=f"Local agent tool '{tool_name}' timed out after {timeout}s",
            ) from exc
        except Exception:
            self._pending.pop(request_id, None)
            raise

        if not response.get("ok", False):
            raise HTTPException(
                status_code=400,
                detail=response.get("error") or f"Local agent tool '{tool_name}' failed",
            )
        return response.get("result") or {}


agent_gateway = AgentGateway()
