from __future__ import annotations

import asyncio
import subprocess
import sys
from pathlib import Path

import pytest

LOCAL_AGENT_ROOT = Path(__file__).resolve().parents[1]
if str(LOCAL_AGENT_ROOT) not in sys.path:
    sys.path.insert(0, str(LOCAL_AGENT_ROOT))

from agent.config import AgentConfig  # noqa: E402
from agent.security import SandboxViolationError  # noqa: E402
from agent.ws_client import LocalAgentClient  # noqa: E402


@pytest.mark.asyncio
async def test_sandbox_blocks_traversal_and_unauthorized_roots(tmp_path: Path):
    allowed = tmp_path / "allowed"
    allowed.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.txt").write_text("nope", encoding="utf-8")

    client = LocalAgentClient(
        AgentConfig(token="hla_test", authorized_folders=[str(allowed)])
    )

    with pytest.raises(SandboxViolationError):
        await client.dispatch_tool("list_files", {"root_path": str(outside)})

    with pytest.raises(SandboxViolationError):
        await client.dispatch_tool(
            "read_file", {"root_path": str(allowed), "path": "../outside/secret.txt"}
        )

    with pytest.raises(SandboxViolationError):
        await client.dispatch_tool(
            "write_file",
            {"root_path": str(allowed), "path": ".git/config", "content": "x"},
        )


