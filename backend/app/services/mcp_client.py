from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
import json
from typing import Any

import httpx
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.models import ApprovalRequest, MCPServerRecord, SecurityAuditLog
from app.observability import log_event, metrics
from app.services.approval_service import approval_coordinator, compute_operation_hash

MAX_MCP_STDIO_OUTPUT_BYTES = 1_000_000
MAX_MCP_TOOL_CALL_TIMEOUT = 30.0
ALLOWED_STDIO_EXECUTABLES = frozenset({"npx", "uvx", "node", "python", "python3"})


def validate_mcp_allowlist(allowed_tools: list[str]) -> list[str]:
    clean: list[str] = []
    for raw in allowed_tools:
        name = str(raw).strip()
        if not name or "*" in name or "?" in name:
            raise ValueError(
                f"Invalid MCP allowed_tools entry '{raw}': explicit non-wildcard tool names are required."
            )
        if name not in clean:
            clean.append(name)
    if not clean:
        raise ValueError("MCP server must declare at least one explicitly allowed tool.")
    return clean


def validate_mcp_server_config(transport: str, endpoint_or_command: str, args: list[str] | None = None) -> None:
    t = transport.strip().lower()
    target = endpoint_or_command.strip()
    if t == "http":
        if not (target.startswith("https://") or target.startswith("http://")):
            raise ValueError("HTTP MCP server endpoint must start with http:// or https://")
        return
    if t == "stdio":
        exe = target.split()[0].lower() if target else ""
        if exe not in ALLOWED_STDIO_EXECUTABLES:
            raise ValueError(
                f"Unsafe stdio MCP executable '{target}'. Permitted executables: {sorted(ALLOWED_STDIO_EXECUTABLES)}."
            )
        for arg in args or []:
            if any(ch in str(arg) for ch in ("\n", "\r", "\0")):
                raise ValueError("MCP stdio arguments cannot contain control characters.")
        return
    raise ValueError(f"Unsupported MCP transport '{transport}'; expected 'http' or 'stdio'.")


def assert_tool_allowed(server: MCPServerRecord, tool_name: str) -> None:
    if not server.enabled:
        raise PermissionError(f"MCP server '{server.name}' is disabled.")
    allowed = {str(t).strip() for t in (server.allowed_tools_json or [])}
    if tool_name not in allowed:
        raise PermissionError(
            f"MCP tool '{tool_name}' is blocked by server '{server.name}' allow-list ({sorted(allowed)})."
        )


