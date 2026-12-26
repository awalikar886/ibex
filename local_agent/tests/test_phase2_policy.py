from __future__ import annotations

import inspect
from pathlib import Path
import subprocess
import sys
import time

import pytest

from agent.config import AgentConfig
from agent.main import cli
from agent.policy import CONFIRMATION_TTL_SECONDS, LocalPolicyGate
from agent.security import PathSandbox
from agent.tools.git_tools import git_rollback
from agent.tools.shell import run_command, run_tests
from agent.ws_client import LocalAgentClient


def test_phase2_allow_high_risk_defaults_to_false():
    sig_cmd = inspect.signature(run_command)
    sig_tests = inspect.signature(run_tests)
    assert sig_cmd.parameters["allow_high_risk"].default is False
    assert sig_tests.parameters["allow_high_risk"].default is False


@pytest.mark.asyncio
async def test_phase2_git_rollback_requires_explicit_paths(tmp_path: Path):
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "t@example.com"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.name", "Tester"], cwd=repo, check=True)
    (repo / "a.txt").write_text("v1\n", encoding="utf-8")
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=repo, check=True, capture_output=True)
    (repo / "a.txt").write_text("v2\n", encoding="utf-8")

    sb = PathSandbox([str(repo)])
    with pytest.raises(ValueError, match="Explicit paths"):
        await git_rollback(sb, str(repo), paths=None)
    with pytest.raises(ValueError, match="Explicit paths"):
        await git_rollback(sb, str(repo), paths=[])
    with pytest.raises(ValueError, match="disallowed"):
        await git_rollback(sb, str(repo), paths=["."])

    client = LocalAgentClient(AgentConfig(token="hla_rb", authorized_folders=[str(repo)]))
    with pytest.raises(ValueError, match="Explicit paths"):
        await client.dispatch_tool("git_rollback", {"root_path": str(repo)})

    parked = await client.dispatch_tool(
        "git_rollback", {"root_path": str(repo), "paths": ["a.txt"]}
    )
    assert parked["confirmation_required"] is True
    assert (repo / "a.txt").read_text(encoding="utf-8") == "v2\n"


@pytest.mark.asyncio
async def test_phase2_park_confirm_replay_tampering_expiry_and_disconnect(
    tmp_path: Path, monkeypatch
):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "target.txt").write_text("keep\n", encoding="utf-8")
    cfg_path = tmp_path / "agent_config.json"

    fake_now = [time.time()]
    monkeypatch.setattr(time, "time", lambda: fake_now[0])
    client = LocalAgentClient(
        AgentConfig(token="hla_pol", authorized_folders=[str(repo)]),
        config_path=cfg_path,
    )
    client.policy_gate = LocalPolicyGate(
        store_path=cfg_path.with_name("pending_confirmations.json"),
        ttl_seconds=CONFIRMATION_TTL_SECONDS,
        time_fn=lambda: fake_now[0],
    )
    assert CONFIRMATION_TTL_SECONDS == 600

    # 1. Safe read_only shell command executes directly without confirmation
    safe_res = await client.dispatch_tool(
        "run_command", {"root_path": str(repo), "command": "echo safe_ok"}
    )
    assert safe_res["exit_code"] == 0
    assert "safe_ok" in safe_res["stdout"]

    # 2. Risky command parks with nonce & call_hash and does NOT execute
    marker = repo / "should_not_exist.txt"
    risky_args = {
        "root_path": str(repo),
        "command": f'"{sys.executable}" -c "open(\'should_not_exist.txt\', \'w\').write(\'ran\')"',
    }
    parked = await client.dispatch_tool("run_command", risky_args)
    assert parked["confirmation_required"] is True
    assert len(parked["nonce"]) >= 20
    assert len(parked["call_hash"]) == 64
    assert not marker.exists()

    # Running with unconfirmed nonce is rejected
    with pytest.raises(PermissionError, match="not been locally confirmed"):
        await client.dispatch_tool(
            "run_command", {**risky_args, "confirmation_nonce": parked["nonce"]}
        )
    assert not marker.exists()

    # 3. Argument / tool tampering MUST be rejected even after local confirmation
    monkeypatch.setattr(
        sys,
        "argv",
        ["hermes-local-agent", "--config", str(cfg_path), "confirm", parked["nonce"], "--yes"],
    )
    cli()

    # Tampered argument (different command)
    with pytest.raises(PermissionError, match="tampered"):
        await client.dispatch_tool(
            "run_command",
            {
                "root_path": str(repo),
                "command": "python -c \"print('evil')\"",
                "confirmation_nonce": parked["nonce"],
            },
        )
    # Tampered tool_name (using run_command nonce on delete_file)
    with pytest.raises(PermissionError, match="tampered"):
        await client.dispatch_tool(
            "delete_file",
            {
                "root_path": str(repo),
                "path": "target.txt",
                "confirmation_nonce": parked["nonce"],
            },
        )

    # 4. Exact match after local confirmation succeeds ONCE
    exec_res = await client.dispatch_tool(
        "run_command", {**risky_args, "confirmation_nonce": parked["nonce"]}
    )
    assert exec_res["exit_code"] == 0
    assert marker.exists()

    # 5. Replay with same nonce is blocked (single-use)
    marker.unlink()
    with pytest.raises(PermissionError, match="replay blocked|already used"):
        await client.dispatch_tool(
            "run_command", {**risky_args, "confirmation_nonce": parked["nonce"]}
        )
    assert not marker.exists()

    # 6. 10-minute expiration (> 600s) blocks confirmation & execution
    del_args = {"root_path": str(repo), "path": "target.txt"}
    del_parked = await client.dispatch_tool("delete_file", del_args)
    client.policy_gate.confirm_local(del_parked["nonce"])
    fake_now[0] += CONFIRMATION_TTL_SECONDS + 1.0
    with pytest.raises(PermissionError, match="expired"):
        await client.dispatch_tool(
            "delete_file", {**del_args, "confirmation_nonce": del_parked["nonce"]}
        )
    assert (repo / "target.txt").exists()

    # 7. Disconnect invalidates all parked (unconfirmed and confirmed-unconsumed) nonces
    p1 = await client.dispatch_tool("delete_file", del_args)
    p2 = await client.dispatch_tool("delete_file", del_args)
    client.policy_gate.confirm_local(p2["nonce"])
    revoked_count = client.on_disconnect()
    assert revoked_count >= 2

    with pytest.raises(PermissionError, match="invalidated|disconnected"):
        client.policy_gate.confirm_local(p1["nonce"])
    with pytest.raises(PermissionError, match="invalidated|disconnected"):
        await client.dispatch_tool(
            "delete_file", {**del_args, "confirmation_nonce": p2["nonce"]}
        )
    assert (repo / "target.txt").exists()
