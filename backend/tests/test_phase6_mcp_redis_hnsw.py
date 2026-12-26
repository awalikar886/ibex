from __future__ import annotations

import asyncio
from datetime import datetime, timezone
import json
from pathlib import Path
from unittest.mock import MagicMock

from alembic import command
from alembic.config import Config
import fakeredis.aioredis
from fastapi import HTTPException
import pytest
from sqlalchemy import create_engine, inspect

from app.db import get_session_factory
from app.main import create_app
from app.models import ApprovalRequest, IdeWorkspace, LocalAgentDevice, MCPServerRecord
from app.services import agent_gateway as gw_mod
from app.services import event_bus as eb_mod
from app.services import mcp_client as mcp_mod
from app.services import run_orchestrator as ro_mod
from tests.conftest import signed_headers


def _headers(user_id: str, extra: dict[str, str] | None = None) -> dict[str, str]:
    h = dict(signed_headers(user_id))
    if extra:
        h.update(extra)
    return h


def test_phase6_mcp_allowlist_and_single_use_per_call_approval(
    client,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    user_id = "user-mcp-1"
    ws_res = client.post(
        "/ide/workspaces",
        headers=_headers(user_id),
        json={"name": "mcp-ws", "root_path": str(tmp_path)},
    )
    assert ws_res.status_code in (200, 201), ws_res.text
    ws_id = ws_res.json()["id"]

    seen_calls: list[tuple[str, dict]] = []

    async def fake_send_rpc(self, server: MCPServerRecord, method: str, params: dict):
        seen_calls.append((method, params))
        if method == "tools/list":
            return {"tools": [{"name": "search_docs"}, {"name": "delete_prod_db"}]}
        return {"content": [{"type": "text", "text": f"ok:{params.get('name')}"}]}

    monkeypatch.setattr(mcp_mod.MCPClientService, "_send_rpc", fake_send_rpc)

    # Reject wildcard '*' in allow-list
    bad_reg = client.post(
        "/ide/mcp/servers",
        headers=_headers(user_id),
        json={
            "workspace_id": ws_id,
            "name": "docs-mcp",
            "transport": "http",
            "endpoint_or_command": "https://mcp.example.com/rpc",
            "allowed_tools": ["*"],
        },
    )
    assert bad_reg.status_code == 400

    # Valid registration with explicit allow-list
    reg = client.post(
        "/ide/mcp/servers",
        headers=_headers(user_id),
        json={
            "workspace_id": ws_id,
            "name": "docs-mcp",
            "transport": "http",
            "endpoint_or_command": "https://mcp.example.com/rpc",
            "allowed_tools": ["search_docs"],
        },
    )
    assert reg.status_code == 200
    server_id = reg.json()["id"]

    # Listing tools filters strictly by server allow-list
    tools_res = client.get(f"/ide/mcp/servers/{server_id}/tools", headers=_headers(user_id))
    assert tools_res.status_code == 200
    assert [t["name"] for t in tools_res.json()["tools"]] == ["search_docs"]

    # Reject calling unlisted tool even on approval request
    blocked_req = client.post(
        f"/ide/mcp/servers/{server_id}/request-approval",
        headers=_headers(user_id),
        json={"tool_name": "delete_prod_db", "arguments": {}},
    )
    assert blocked_req.status_code == 403

    # Reject calling allowed tool WITHOUT an approval
    no_app = client.post(
        f"/ide/mcp/servers/{server_id}/call",
        headers=_headers(user_id),
        json={"tool_name": "search_docs", "arguments": {"q": "hnsw"}},
    )
    assert no_app.status_code == 403
    assert seen_calls == [("tools/list", {})]

    # Request approval, approve it, execute once -> succeeds; tampered args -> 403; replay -> 403
    app_req = client.post(
        f"/ide/mcp/servers/{server_id}/request-approval",
        headers=_headers(user_id),
        json={"tool_name": "search_docs", "arguments": {"q": "hnsw"}},
    )
    assert app_req.status_code == 200
    approval_id = app_req.json()["approval_id"]

    decide = client.post(
        f"/ide/approvals/{approval_id}/decision",
        headers=_headers(user_id),
        json={"decision": "approved", "note": "Verified safe docs search"},
    )
    assert decide.status_code == 200

    # Argument tampering must fail BEFORE consuming/executing
    tampered = client.post(
        f"/ide/mcp/servers/{server_id}/call",
        headers=_headers(user_id),
        json={"tool_name": "search_docs", "arguments": {"q": "secrets"}, "approval_id": approval_id},
    )
    assert tampered.status_code == 403

    # Exact approved call executes once
    ok_call = client.post(
        f"/ide/mcp/servers/{server_id}/call",
        headers=_headers(user_id),
        json={"tool_name": "search_docs", "arguments": {"q": "hnsw"}, "approval_id": approval_id},
    )
    assert ok_call.status_code == 200
    assert ok_call.json()["result"]["content"][0]["text"] == "ok:search_docs"

    # Replaying the same approval_id for a second call MUST fail (approval on every call!)
    replay = client.post(
        f"/ide/mcp/servers/{server_id}/call",
        headers=_headers(user_id),
        json={"tool_name": "search_docs", "arguments": {"q": "hnsw"}, "approval_id": approval_id},
    )
    assert replay.status_code == 403


@pytest.mark.asyncio
async def test_phase6_redis_event_bus_subscription_and_bounded_queues(monkeypatch: pytest.MonkeyPatch) -> None:
    fake_r = fakeredis.aioredis.FakeRedis(decode_responses=True)
    monkeypatch.setattr(eb_mod, "get_redis", lambda: fake_r)

    bus = eb_mod.EventBus(max_queue_size=3)
    bus._worker_id = "worker-A"
    q = bus.subscribe_local("ide:run:r-1")

    # Bounded queue evicts oldest when >3 items pushed without blocking
    for i in range(5):
        await bus.publish("ide:run:r-1", {"type": "token_delta", "seq": i})
    drained = [q.get_nowait()["seq"] for _ in range(q.qsize())]
    assert drained == [2, 3, 4]

    # Cross-worker Redis Pub/Sub event is fanned out locally, same-worker echo is skipped
    await bus.handle_redis_pubsub_message(
        "ide:run:r-1",
        json.dumps({"_origin_worker": "worker-A", "channel": "ide:run:r-1", "event": {"type": "dup"}}),
    )
    assert q.empty()

    await bus.handle_redis_pubsub_message(
        "ide:run:r-1",
        json.dumps({"_origin_worker": "worker-B", "channel": "ide:run:r-1", "event": {"type": "remote_ok"}}),
    )
    assert q.get_nowait()["type"] == "remote_ok"

    # Real background subscriber task receives published messages from another worker
    await bus.start_redis_subscriber()
    await fake_r.publish(
        "ide:run:r-1",
        json.dumps({"_origin_worker": "worker-C", "channel": "ide:run:r-1", "event": {"type": "pubsub_live"}}),
    )
    received = await asyncio.wait_for(q.get(), timeout=3.0)
    assert received["type"] == "pubsub_live"
    await bus.stop_redis_subscriber()
    await fake_r.aclose()


@pytest.mark.asyncio
async def test_phase6_redis_agent_registry_and_bounded_queues(monkeypatch: pytest.MonkeyPatch) -> None:
    fake_r = fakeredis.aioredis.FakeRedis(decode_responses=True)
    monkeypatch.setattr(gw_mod, "get_redis", lambda: fake_r)
    monkeypatch.setattr(ro_mod, "get_redis", lambda: fake_r)

    gateway = gw_mod.AgentGateway(max_pending=2)
    ws = MagicMock()
    conn = gw_mod.ConnectedAgent(
        agent_id="agent-r1",
        user_id="user-r1",
        websocket=ws,
        authorized_folders=["E:\\repo"],
        hostname="win-dev",
        os_info="Windows-11",
    )
    await gateway.register_redis(conn)
    assert await gateway.is_online_anywhere("agent-r1") is True

    # Simulate another worker without local WebSocket handle looking up agent in Redis
    other_worker_gw = gw_mod.AgentGateway()
    assert other_worker_gw.is_online("agent-r1") is False
    assert await other_worker_gw.is_online_anywhere("agent-r1") is True
    remote_info = await other_worker_gw.get_redis_agent("agent-r1")
    assert remote_info is not None and remote_info["hostname"] == "win-dev"
    user_agents = await other_worker_gw.list_online_for_user("user-r1")
    assert len(user_agents) == 1 and user_agents[0]["agent_id"] == "agent-r1"

    # Unregister removes from Redis too
    await gateway.unregister_redis("agent-r1", "user-r1")
    assert await other_worker_gw.is_online_anywhere("agent-r1") is False

    # Bounded follow-up queue trims to MAX_FOLLOWUP_QUEUE_SIZE
    for i in range(ro_mod.MAX_FOLLOWUP_QUEUE_SIZE + 15):
        await ro_mod.enqueue_followup_message("run-bound", f"msg-{i}")
    popped = await ro_mod._pop_followups("run-bound")
    assert len(popped) == ro_mod.MAX_FOLLOWUP_QUEUE_SIZE
    assert popped[0] == "msg-15"
    assert popped[-1] == f"msg-{ro_mod.MAX_FOLLOWUP_QUEUE_SIZE + 14}"

    # Bounded RPC pending queue rejects when capacity reached
    loop = asyncio.get_running_loop()
    gateway.register(conn)
    gateway._pending["req-1"] = ("agent-r1", loop.create_future())
    gateway._pending["req-2"] = ("agent-r1", loop.create_future())
    with pytest.raises(HTTPException) as exc_info:
        await gateway.call_tool("agent-r1", "list_files", {})
    assert exc_info.value.status_code == 429
    await fake_r.aclose()


def test_phase6_alembic_0011_and_hnsw_benchmark(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    db_path = tmp_path / "alembic_phase6.db"
    backend_dir = Path(__file__).resolve().parents[1]
    monkeypatch.setenv("ALLOW_INSECURE_DEV_SECRETS", "true")
    monkeypatch.setenv("DATABASE_URL", f"sqlite+aiosqlite:///{db_path.as_posix()}")

    from app.config import get_settings

    get_settings.cache_clear()
    cfg = Config(str(backend_dir / "alembic.ini"))
    cfg.set_main_option("script_location", str(backend_dir / "alembic"))
    command.upgrade(cfg, "head")

    sync_engine = create_engine(f"sqlite:///{db_path.as_posix()}")
    insp = inspect(sync_engine)
    assert insp.has_table("ide_mcp_servers")
    cols = {c["name"] for c in insp.get_columns("ide_mcp_servers")}
    assert {"id", "workspace_id", "owner_user_id", "name", "transport", "allowed_tools_json"}.issubset(cols)
    sync_engine.dispose()

    bench_dir = backend_dir / "benchmarks"
    import sys

    if str(bench_dir) not in sys.path:
        sys.path.insert(0, str(bench_dir))
    from benchmark_phase6_hnsw import measure_vector_latency

    out = tmp_path / "hnsw_measure.json"
    metrics_out = asyncio.run(measure_vector_latency(num_chunks=500, dim=128, queries=10, output_path=out))
    assert out.exists()
    assert metrics_out["hnsw_query_avg_ms"] >= 0.0
    assert 128 in metrics_out["recommended_pgvector_dims"]
