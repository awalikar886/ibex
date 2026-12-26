from __future__ import annotations

import asyncio
import json
import subprocess
from pathlib import Path
from unittest.mock import patch

import pytest
from app.models import ApprovalRequest
from app.services.agent_gateway import agent_gateway
from app.services.approval_service import approval_coordinator
from hermes.types import LLMResponse, ToolCallRequest
from tests.conftest import signed_headers


@pytest.mark.asyncio
async def test_autonomous_workflow_with_approval_and_git_rollback(client, tmp_path: Path):
    repo = tmp_path / "app"
    repo.mkdir()
    (repo / "hello.py").write_text("def greet():\n    return 'hi'\n", encoding="utf-8")
    subprocess.run(["git", "init"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "dev@example.com"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.name", "Dev"], cwd=repo, check=True)
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=repo, check=True, capture_output=True)

    headers = signed_headers("user-e2e")
    ws_resp = client.post(
        "/ide/workspaces",
        headers=headers,
        json={"name": "SampleRepo", "root_path": str(repo)},
    )
    assert ws_resp.status_code == 200
    ws_id = ws_resp.json()["id"]

    # Rollback test: modify hello.py and verify git/rollback restores it via local agent RPC
    import sys
    la_root = str(Path(__file__).resolve().parents[2] / "local_agent")
    if la_root not in sys.path:
        sys.path.insert(0, la_root)
    from agent.config import AgentConfig
    from agent.ws_client import LocalAgentClient

    local_client = LocalAgentClient(
        AgentConfig(token="hla_e2e", authorized_folders=[str(repo)])
    )

    async def fake_call_tool(agent_id: str, tool_name: str, arguments: dict, timeout: float = 60.0):
        return await local_client.dispatch_tool(tool_name, arguments)

    with (
        patch.object(agent_gateway, "is_online", return_value=True),
        patch.object(agent_gateway, "call_tool", side_effect=fake_call_tool),
    ):
        # Assign fake online agent id on workspace
        agent_resp = client.post(
            "/ide/agents",
            headers=headers,
            json={"name": "LocalBox", "authorized_folders": [str(repo)]},
        )
        agent_id = agent_resp.json()["id"]
        ws2 = client.post(
            "/ide/workspaces",
            headers=headers,
            json={"name": "SampleRepo2", "root_path": str(repo), "agent_id": agent_id},
        ).json()

        # Read file sha256 then write a change through workspace endpoint, verify git_diff, then rollback
        r_res = client.get(
            f"/ide/workspaces/{ws2['id']}/file",
            headers=headers,
            params={"path": "hello.py"},
        )
        assert r_res.status_code == 200
        w_res = client.put(
            f"/ide/workspaces/{ws2['id']}/file",
            headers=headers,
            json={
                "path": "hello.py",
                "content": "def greet():\n    return 'broken'\n",
                "expected_sha256": r_res.json()["sha256"],
            },
        )
        assert w_res.status_code == 200

        diff_res = client.get(f"/ide/workspaces/{ws2['id']}/git/diff", headers=headers)
        assert diff_res.status_code == 200
        assert "+    return 'broken'" in diff_res.json()["diff"]

        rb_parked = client.post(
            f"/ide/workspaces/{ws2['id']}/git/rollback",
            headers=headers,
            json={"paths": ["hello.py"]},
        )
        assert rb_parked.status_code == 200
        nonce = rb_parked.json()["nonce"]
        local_client.policy_gate.confirm_local(nonce)

        rb_res = client.post(
            f"/ide/workspaces/{ws2['id']}/git/rollback",
            headers=headers,
            json={"paths": ["hello.py"], "confirmation_nonce": nonce},
        )
        assert rb_res.status_code == 200
        assert rb_res.json().get("rolled_back") is True
        assert (repo / "hello.py").read_text(encoding="utf-8").strip().endswith("'hi'")
