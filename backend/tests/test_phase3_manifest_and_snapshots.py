from __future__ import annotations

import hashlib
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest

from agent.config import AgentConfig
from agent.security import PathSandbox
from agent.tools.files import (
    AgentSnapshotStore,
    apply_patch,
    delete_file,
    read_file,
    rollback_snapshot,
    scan_manifest,
    write_file,
)
from agent.ws_client import LocalAgentClient
from app.services.agent_gateway import ConnectedAgent, agent_gateway
from app.services.indexing_service import sync_workspace_intelligence
from hermes.agent import HermesOrchestrator
from hermes.types import LLMResponse
from tests.conftest import signed_headers


@pytest.mark.asyncio
async def test_phase3_agent_manifest_incremental_upload_and_no_sensitive_files(
    client, tmp_path: Path, monkeypatch
):
    repo = tmp_path / "remote_repo"
    repo.mkdir()
    (repo / "app.py").write_text("def run():\n    return 1\n", encoding="utf-8")
    (repo / "util.py").write_text("def helper():\n    return 2\n", encoding="utf-8")
    (repo / ".env").write_text("API_KEY=gsk_supersecret\n", encoding="utf-8")
    (repo / "cert.pem").write_text("PRIVATE KEY\n", encoding="utf-8")

    # Local scan_manifest computes {path, sha256} excluding sensitive files
    sb = PathSandbox([str(repo)])
    scan = scan_manifest(sb, str(repo))
    paths = {item["path"] for item in scan["manifest"]}
    assert paths == {"app.py", "util.py"}
    assert all(len(item["sha256"]) == 64 for item in scan["manifest"])

    headers = signed_headers("u-p3-sync")
    ag = client.post(
        "/ide/agents",
        headers=headers,
        json={"name": "P3Agent", "authorized_folders": [str(repo)]},
    ).json()
    agent_id = ag["id"]

    ws_res = client.post(
        "/ide/workspaces",
        headers=headers,
        json={
            "name": "P3WS",
            "root_path": str(repo),
            "agent_id": agent_id,
        },
    )
    assert ws_res.status_code == 200
    ws_id = ws_res.json()["id"]

    local_client = LocalAgentClient(
        AgentConfig(token="hla_p3", authorized_folders=[str(repo)]),
        config_path=tmp_path / "agent_cfg.json",
    )
    uploaded_batches: list[list[str]] = []

    async def tracked_call_tool(aid: str, tool_name: str, arguments: dict, timeout: float = 60.0):
        if tool_name == "read_files_batch":
            uploaded_batches.append(list(arguments.get("paths") or []))
        return await local_client.dispatch_tool(tool_name, arguments)

    mock_ws = MagicMock()
    mock_ws.send_text = AsyncMock()
    agent_gateway.register(
        ConnectedAgent(
            agent_id=agent_id,
            user_id="u-p3-sync",
            websocket=mock_ws,
            authorized_folders=[str(repo)],
        )
    )
    monkeypatch.setattr(agent_gateway, "call_tool", tracked_call_tool)

    try:
        # 1. Initial sync uploads both non-sensitive files
        res1 = await sync_workspace_intelligence(
            workspace_id=ws_id,
            user_id="u-p3-sync",
            root_path=str(repo),
            agent_id=agent_id,
            embedding_model="lexical-hash-128d",
        )
        assert res1["files_total"] == 2
        assert len(uploaded_batches) == 1
        assert set(uploaded_batches[0]) == {"app.py", "util.py"}
        assert ".env" not in uploaded_batches[0]
        assert "cert.pem" not in uploaded_batches[0]

        # 2. Second sync with NO changes uploads ZERO files
        res2 = await sync_workspace_intelligence(
            workspace_id=ws_id,
            user_id="u-p3-sync",
            root_path=str(repo),
            agent_id=agent_id,
            embedding_model="lexical-hash-128d",
        )
        assert res2["files_total"] == 2
        assert len(uploaded_batches) == 1  # no read_files_batch call!

        # 3. Modify ONLY util.py -> uploads ONLY util.py
        (repo / "util.py").write_text("def helper():\n    return 42\n", encoding="utf-8")
        res3 = await sync_workspace_intelligence(
            workspace_id=ws_id,
            user_id="u-p3-sync",
            root_path=str(repo),
            agent_id=agent_id,
            embedding_model="lexical-hash-128d",
        )
        assert res3["files_total"] == 2
        assert len(uploaded_batches) == 2
        assert uploaded_batches[1] == ["util.py"]
    finally:
        agent_gateway.unregister(agent_id)


