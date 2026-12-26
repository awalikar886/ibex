from __future__ import annotations

import asyncio
from pathlib import Path
from unittest.mock import AsyncMock, patch
import pytest

from tests.conftest import signed_headers
from app.services.agent_gateway import AgentGateway, ConnectedAgent
from app.services.approval_service import classify_tool_risk


def test_bug01_git_rollback_blocks_injection_and_uses_safe_exec(client, tmp_path: Path):
    import sys
    la_root = str(Path(__file__).resolve().parents[2] / "local_agent")
    if la_root not in sys.path:
        sys.path.insert(0, la_root)
    from agent.security import PathSandbox
    from agent.tools.git_tools import git_rollback

    headers = signed_headers("u-sec1")
    ag = client.post("/ide/agents", headers=headers, json={"name": "SecAgent", "authorized_folders": [str(tmp_path)]}).json()
    ws = client.post("/ide/workspaces", headers=headers, json={"name": "SecWS", "root_path": str(tmp_path), "agent_id": ag["id"]}).json()

    called: list[tuple[str, dict]] = []

    async def fake_call_tool(agent_id, tool_name, arguments, timeout=60.0):
        called.append((tool_name, arguments))
        return {"rolled_back": True, "target_ref": arguments.get("target_ref", "HEAD"), "paths": ["."]}

    with (
        patch("app.routers.workspaces.agent_gateway.is_online", return_value=True),
        patch("app.routers.workspaces.agent_gateway.find_user_agent", return_value=type("A", (), {"agent_id": ag["id"], "user_id": "u-sec1"})()),
        patch("app.routers.workspaces.agent_gateway.call_tool", side_effect=fake_call_tool),
    ):
        resp = client.post(
            f"/ide/workspaces/{ws['id']}/git/rollback",
            headers=headers,
            json={"target_ref": "HEAD", "paths": ["src/app.ts"]},
        )
        assert resp.status_code == 200
        assert called[0][0] == "git_rollback"
        assert called[0][1]["paths"] == ["src/app.ts"]

    # Local agent git_rollback directly rejects unsafe refs / command injection / traversal / missing paths
    sb = PathSandbox([str(tmp_path)])
    with pytest.raises(ValueError, match="Unsafe"):
        asyncio.run(git_rollback(sb, str(tmp_path), paths=["app.py"], target_ref="HEAD; calc.exe"))
    with pytest.raises(ValueError, match="Unsafe"):
        asyncio.run(git_rollback(sb, str(tmp_path), paths=["app.py"], target_ref="--orphan"))
    with pytest.raises(ValueError, match="Explicit paths"):
        asyncio.run(git_rollback(sb, str(tmp_path), paths=None))
    with pytest.raises(ValueError, match="disallowed"):
        asyncio.run(git_rollback(sb, str(tmp_path), paths=["."]))
    with pytest.raises(PermissionError):
        asyncio.run(git_rollback(sb, str(tmp_path), paths=["../outside.txt"]))


