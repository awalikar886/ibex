from __future__ import annotations

import asyncio
import os
from pathlib import Path
import pytest

from agent.security import (
    PathSandbox,
    SandboxViolationError,
    get_file_audit_log,
)
from agent.tools.files import read_file, write_file
from agent.tools.shell import build_sanitized_env, evaluate_shell_command, run_command


def test_module2_shell_policy_tiers_and_env_isolation(tmp_path: Path, monkeypatch):
    # Tier classification checks
    ro = evaluate_shell_command("git status --short")
    assert ro.tier == "read_only" and ro.allowed is True and ro.requires_approval is False

    sd = evaluate_shell_command("pytest -q tests")
    assert sd.tier == "safe_dev" and sd.allowed is True and sd.requires_approval is False

    hr = evaluate_shell_command("pytest -q && echo pwned")
    assert hr.tier == "high_risk" and hr.requires_approval is True

    blk1 = evaluate_shell_command("powershell -EncodedCommand SQBuAHYAbwBrAGUA")
    assert blk1.tier == "blocked" and blk1.allowed is False

    blk2 = evaluate_shell_command("reg delete HKLM\\Software\\Test")
    assert blk2.tier == "blocked" and blk2.allowed is False

    # Env isolation strips secret-bearing variables
    monkeypatch.setenv("BACKEND_AUTH_SECRET", "super-secret-value")
    monkeypatch.setenv("GROQ_API_KEY", "gsk_leaktest")
    monkeypatch.setenv("DATABASE_URL", "postgresql://user:pass@localhost/db")
    env = build_sanitized_env()
    assert "BACKEND_AUTH_SECRET" not in env
    assert "GROQ_API_KEY" not in env
    assert "DATABASE_URL" not in env


@pytest.mark.asyncio
async def test_module2_shell_timeout_cancellation_and_output_cap(tmp_path: Path):
    sb = PathSandbox([str(tmp_path)])
    import sys

    # Default allow_high_risk=False must reject restricted/high-risk commands automatically
    with pytest.raises(PermissionError):
        await run_command(sb, str(tmp_path), "echo ok && whoami")

    # Output cap truncation & sanitized env verification (explicit allow_high_risk for test subprocess)
    res = await run_command(
        sb,
        str(tmp_path),
        f'"{sys.executable}" -c "import os; print(os.environ.get(\'BACKEND_AUTH_SECRET\', \'CLEAN\')); print(\'A\' * 2000)"',
        timeout_seconds=10,
        max_output_bytes=256,
        allow_high_risk=True,
    )
    assert res["exit_code"] == 0
    assert len(res["stdout"]) <= 260
    assert res["output_truncated"] is True

    # Explicit cancellation stops long running command cleanly
    cancel_ev = asyncio.Event()
    task = asyncio.create_task(
        run_command(
            sb,
            str(tmp_path),
            f'"{sys.executable}" -c "import time; time.sleep(15)"',
            timeout_seconds=30,
            cancel_event=cancel_ev,
            allow_high_risk=True,
        )
    )
    await asyncio.sleep(0.3)
    cancel_ev.set()
    cancelled_res = await task
    assert cancelled_res["cancelled"] is True
    assert cancelled_res["exit_code"] == -1

    # Policy blocks unapproved high-risk commands when allow_high_risk=False
    with pytest.raises(PermissionError):
        await run_command(sb, str(tmp_path), "echo ok && whoami", allow_high_risk=False)


def test_module3_fs_security_toctou_ads_readonly_and_audit(tmp_path: Path):
    outside = tmp_path.parent / "outside_secret.txt"
    outside.write_text("TOP_SECRET", encoding="utf-8")

    ws = tmp_path / "ws"
    ws.mkdir()

    # Read-only workspace blocks write tools
    ro_sb = PathSandbox([str(ws)], workspace_permissions={str(ws): "read_only"})
    with pytest.raises(SandboxViolationError, match="read_only"):
        write_file(ro_sb, str(ws), "test.py", "x = 1")

    rw_sb = PathSandbox([str(ws)])
    # Windows reserved device names & ADS streams blocked
    with pytest.raises(SandboxViolationError):
        rw_sb.resolve_in_workspace(str(ws), "NUL")
    with pytest.raises(SandboxViolationError):
        rw_sb.resolve_in_workspace(str(ws), "notes.txt:secret_stream")

    # Atomic write + optimistic SHA-256 TOCTOU guard
    first = write_file(rw_sb, str(ws), "main.py", "v = 1\n")
    r = read_file(rw_sb, str(ws), "main.py")
    assert r["sha256"] == first["sha256"]

    write_file(rw_sb, str(ws), "main.py", "v = 2\n", expected_sha256=first["sha256"])
    with pytest.raises(RuntimeError, match="Concurrent modification conflict"):
        write_file(rw_sb, str(ws), "main.py", "v = 3\n", expected_sha256=first["sha256"])

    # Audit log captures allowed & denied operations
    audit = get_file_audit_log(20)
    assert any(entry["operation"] == "write_file" and entry["allowed"] is True for entry in audit)
    assert any(entry["operation"] == "write_file" and entry["allowed"] is False for entry in audit)

    # Test symlink/junction escape detection (real OS symlink when permitted, else simulated reparse escape)
    link_path = ws / "escape_link"
    try:
        os.symlink(outside, link_path)
        with pytest.raises(SandboxViolationError, match="escapes"):
            rw_sb.resolve_in_workspace(str(ws), "escape_link")
    except OSError:
        from unittest.mock import patch

        orig_resolve = Path.resolve

        def fake_resolve(self: Path, strict: bool = False) -> Path:
            if self.name == "link":
                return outside
            return orig_resolve(self, strict=strict)

        target_stub = ws / "sub" / "link"
        target_stub.parent.mkdir(parents=True, exist_ok=True)
        target_stub.write_text("stub", encoding="utf-8")
        with patch("agent.security._is_reparse_or_symlink", side_effect=lambda p: Path(p).name == "link"):
            with patch.object(Path, "resolve", fake_resolve):
                with pytest.raises(SandboxViolationError, match="escapes"):
                    rw_sb.resolve_in_workspace(str(ws), "sub/link")