class MCPClientService:
    """MCP JSON-RPC 2.0 client enforcing per-server tool allow-lists and per-call human approval."""

    async def _rpc_http(
        self,
        endpoint: str,
        method: str,
        params: dict[str, Any],
        timeout: float = MAX_MCP_TOOL_CALL_TIMEOUT,
    ) -> dict[str, Any]:
        payload = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}
        async with httpx.AsyncClient(timeout=httpx.Timeout(timeout, connect=5.0)) as client:
            resp = await client.post(endpoint, json=payload)
            resp.raise_for_status()
            data = resp.json()
        if isinstance(data, dict) and data.get("error"):
            err = data["error"]
            raise RuntimeError(f"MCP server returned error: {err}")
        if isinstance(data, dict) and "result" in data:
            return dict(data["result"] or {})
        return dict(data) if isinstance(data, dict) else {"value": data}

    async def _rpc_stdio(
        self,
        command: str,
        args: list[str],
        method: str,
        params: dict[str, Any],
        timeout: float = MAX_MCP_TOOL_CALL_TIMEOUT,
    ) -> dict[str, Any]:
        proc = await asyncio.create_subprocess_exec(
            command,
            *[str(a) for a in args],
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        req_line = (json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}) + "\n").encode("utf-8")
        try:
            stdout_b, stderr_b = await asyncio.wait_for(proc.communicate(req_line), timeout=timeout)
        except TimeoutError as exc:
            proc.kill()
            await proc.wait()
            raise RuntimeError(f"Stdio MCP server '{command}' timed out after {timeout}s") from exc

        if proc.returncode not in (0, None):
            err_txt = stderr_b[:2000].decode("utf-8", errors="replace")
            raise RuntimeError(f"Stdio MCP server exited {proc.returncode}: {err_txt}")

        raw_out = stdout_b[:MAX_MCP_STDIO_OUTPUT_BYTES].decode("utf-8", errors="replace")
        for line in raw_out.splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                msg = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(msg, dict) and msg.get("id") == 1:
                if msg.get("error"):
                    raise RuntimeError(f"MCP stdio error: {msg['error']}")
                return dict(msg.get("result") or {})
        raise RuntimeError("Stdio MCP server did not return a JSON-RPC response.")

    async def _send_rpc(self, server: MCPServerRecord, method: str, params: dict[str, Any]) -> dict[str, Any]:
        if server.transport == "http":
            return await self._rpc_http(server.endpoint_or_command, method, params)
        if server.transport == "stdio":
            return await self._rpc_stdio(server.endpoint_or_command, list(server.args_json or []), method, params)
        raise ValueError(f"Unsupported MCP transport: {server.transport}")

    async def list_allowed_tools(self, server: MCPServerRecord) -> list[dict[str, Any]]:
        """Lists upstream MCP tools filtered strictly through the server allow-list."""
        res = await self._send_rpc(server, "tools/list", {})
        allowed = set(str(t) for t in (server.allowed_tools_json or []))
        tools = res.get("tools") or []
        return [t for t in tools if isinstance(t, dict) and str(t.get("name") or "") in allowed]

    async def create_call_approval(
        self,
        db: AsyncSession,
        *,
        server: MCPServerRecord,
        user_id: str,
        tool_name: str,
        arguments: dict[str, Any],
        run_id: str | None = None,
    ) -> ApprovalRequest:
        assert_tool_allowed(server, tool_name)
        op_hash = compute_operation_hash(
            server.workspace_id,
            f"mcp:{server.id}:{tool_name}",
            arguments,
        )
        now = datetime.now(timezone.utc)
        expires_at = now + timedelta(seconds=get_settings().approval_timeout_seconds)
        req = ApprovalRequest(
            run_id=run_id,
            workspace_id=server.workspace_id,
            user_id=user_id,
            tool_execution_id=None,
            action_type=f"mcp:{server.name}:{tool_name}",
            operation_hash=op_hash,
            title=f"MCP call {server.name}.{tool_name}",
            description=(
                f"Execute allow-listed MCP tool '{tool_name}' on server '{server.name}' "
                f"with args keys {sorted(arguments.keys())}."
            ),
            risk_level="high",
            payload_json={
                "mcp_server_id": server.id,
                "tool_name": tool_name,
                "arguments": arguments,
            },
            status="pending",
            expires_at=expires_at,
        )
        db.add(req)
        await db.commit()
        await db.refresh(req)
        metrics.inc("mcp_approvals_requested_total")
        return req

    async def call_tool(
        self,
        db: AsyncSession,
        *,
        server: MCPServerRecord,
        user_id: str,
        tool_name: str,
        arguments: dict[str, Any],
        approval_id: str | None = None,
        run_id: str | None = None,
    ) -> dict[str, Any]:
        """Executes an MCP tool ONLY if explicitly allow-listed AND backed by a fresh single-use approval."""
        assert_tool_allowed(server, tool_name)
        expected_hash = compute_operation_hash(
            server.workspace_id,
            f"mcp:{server.id}:{tool_name}",
            arguments,
        )

        if approval_id:
            app = await db.get(ApprovalRequest, approval_id)
            if not app or app.user_id != user_id or app.workspace_id != server.workspace_id:
                raise PermissionError("MCP call approval not found for caller workspace.")
            if app.status != "approved":
                raise PermissionError(
                    f"MCP call requires an approved single-use approval (current status: {app.status})."
                )
            if app.operation_hash != expected_hash:
                raise PermissionError("MCP call arguments or tool do not match approved operation hash.")
            now = datetime.now(timezone.utc)
            exp = app.expires_at if app.expires_at.tzinfo else app.expires_at.replace(tzinfo=timezone.utc)
            if exp <= now:
                app.status = "expired"
                await db.commit()
                raise PermissionError("MCP approval has expired.")
            # Consume immediately so an approval cannot be replayed on a second MCP call
            app.status = "executed"
            app.decided_at = now
            await db.commit()
        elif run_id:
            decision, note = await approval_coordinator.request_and_wait(
                run_id=run_id,
                user_id=user_id,
                workspace_id=server.workspace_id,
                tool_execution_id=None,
                action_type=f"mcp:{server.id}:{tool_name}",
                title=f"MCP call {server.name}.{tool_name}",
                description=f"Execute allow-listed MCP tool '{tool_name}' on server '{server.name}'.",
                risk_level="high",
                payload_json={"mcp_server_id": server.id, "tool_name": tool_name, "arguments": arguments},
            )
            if decision != "approved":
                raise PermissionError(f"MCP call rejected ({decision}: {note or 'denied'})")
        else:
            raise PermissionError(
                "Approval is required on every MCP call (provide a single-use approval_id or run_id)."
            )

        metrics.inc("mcp_calls_executed_total")
        result = await self._send_rpc(server, "tools/call", {"name": tool_name, "arguments": arguments})
        db.add(
            SecurityAuditLog(
                user_id=user_id,
                workspace_id=server.workspace_id,
                run_id=run_id,
                event_type="mcp_tool_executed",
                risk_level="high",
                tool_name=f"mcp:{server.name}:{tool_name}",
                target=f"mcp:{server.id}:{tool_name}",
                allowed=True,
                reason="Allow-list + explicit approval verified",
                metadata_json={"approval_id": approval_id, "operation_hash": expected_hash},
            )
        )
        await db.commit()
        log_event("info", "Executed approved MCP tool call", server_id=server.id, tool=tool_name)
        return result


mcp_client = MCPClientService()
