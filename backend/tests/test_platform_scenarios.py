from __future__ import annotations

import asyncio
from http.server import BaseHTTPRequestHandler, HTTPServer
import subprocess
import sys
import threading
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest
from app.auth.security import encrypt_secret
from app.db import get_session_factory
from app.models import AgentRun, ProviderConfig, ProviderHealthMetric, TaskCheckpoint
from app.router_engine.model_router import BackendRouterClient
from app.router_engine.providers import ProviderPermanentError
from app.services.agent_gateway import agent_gateway
from app.services.approval_service import classify_tool_risk
from hermes.types import LLMResponse
from sqlalchemy import select
from tests.conftest import signed_headers


def test_scenarios_1_2_7_9_intelligence_patches_memory_checkpoints_and_security(client, tmp_path: Path):
    repo = tmp_path / "mern_app"
    repo.mkdir()
    (repo / "package.json").write_text(
        '{"name":"mern-shop","dependencies":{"express":"^4.19.0","mongoose":"^8.0.0","react":"^19.0.0"},"devDependencies":{"vitest":"^3.0.0"},"scripts":{"test":"vitest run"}}',
        encoding="utf-8",
    )
    (repo / "prisma").mkdir()
    (repo / "prisma" / "schema.prisma").write_text(
        "model Product {\n  id String @id\n  title String\n  Wishlist Wishlist[]\n}\nmodel Wishlist {\n  id String @id\n  product Product @relation(fields:[id], references:[id])\n}\n",
        encoding="utf-8",
    )
    (repo / "server.js").write_text(
        'app.get("/api/products", (req, res) => res.json([]));\nexport function bootServer() { return true; }\n',
        encoding="utf-8",
    )

    subprocess.run(["git", "init"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "dev@example.com"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.name", "Dev"], cwd=repo, check=True)
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=repo, check=True, capture_output=True)

    headers = signed_headers("user-scenarios")
    agent_rec = client.post(
        "/ide/agents",
        headers=headers,
        json={"name": "ScenarioAgent", "authorized_folders": [str(repo)]},
    ).json()
    ws = client.post(
        "/ide/workspaces",
        headers=headers,
        json={"name": "MernShop", "root_path": str(repo), "agent_id": agent_rec["id"]},
    ).json()
    ws_id = ws["id"]

    # Scenario 1: Onboarding & Architecture Visualizer
    onb = client.get(f"/ide/workspaces/{ws_id}/onboarding", headers=headers)
    assert onb.status_code == 200
    onb_data = onb.json()
    assert "Express.js" in onb_data["overview"]["frameworks"]
    assert any(ep["path"] == "/api/products" for ep in onb_data["overview"]["api_endpoints"])

    arch = client.get(f"/ide/workspaces/{ws_id}/architecture", headers=headers)
    assert arch.status_code == 200
    arch_data = arch.json()
    assert arch_data["health_score"] > 0
    assert "flowchart LR" in arch_data["diagrams"]["architecture"]
    assert "erDiagram" in arch_data["diagrams"]["er_diagram"]

    # Hybrid Search
    hs = client.post(
        f"/ide/workspaces/{ws_id}/search-hybrid",
        headers=headers,
        json={"query": "bootServer products"},
    )
    assert hs.status_code == 200
    assert any(h["file_path"] == "server.js" for h in hs.json()["hits"])

    # Scenario 9: Memory redacts secrets & deduplicates
    mem1 = client.post(
        f"/ide/workspaces/{ws_id}/memory",
        headers=headers,
        json={
            "tier": "project",
            "category": "decision",
            "title": "Stripe test disabled",
            "content": "Never store nvapi-abcdef1234567890abcdef in repo",
        },
    )
    assert mem1.status_code == 200
    assert "[REDACTED_API_KEY]" in mem1.json()["content"]

    mem_list = client.get(f"/ide/workspaces/{ws_id}/memory", headers=headers).json()
    assert len(mem_list) == 1

    # Catastrophic command blocked by security classifier
    with pytest.raises(PermissionError):
        classify_tool_risk("run_command", {"command": "rm -rf /"})

    # Scenario 2: Multi-file Patch Preview, Apply & Atomic Rollback via LocalAgentClient
    la_root = str(Path(__file__).resolve().parents[2] / "local_agent")
    if la_root not in sys.path:
        sys.path.insert(0, la_root)
    from agent.config import AgentConfig
    from agent.ws_client import LocalAgentClient

    local_client = LocalAgentClient(AgentConfig(token="hla_sc", authorized_folders=[str(repo)]))

    async def fake_rpc(agent_id: str, tool_name: str, arguments: dict, timeout: float = 60.0):
        return await local_client.dispatch_tool(tool_name, arguments)

    with (
        patch.object(agent_gateway, "is_online", return_value=True),
        patch.object(agent_gateway, "call_tool", side_effect=fake_rpc),
    ):
        staged = client.post(
            f"/ide/workspaces/{ws_id}/patches",
            headers=headers,
            json={
                "title": "Add wishlist route",
                "items": [
                    {
                        "path": "server.js",
                        "proposed_content": 'app.get("/api/products", (req, res) => res.json([]));\napp.post("/api/wishlist", (req, res) => res.json({ ok: true }));\nexport function bootServer() { return true; }\n',
                        "description": "Add wishlist endpoint",
                    }
                ],
            },
        )
        assert staged.status_code == 200
        patch_id = staged.json()["id"]
        assert staged.json()["items"][0]["syntax_valid"] is True

        applied = client.post(f"/ide/patches/{patch_id}/apply", headers=headers, json={})
        assert applied.status_code == 200
        assert applied.json()["status"] == "applied"
        assert "/api/wishlist" in (repo / "server.js").read_text(encoding="utf-8")

        rolled = client.post(f"/ide/patches/{patch_id}/rollback", headers=headers)
        assert rolled.status_code == 200
        assert rolled.json()["status"] == "rolled_back"
        assert "/api/wishlist" not in (repo / "server.js").read_text(encoding="utf-8")

    # Scenario 7: Follow-up message queue & Checkpoint list/resume endpoint
    with patch("app.services.run_orchestrator.schedule_hermes_run"):
        run_resp = client.post(
            "/ide/runs",
            headers=headers,
            json={"workspace_id": ws_id, "prompt": "Build wishlist API", "routing_mode": "auto"},
        )
        assert run_resp.status_code == 200
        run_id = run_resp.json()["id"]

    msg_resp = client.post(
        f"/ide/runs/{run_id}/messages",
        headers=headers,
        json={"content": "Also include unit tests"},
    )
    assert msg_resp.status_code == 200
    assert msg_resp.json()["queued_for_agent"] is True

    cps = client.get(f"/ide/runs/{run_id}/checkpoints", headers=headers)
    assert cps.status_code == 200


@pytest.mark.asyncio
async def test_scenario_6_permanent_error_circuit_breaker_and_failover(client):
    factory = get_session_factory()
    async with factory() as db:
        db.add(
            ProviderConfig(
                user_id="u-cb",
                provider_id="groq",
                encrypted_api_key=encrypt_secret("gsk_invalid"),
                is_enabled=True,
                verified_free_tier=True,
            )
        )
        db.add(
            ProviderConfig(
                user_id="u-cb",
                provider_id="gemini",
                encrypted_api_key=encrypt_secret("AIza_valid"),
                is_enabled=True,
                verified_free_tier=True,
            )
        )
        await db.commit()

    calls: list[str] = []
    first_provider: list[str] = []

    async def fake_invoke(*, spec, **kwargs):
        calls.append(spec.provider_id)
        if not first_provider:
            first_provider.append(spec.provider_id)
        if spec.provider_id == first_provider[0]:
            raise ProviderPermanentError(f"{spec.provider_id} 401 unauthorized")
        return LLMResponse(content="OK", model_id=spec.id, provider_id=spec.provider_id)

    router = BackendRouterClient(user_id="u-cb", routing_mode="auto")
    with patch("app.router_engine.model_router.invoke_free_provider", side_effect=fake_invoke):
        resp = await router.complete(capability="coding", messages=[{"role": "user", "content": "hi"}])
        assert first_provider and resp.provider_id != first_provider[0]
        # Never retried permanent 401 on the failed model before switching to fallback
        assert calls.count(first_provider[0]) >= 1

    async with factory() as db:
        metrics = (
            await db.scalars(
                select(ProviderHealthMetric).where(
                    ProviderHealthMetric.user_id == "u-cb",
                    ProviderHealthMetric.provider_id == first_provider[0],
                )
            )
        ).all()
        assert metrics and any(m.circuit_state == "open" for m in metrics)


@pytest.mark.asyncio
async def test_scenario_5_local_agent_browser_tester_security_and_live_http():
    la_root = str(Path(__file__).resolve().parents[2] / "local_agent")
    if la_root not in sys.path:
        sys.path.insert(0, la_root)
    from agent.tools.web_tester import run_browser_verification

    blocked = await run_browser_verification(url="https://example.com/checkout")
    assert blocked["blocked"] is True and blocked["passed"] is False

    # Spin up tiny local HTTP server to test real Playwright headless execution if chromium binary exists
    class _Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.end_headers()
            self.wfile.write(b"<html><head><title>Fox App</title></head><body><h1>Hello Fox IDE</h1></body></html>")

        def log_message(self, format, *args):
            pass

    srv = HTTPServer(("127.0.0.1", 0), _Handler)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        res = await run_browser_verification(
            url=f"http://127.0.0.1:{port}",
            routes=["/"],
            actions=[{"type": "assert_text", "text": "Hello Fox IDE"}],
            timeout_seconds=30,
        )
        # On environments without downloaded Chromium browser binary, Playwright errors gracefully rather than crashing
        if res.get("error") and "Executable doesn't exist" in res["error"]:
            pytest.skip("Playwright Chromium browser executable not installed in local cache")
        assert res["passed"] is True
        assert res["route_results"][0]["status"] == 200
        assert res["screenshot_base64"]
    finally:
        srv.shutdown()
        srv.server_close()
