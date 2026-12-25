from __future__ import annotations

import asyncio
import os
import re
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

from agent.security import PathSandbox

_CATASTROPHIC_PATTERNS = (
    re.compile(r":\(\)\s*\{\s*:\|\:&\s*\}"),
    re.compile(r"\brm\s+-rf\s+[/\\~](?:\s|$)", re.I),
    re.compile(r"\bmkfs\b", re.I),
    re.compile(r"\bformat\s+[a-z]:", re.I),
    re.compile(r"\breg\s+delete\b", re.I),
    re.compile(r"\bshutdown\b", re.I),
)


def detect_test_command(root: Path) -> str:
    if (root / "package.json").exists():
        if (root / "pnpm-lock.yaml").exists():
            return "corepack pnpm test"
        return "npm test"
    if (root / "pyproject.toml").exists() or (root / "pytest.ini").exists() or (root / "tests").exists():
        return "pytest -q"
    raise ValueError("Could not detect a test command; specify `command` explicitly.")


async def run_command(
    sandbox: PathSandbox,
    root_path: str,
    command: str,
    timeout_seconds: int = 60,
    on_chunk: Callable[[str, str], Awaitable[None]] | None = None,
) -> dict[str, Any]:
    root = sandbox.verify_workspace_root(root_path)
    effective_command = command.strip()
    for pat in _CATASTROPHIC_PATTERNS:
        if pat.search(effective_command):
            raise PermissionError(f"Catastrophic OS command blocked by local agent policy: {effective_command[:80]}")
    if os.name == "nt":
        if effective_command.startswith('"'):
            effective_command = f"& {effective_command}"
        proc = await asyncio.create_subprocess_exec(
            "powershell",
            "-NoProfile",
            "-NonInteractive",
            "-Command",
            effective_command,
            cwd=str(root),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
    else:
        proc = await asyncio.create_subprocess_shell(
            command,
            cwd=str(root),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )

    stdout_lines: list[str] = []
    stderr_lines: list[str] = []

    async def pump(stream: asyncio.StreamReader | None, label: str, bucket: list[str]) -> None:
        if stream is None:
            return
        while True:
            line = await stream.readline()
            if not line:
                break
            text = line.decode("utf-8", errors="replace")
            bucket.append(text)
            if on_chunk:
                await on_chunk(label, text)

    timed_out = False
    try:
        await asyncio.wait_for(
            asyncio.gather(
                pump(proc.stdout, "stdout", stdout_lines),
                pump(proc.stderr, "stderr", stderr_lines),
                proc.wait(),
            ),
            timeout=timeout_seconds,
        )
    except TimeoutError:
        timed_out = True
        proc.kill()
        await proc.wait()

    return {
        "command": command,
        "cwd": str(root),
        "exit_code": -1 if timed_out else (proc.returncode or 0),
        "timed_out": timed_out,
        "stdout": "".join(stdout_lines)[-32_000:],
        "stderr": "".join(stderr_lines)[-16_000:],
    }


async def run_tests(
    sandbox: PathSandbox,
    root_path: str,
    command: str | None = None,
    timeout_seconds: int = 180,
    on_chunk: Callable[[str, str], Awaitable[None]] | None = None,
) -> dict[str, Any]:
    root = sandbox.verify_workspace_root(root_path)
    effective_cmd = command.strip() if command and command.strip() else detect_test_command(root)
    result = await run_command(
        sandbox,
        root_path,
        effective_cmd,
        timeout_seconds=timeout_seconds,
        on_chunk=on_chunk,
    )
    result["passed"] = (result["exit_code"] == 0) and not result["timed_out"]
    return result