@pytest.mark.asyncio
async def test_phase3_hermes_agent_removes_dot_fallback_and_fails_clearly(tmp_path: Path):
    missing_root = tmp_path / "does_not_exist_repo"
    assert not missing_root.exists()

    class DummyLLM:
        async def generate(self, **kwargs):
            return LLMResponse(content="{}", model_id="m", provider_id="p")

    async def empty_tool(name: str, args: dict, step_id: str | None) -> dict:
        if name == "scan_manifest":
            return {"error": "Workspace directory does not exist"}
        if name == "list_files":
            return {"error": "Workspace directory does not exist"}
        return {}

    orch = HermesOrchestrator(
        llm_client=DummyLLM(),
        tool_executor=empty_tool,
        workspace_id="ws-missing",
    )
    with pytest.raises(FileNotFoundError, match="does not exist locally"):
        await orch._inspect_workspace(str(missing_root))


def test_phase3_exact_byte_snapshots_and_strict_expected_sha256(tmp_path: Path):
    repo = tmp_path / "snap_repo"
    repo.mkdir()
    target = repo / "crlf_sample.py"
    exact_original = b"def keep_crlf():\r\n    return 'v1'\r\n"
    target.write_bytes(exact_original)
    orig_sha = hashlib.sha256(exact_original).hexdigest()

    sb = PathSandbox([str(repo)])
    store = AgentSnapshotStore(store_path=tmp_path / "snaps.json")

    # 1. Overwriting existing file WITHOUT expected_sha256 must fail
    with pytest.raises(ValueError, match="expected_sha256 is required"):
        write_file(sb, str(repo), "crlf_sample.py", "def keep_crlf():\n    return 'v2'\n", snapshot_store=store)

    # 2. Overwriting with wrong expected_sha256 must fail
    with pytest.raises(RuntimeError, match="Concurrent modification conflict"):
        write_file(
            sb,
            str(repo),
            "crlf_sample.py",
            "v2\n",
            expected_sha256="0" * 64,
            snapshot_store=store,
        )
    assert target.read_bytes() == exact_original

    # 3. Overwriting WITH exact expected_sha256 succeeds and captures exact-byte snapshot
    wr = write_file(
        sb,
        str(repo),
        "crlf_sample.py",
        "def keep_crlf():\n    return 'v2'\n",
        expected_sha256=orig_sha,
        snapshot_store=store,
    )
    assert wr["previous_sha256"] == orig_sha
    assert wr["snapshot_id"]

    # 4. Patching WITHOUT expected_sha256 fails; WITH correct sha256 succeeds
    with pytest.raises(ValueError, match="expected_sha256 is required"):
        apply_patch(
            sb,
            str(repo),
            "crlf_sample.py",
            target_text="return 'v2'",
            replacement_text="return 'v3'",
            snapshot_store=store,
        )

    pr = apply_patch(
        sb,
        str(repo),
        "crlf_sample.py",
        target_text="return 'v2'",
        replacement_text="return 'v3'",
        expected_sha256=wr["sha256"],
        snapshot_store=store,
    )
    assert "v3" in target.read_text(encoding="utf-8")

    # 5. Rollback to patch snapshot restores v2, rollback to write snapshot restores EXACT CRLF bytes!
    rb1 = rollback_snapshot(sb, str(repo), snapshot_id=pr["snapshot_id"], snapshot_store=store)
    assert rb1["rolled_back"] is True
    assert rb1["restored_sha256"] == wr["sha256"]

    rb2 = rollback_snapshot(sb, str(repo), snapshot_id=wr["snapshot_id"], snapshot_store=store)
    assert rb2["rolled_back"] is True
    assert target.read_bytes() == exact_original
    assert hashlib.sha256(target.read_bytes()).hexdigest() == orig_sha

    # 6. Delete + rollback restores exact bytes as well
    dr = delete_file(sb, str(repo), "crlf_sample.py", snapshot_store=store)
    assert not target.exists()
    rollback_snapshot(sb, str(repo), snapshot_id=dr["snapshot_id"], snapshot_store=store)
    assert target.read_bytes() == exact_original
    assert read_file(sb, str(repo), "crlf_sample.py")["sha256"] == orig_sha