@pytest.mark.asyncio
async def test_all_local_agent_file_search_shell_and_git_tools(tmp_path: Path):
    repo = tmp_path / "project"
    repo.mkdir()

    subprocess.run(["git", "init"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.name", "Test User"], cwd=repo, check=True)

    client = LocalAgentClient(
        AgentConfig(token="hla_test", authorized_folders=[str(repo)]),
        config_path=tmp_path / "agent_config.json",
    )

    # write_file + read_file + list_files
    wr = await client.dispatch_tool(
        "write_file",
        {
            "root_path": str(repo),
            "path": "src/calc.py",
            "content": "def add(a, b):\n    return a - b\n",
        },
    )
    assert wr["created"] is True

    lf = await client.dispatch_tool("list_files", {"root_path": str(repo)})
    assert any(e["path"] == "src/calc.py" for e in lf["entries"])

    rf = await client.dispatch_tool(
        "read_file", {"root_path": str(repo), "path": "src/calc.py"}
    )
    assert "return a - b" in rf["content"]

    # apply_patch + search_code (with strict expected_sha256)
    patch_res = await client.dispatch_tool(
        "apply_patch",
        {
            "root_path": str(repo),
            "path": "src/calc.py",
            "target_text": "return a - b",
            "replacement_text": "return a + b",
            "expected_sha256": rf["sha256"],
        },
    )
    assert patch_res["applied_edits"] == 1
    assert "+    return a + b" in patch_res["diff"]

    search_res = await client.dispatch_tool(
        "search_code", {"root_path": str(repo), "query": "return a \\+ b"}
    )
    assert len(search_res["matches"]) == 1

    # git_status + git_commit + git_diff
    gs = await client.dispatch_tool("git_status", {"root_path": str(repo)})
    assert gs["is_git_repo"] is True
    assert gs["clean"] is False

    gc = await client.dispatch_tool(
        "git_commit",
        {"root_path": str(repo), "message": "Add calc", "paths": ["src/calc.py"]},
    )
    assert gc["committed"] is True

    await client.dispatch_tool(
        "write_file",
        {
            "root_path": str(repo),
            "path": "src/calc.py",
            "content": "def add(a, b):\n    return a + b + 0\n",
            "expected_sha256": patch_res["sha256"],
        },
    )
    gd = await client.dispatch_tool("git_diff", {"root_path": str(repo)})
    assert "+    return a + b + 0" in gd["diff"]

    # run_command + run_tests
    await client.dispatch_tool(
        "write_file",
        {
            "root_path": str(repo),
            "path": "test_calc.py",
            "content": "from src.calc import add\ndef test_add():\n    assert add(2, 3) == 5\n",
        },
    )
    # Restricted run_command parks awaiting local confirmation, then runs once confirmed locally
    parked = await client.dispatch_tool(
        "run_command",
        {"root_path": str(repo), "command": "python -c \"print('hello-agent')\""},
    )
    assert parked["confirmation_required"] is True
    client.policy_gate.confirm_local(parked["nonce"])
    cmd_res = await client.dispatch_tool(
        "run_command",
        {
            "root_path": str(repo),
            "command": "python -c \"print('hello-agent')\"",
            "confirmation_nonce": parked["nonce"],
        },
    )
    assert cmd_res["exit_code"] == 0
    assert "hello-agent" in cmd_res["stdout"]

    tests_res = await client.dispatch_tool(
        "run_tests",
        {"root_path": str(repo), "command": f'"{sys.executable}" -m pytest -q'},
    )
    assert tests_res["passed"] is True

    # watch_files
    watch_res = await client.dispatch_tool(
        "watch_files", {"root_path": str(repo), "workspace_id": "ws-1"}
    )
    assert watch_res["watching"] is True
    client.watcher.stop_all()

    # browse_directories + local dialog pick_folder (remote authorize_folder is disabled)
    drives = await client.dispatch_tool("browse_directories", {"path": ""})
    assert len(drives["entries"]) >= 1
    sub = await client.dispatch_tool("browse_directories", {"path": str(tmp_path)})
    assert any(e["name"] == "project" for e in sub["entries"])

    extra_dir = tmp_path / "extra_project"
    extra_dir.mkdir()
    with pytest.raises(ValueError, match="Unknown local agent tool"):
        await client.dispatch_tool("authorize_folder", {"folder": str(extra_dir)})

    from unittest.mock import patch

    with patch("agent.ws_client.pick_folder_native", return_value={"path": str(extra_dir), "cancelled": False}):
        picked = await client.dispatch_tool("pick_folder", {})
    assert str(extra_dir.resolve()) in picked["authorized_folders"]


@pytest.mark.asyncio
async def test_web_tester_distinguishes_missing_playwright_and_missing_browser(monkeypatch, tmp_path: Path):
    from agent.tools import web_tester

    # Case 1: Missing Playwright Node package (no frontend/node_modules or FOX_PLAYWRIGHT_NODE_PATH)
    monkeypatch.delenv("FOX_PLAYWRIGHT_NODE_PATH", raising=False)
    monkeypatch.delenv("NODE_PATH", raising=False)
    monkeypatch.setattr(web_tester, "_resolve_playwright_node_path", lambda: None)

    missing_pkg = await web_tester.run_browser_verification(url="http://127.0.0.1:3107")
    assert missing_pkg["passed"] is False
    assert missing_pkg["error_kind"] == "missing_playwright_package"
    assert "playwright" in missing_pkg["error"].lower()

    # Case 2: Playwright package exists, but Chromium binary is missing
    fake_nm = tmp_path / "node_modules"
    fake_pw = fake_nm / "playwright"
    fake_pw.mkdir(parents=True)
    (tmp_path / "package.json").write_text('{"name":"test-ws","private":true}', encoding="utf-8")
    (fake_pw / "package.json").write_text('{"name":"playwright","main":"index.js"}', encoding="utf-8")
    (fake_pw / "index.js").write_text(
        'module.exports = { chromium: { async launch() { throw new Error("browserType.launch: Executable doesn\'t exist at /tmp/chromium"); } } };',
        encoding="utf-8",
    )
    monkeypatch.setattr(web_tester, "_resolve_playwright_node_path", lambda: str(fake_nm))

    missing_bin = await web_tester.run_browser_verification(url="http://127.0.0.1:3107")
    assert missing_bin["passed"] is False
    assert missing_bin["error_kind"] == "missing_browser_binary"
    assert "Executable doesn't exist" in missing_bin["error"]
    assert missing_pkg["error_kind"] != missing_bin["error_kind"]