def test_bug02_local_agent_blocks_sensitive_files_and_supports_delete_on_rollback(client, tmp_path: Path):
    import sys
    la_root = str(Path(__file__).resolve().parents[2] / "local_agent")
    if la_root not in sys.path:
        sys.path.insert(0, la_root)
    from agent.security import PathSandbox, SandboxViolationError
    from agent.tools.files import delete_file, list_files, write_file
    from agent.tools.search import search_code

    (tmp_path / ".env").write_text("SECRET_TOKEN=gsk_supersecret123456", encoding="utf-8")
    (tmp_path / ".env.example").write_text("SECRET_TOKEN=your_key_here", encoding="utf-8")
    (tmp_path / "cert.pem").write_text("PRIVATE KEY", encoding="utf-8")
    (tmp_path / "app.py").write_text("print('hello fox')\n", encoding="utf-8")

    sb = PathSandbox([str(tmp_path)])
    with pytest.raises(SandboxViolationError):
        sb.resolve_in_workspace(str(tmp_path), ".env")
    with pytest.raises(SandboxViolationError):
        sb.resolve_in_workspace(str(tmp_path), "cert.pem")
    assert sb.resolve_in_workspace(str(tmp_path), ".env.example").name == ".env.example"

    listing = list_files(sb, str(tmp_path))
    listed_paths = {e["path"] for e in listing["entries"]}
    assert ".env" not in listed_paths
    assert "cert.pem" not in listed_paths
    assert ".env.example" in listed_paths
    assert "app.py" in listed_paths

    hits = search_code(sb, str(tmp_path), "gsk_supersecret")
    assert hits["matches"] == []

    # Create file and test staged patch rollback deletes newly-created files
    headers = signed_headers("u-patch-del")
    ag = client.post("/ide/agents", headers=headers, json={"name": "PatchAgent", "authorized_folders": [str(tmp_path)]}).json()
    ws = client.post("/ide/workspaces", headers=headers, json={"name": "PatchWS", "root_path": str(tmp_path), "agent_id": ag["id"]}).json()

    async def local_dispatch(agent_id, tool_name, arguments, timeout=60.0):
        if tool_name == "read_file":
            from fastapi import HTTPException
            target = sb.resolve_in_workspace(str(tmp_path), arguments["path"])
            if not target.exists():
                raise HTTPException(status_code=400, detail="File not found")
            return {"content": target.read_text(encoding="utf-8")}
        if tool_name == "write_file":
            return write_file(sb, str(tmp_path), arguments["path"], arguments["content"])
        if tool_name == "delete_file":
            return delete_file(sb, str(tmp_path), arguments["path"])
        return {}

    with (
        patch("app.routers.workspaces.agent_gateway.is_online", return_value=True),
        patch("app.routers.workspaces.agent_gateway.find_user_agent", return_value=type("A", (), {"agent_id": ag["id"], "user_id": "u-patch-del"})()),
        patch("app.routers.patches.agent_gateway.call_tool", side_effect=local_dispatch),
    ):
        staged = client.post(
            f"/ide/workspaces/{ws['id']}/patches",
            headers=headers,
            json={"title": "Add helper", "items": [{"path": "new_helper.py", "proposed_content": "x = 42\n"}]},
        )
        assert staged.status_code == 200
        pid = staged.json()["id"]

        client.post(f"/ide/patches/{pid}/apply", headers=headers, json={})
        assert (tmp_path / "new_helper.py").exists()

        rolled = client.post(f"/ide/patches/{pid}/rollback", headers=headers)
        assert rolled.status_code == 200
        assert not (tmp_path / "new_helper.py").exists()


def test_bug04_and_bug10_shell_bypass_catastrophic_block_and_confirm_all(client, tmp_path: Path):
    # Metacharacters & prefix boundary must require approval
    req, risk, _ = classify_tool_risk("run_command", {"command": "pytest $(whoami)"})
    assert req is True and risk == "high"
    req_evil, _, _ = classify_tool_risk("run_command", {"command": "pytest_evil"})
    assert req_evil is True
    req_git, _, _ = classify_tool_risk("run_command", {"command": "git log --exec=calc"})
    assert req_git is True
    req_ok, risk_ok, _ = classify_tool_risk("run_command", {"command": "pytest -q"})
    assert req_ok is False and risk_ok == "low"

    # confirm_all policy forces approval even on ordinary writes
    req_confirm, risk_confirm, _ = classify_tool_risk("write_file", {"path": "src/main.ts"}, confirm_all=True)
    assert req_confirm is True

    # Terminal endpoint must block catastrophic commands (BUG-10)
    headers = signed_headers("u-term-sec")
    ws = client.post("/ide/workspaces", headers=headers, json={"name": "TermWS", "root_path": str(tmp_path)}).json()
    res = client.post(
        f"/ide/workspaces/{ws['id']}/terminal/exec",
        headers=headers,
        json={"command": "rm -rf /"},
    )
    assert res.status_code == 403

    # Run creation persists approval_policy="confirm_all"
    with patch("app.services.run_orchestrator.schedule_hermes_run"):
        run = client.post(
            "/ide/runs",
            headers=headers,
            json={"workspace_id": ws["id"], "prompt": "Add feature", "approval_policy": "confirm_all"},
        )
        assert run.status_code == 200
        assert run.json()["approval_policy"] == "confirm_all"


@pytest.mark.asyncio
async def test_bug07_gateway_unregister_isolated_to_owning_agent():
    gw = AgentGateway()
    ws_a = AsyncMock()
    ws_b = AsyncMock()
    gw.register(ConnectedAgent(agent_id="ag-a", user_id="u1", websocket=ws_a))
    gw.register(ConnectedAgent(agent_id="ag-b", user_id="u2", websocket=ws_b))

    loop = asyncio.get_running_loop()
    fut_a = loop.create_future()
    fut_b = loop.create_future()
    gw._pending["req-a"] = ("ag-a", fut_a)
    gw._pending["req-b"] = ("ag-b", fut_b)

    gw.unregister("ag-a")
    assert fut_a.done()
    assert not fut_b.done()
    await gw.handle_agent_message("ag-b", '{"type":"rpc_response","request_id":"req-b","ok":true,"result":{"ok":1}}')
    assert fut_b.result()["ok"] is True
