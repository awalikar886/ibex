from __future__ import annotations

import asyncio
from dataclasses import dataclass
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
from collections.abc import Awaitable, Callable
from typing import Any, Literal

from agent.security import PathSandbox, record_file_audit

ExecutionTier = Literal["read_only", "safe_dev", "restricted", "high_risk", "blocked"]

_DISALLOWED_BINARIES = {
    "format",
    "mkfs",
    "fdisk",
    "diskpart",
    "bcdedit",
    "vssadmin",
    "cipher",
    "reg",
    "shutdown",
    "reboot",
    "halt",
    "poweroff",
    "sc",
    "net",
    "runas",
    "sudo",
    "su",
}

_READ_ONLY_GIT_SUBCOMMANDS = {"status", "diff", "log", "branch", "show", "rev-parse", "ls-files"}
_SAFE_DEV_BINARIES = {"pytest", "vitest", "ruff", "mypy", "tsc", "eslint"}
_SHELL_METACHARS_RE = re.compile(r"(?:&&|\|\||[;|><`]|[$][(]|\r|\n)")

_CATASTROPHIC_PATTERNS = (
    re.compile(r":\(\)\s*\{\s*:\|\:&\s*\}"),
    re.compile(r"\brm\s+-rf\s+[/\\~](?:\s|$)", re.I),
    re.compile(r"\bmkfs\b", re.I),
    re.compile(r"\bformat\s+[a-z]:", re.I),
    re.compile(r"\breg\s+delete\b", re.I),
    re.compile(r"\bshutdown\b", re.I),
    re.compile(r"\b(?:powershell|pwsh)\b.*?(?:-e(?:nc(?:odedcommand)?)?\s+[A-Za-z0-9+/=]{8,}|\biex\b|\bInvoke-Expression\b)", re.I),
    re.compile(r"\b(?:curl|wget)\b[^|]*\|\s*(?:sh|bash|pwsh|powershell)", re.I),
)

_SAFE_ENV_KEYS = {
    "PATH",
    "PATHEXT",
    "SYSTEMROOT",
    "WINDIR",
    "COMSPEC",
    "TEMP",
    "TMP",
    "HOME",
    "USERPROFILE",
    "HOMEDRIVE",
    "HOMEPATH",
    "VIRTUAL_ENV",
    "CONDA_PREFIX",
    "NODE_ENV",
    "CI",
    "TERM",
    "COLORTERM",
    "LANG",
    "LC_ALL",
}
_SECRET_ENV_SUBSTRINGS = ("SECRET", "KEY", "TOKEN", "PASSWORD", "PASSWD", "CREDENTIAL", "AUTH", "DATABASE_URL", "DSN")


@dataclass(frozen=True)
class CommandPolicyDecision:
    tier: ExecutionTier
    allowed: bool
    requires_approval: bool
    executable: str
    args: list[str]
    reason: str


def build_sanitized_env(extra_env: dict[str, str] | None = None) -> dict[str, str]:
    """Builds an isolated child environment without leaking host/backend secrets."""
    sanitized: dict[str, str] = {}
    for k, v in os.environ.items():
        ku = k.upper()
        if any(marker in ku for marker in _SECRET_ENV_SUBSTRINGS):
            continue
        if ku in _SAFE_ENV_KEYS or ku.startswith(("PYTHON", "NPM_", "PNPM_", "GIT_AUTHOR_", "GIT_COMMITTER_")):
            sanitized[k] = v
    sanitized.setdefault("PYTHONDONTWRITEBYTECODE", "1")
    sanitized.setdefault("GIT_TERMINAL_PROMPT", "0")
    if extra_env:
        for k, v in extra_env.items():
            if not any(m in k.upper() for m in _SECRET_ENV_SUBSTRINGS):
                sanitized[k] = v
    return sanitized


def evaluate_shell_command(command: str) -> CommandPolicyDecision:
    clean = (command or "").strip()
    if not clean:
        return CommandPolicyDecision("blocked", False, False, "", [], "Command must not be empty.")
    if "\x00" in clean:
        return CommandPolicyDecision("blocked", False, False, "", [], "Null byte rejected.")

    for pat in _CATASTROPHIC_PATTERNS:
        if pat.search(clean):
            return CommandPolicyDecision(
                "blocked",
                False,
                False,
                "",
                [],
                f"Catastrophic or obfuscated command blocked by policy: {clean[:80]}",
            )

    if _SHELL_METACHARS_RE.search(clean):
        return CommandPolicyDecision(
            "high_risk",
            True,
            True,
            clean.split()[0].lower(),
            [],
            "Shell chaining, piping, redirection, or subshell syntax requires explicit approval.",
        )

    try:
        tokens = shlex.split(clean, posix=(os.name != "nt"))
    except ValueError as exc:
        return CommandPolicyDecision("blocked", False, False, "", [], f"Malformed command quoting: {exc}")

    if not tokens:
        return CommandPolicyDecision("blocked", False, False, "", [], "Empty tokenized command.")

    exe_raw = tokens[0].strip("\"'")
    exe_name = Path(exe_raw).stem.lower()
    args = [t.strip("\"'") if os.name == "nt" else t for t in tokens[1:]]

    if exe_name in _DISALLOWED_BINARIES:
        return CommandPolicyDecision(
            "blocked",
            False,
            False,
            exe_name,
            args,
            f"Executable '{exe_name}' is blocked by terminal security policy.",
        )

    # Check read-only commands
    if exe_name == "git":
        sub = args[0].lower() if args else ""
        dangerous_git_flags = any(
            a.startswith(("--exec", "--upload-pack", "--receive-pack", "-c"))
            for a in args
        )
        if sub in _READ_ONLY_GIT_SUBCOMMANDS and not dangerous_git_flags:
            return CommandPolicyDecision("read_only", True, False, exe_name, args, f"Read-only git {sub}")
        return CommandPolicyDecision("high_risk", True, True, exe_name, args, f"Mutating git {sub or 'command'} requires approval")

    if exe_name in ("pwd", "dir", "ls", "which", "where", "echo"):
        return CommandPolicyDecision("read_only", True, False, exe_name, args, f"Read-only command {exe_name}")

    if exe_name in _SAFE_DEV_BINARIES:
        return CommandPolicyDecision("safe_dev", True, False, exe_name, args, f"Safe dev/test tool {exe_name}")

    if exe_name in ("python", "python3") and len(args) >= 2 and args[0] == "-m" and args[1] in ("pytest", "ruff", "mypy", "py_compile"):
        return CommandPolicyDecision("safe_dev", True, False, exe_name, args, f"Safe Python dev module {args[1]}")

    if exe_name in ("pnpm", "npm", "corepack") and args and args[0] in ("test", "lint", "typecheck"):
        return CommandPolicyDecision("safe_dev", True, False, exe_name, args, f"Safe package script {exe_name} {args[0]}")

    if exe_name in ("python", "python3", "node", "npx", "pnpm", "npm", "pip", "uvicorn"):
        return CommandPolicyDecision("restricted", True, True, exe_name, args, f"Restricted runtime command '{exe_name}' requires approval")

    return CommandPolicyDecision("high_risk", True, True, exe_name, args, f"Unlisted command '{exe_name}' requires explicit approval")


class _WindowsJobGuard:
    """Best-effort Windows Job Object applying memory limit + kill-on-close process tree cleanup."""

    def __init__(self, max_memory_mb: int = 1024) -> None:
        self._handle: int | None = None
        self._max_memory_mb = max_memory_mb

    def attach(self, pid: int) -> None:
        if os.name != "nt":
            return
        try:
            import ctypes
            from ctypes import wintypes

            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            job = kernel32.CreateJobObjectW(None, None)
            if not job:
                return

            class IO_COUNTERS(ctypes.Structure):
                _fields_ = [(n, ctypes.c_uint64) for n in ("ReadOperationCount", "WriteOperationCount", "OtherOperationCount", "ReadTransferCount", "WriteTransferCount", "OtherTransferCount")]

            class JOBOBJECT_BASIC_LIMIT_INFORMATION(ctypes.Structure):
                _fields_ = [
                    ("PerProcessUserTimeLimit", ctypes.c_int64),
                    ("PerJobUserTimeLimit", ctypes.c_int64),
                    ("LimitFlags", wintypes.DWORD),
                    ("MinimumWorkingSetSize", ctypes.c_size_t),
                    ("MaximumWorkingSetSize", ctypes.c_size_t),
                    ("ActiveProcessLimit", wintypes.DWORD),
                    ("Affinity", ctypes.c_size_t),
                    ("PriorityClass", wintypes.DWORD),
                    ("SchedulingClass", wintypes.DWORD),
                ]

            class JOBOBJECT_EXTENDED_LIMIT_INFORMATION(ctypes.Structure):
                _fields_ = [
                    ("BasicLimitInformation", JOBOBJECT_BASIC_LIMIT_INFORMATION),
                    ("IoInfo", IO_COUNTERS),
                    ("ProcessMemoryLimit", ctypes.c_size_t),
                    ("JobMemoryLimit", ctypes.c_size_t),
                    ("PeakProcessMemoryUsed", ctypes.c_size_t),
                    ("PeakJobMemoryUsed", ctypes.c_size_t),
                ]

            JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x2000
            JOB_OBJECT_LIMIT_PROCESS_MEMORY = 0x0100
            JobObjectExtendedLimitInformation = 9

            info = JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
            flags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
            if self._max_memory_mb > 0:
                flags |= JOB_OBJECT_LIMIT_PROCESS_MEMORY
                info.ProcessMemoryLimit = self._max_memory_mb * 1024 * 1024
            info.BasicLimitInformation.LimitFlags = flags
            kernel32.SetInformationJobObject(job, JobObjectExtendedLimitInformation, ctypes.byref(info), ctypes.sizeof(info))

            PROCESS_SET_QUOTA = 0x0100
            PROCESS_TERMINATE = 0x0001
            proc_handle = kernel32.OpenProcess(PROCESS_SET_QUOTA | PROCESS_TERMINATE, False, pid)
            if proc_handle:
                kernel32.AssignProcessToJobObject(job, proc_handle)
                kernel32.CloseHandle(proc_handle)
            self._handle = job
        except Exception:
            self._handle = None

    def close(self) -> None:
        if os.name == "nt" and self._handle:
            try:
                import ctypes
                ctypes.WinDLL("kernel32", use_last_error=True).CloseHandle(self._handle)
            except Exception:
                pass
            self._handle = None


async def _terminate_process_tree(proc: asyncio.subprocess.Process) -> None:
    if proc.returncode is not None:
        return
    if os.name == "nt":
        try:
            killer = await asyncio.create_subprocess_exec(
                "taskkill",
                "/F",
                "/T",
                "/PID",
                str(proc.pid),
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.DEVNULL,
            )
            await asyncio.wait_for(killer.wait(), timeout=5.0)
        except Exception:
            try:
                proc.kill()
            except ProcessLookupError:
                pass
    else:
        import signal
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except Exception:
            try:
                proc.kill()
            except ProcessLookupError:
                pass
    try:
        await asyncio.wait_for(proc.wait(), timeout=3.0)
    except Exception:
        pass


def detect_test_command(root: Path) -> str:
    if (root / "package.json").exists():
        if (root / "pnpm-lock.yaml").exists():
            return "pnpm test"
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
    *,
    allow_high_risk: bool = False,
    max_memory_mb: int = 1024,
    max_output_bytes: int = 65_536,
    cancel_event: asyncio.Event | None = None,
) -> dict[str, Any]:
    root = sandbox.verify_workspace_root(root_path)
    decision = evaluate_shell_command(command)

    if not decision.allowed or decision.tier == "blocked":
        record_file_audit(
            operation="run_command",
            root_path=str(root),
            target_path=command[:120],
            allowed=False,
            detail=decision.reason,
        )
        raise PermissionError(decision.reason)

    if decision.requires_approval and not allow_high_risk:
        record_file_audit(
            operation="run_command",
            root_path=str(root),
            target_path=command[:120],
            allowed=False,
            detail="Execution tier requires approval",
        )
        raise PermissionError(f"Command rejected by execution policy ({decision.tier}): {decision.reason}")

    env = build_sanitized_env()
    effective_command = command.strip()

    # For safe read-only & dev commands with parsed tokens, resolve binary and avoid shell when direct binary exists
    resolved_bin = shutil.which(decision.executable) if decision.executable else None
    is_direct_binary = bool(resolved_bin) and (os.name != "nt" or resolved_bin.lower().endswith((".exe", ".com")))
    use_direct_exec = decision.tier in ("read_only", "safe_dev") and is_direct_binary
    if use_direct_exec and resolved_bin:
        proc = await asyncio.create_subprocess_exec(
            resolved_bin,
            *decision.args,
            cwd=str(root),
            env=env,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            creationflags=subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0,
            start_new_session=(os.name != "nt"),
        )
    elif os.name == "nt":
        if effective_command.startswith('"'):
            effective_command = f"& {effective_command}"
        proc = await asyncio.create_subprocess_exec(
            "powershell",
            "-NoProfile",
            "-NonInteractive",
            "-Command",
            effective_command,
            cwd=str(root),
            env=env,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            creationflags=subprocess.CREATE_NEW_PROCESS_GROUP,
        )
    else:
        proc = await asyncio.create_subprocess_shell(
            effective_command,
            cwd=str(root),
            env=env,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            start_new_session=True,
        )

    job_guard = _WindowsJobGuard(max_memory_mb=max_memory_mb)
    job_guard.attach(proc.pid)

    stdout_chunks: list[str] = []
    stderr_chunks: list[str] = []
    stdout_bytes = 0
    stderr_bytes = 0
    output_truncated = False

    async def pump(stream: asyncio.StreamReader | None, label: str) -> None:
        nonlocal stdout_bytes, stderr_bytes, output_truncated
        if stream is None:
            return
        while True:
            line = await stream.readline()
            if not line:
                break
            text = line.decode("utf-8", errors="replace")
            if label == "stdout":
                remaining = max_output_bytes - stdout_bytes
                if remaining > 0:
                    slice_text = text[:remaining]
                    stdout_chunks.append(slice_text)
                    stdout_bytes += len(slice_text.encode("utf-8"))
                    if len(text) > remaining:
                        output_truncated = True
                else:
                    output_truncated = True
            else:
                remaining_err = (max_output_bytes // 2) - stderr_bytes
                if remaining_err > 0:
                    slice_text = text[:remaining_err]
                    stderr_chunks.append(slice_text)
                    stderr_bytes += len(slice_text.encode("utf-8"))
                    if len(text) > remaining_err:
                        output_truncated = True
                else:
                    output_truncated = True
            if on_chunk:
                await on_chunk(label, text)

    timed_out = False
    cancelled = False

    async def _watch_cancel() -> None:
        if cancel_event is not None:
            await cancel_event.wait()
            nonlocal cancelled
            cancelled = True
            await _terminate_process_tree(proc)

    cancel_task = asyncio.create_task(_watch_cancel()) if cancel_event is not None else None
    try:
        await asyncio.wait_for(
            asyncio.gather(
                pump(proc.stdout, "stdout"),
                pump(proc.stderr, "stderr"),
                proc.wait(),
            ),
            timeout=timeout_seconds,
        )
    except TimeoutError:
        timed_out = True
        await _terminate_process_tree(proc)
    except asyncio.CancelledError:
        cancelled = True
        await _terminate_process_tree(proc)
        raise
    finally:
        if cancel_task and not cancel_task.done():
            cancel_task.cancel()
        await _terminate_process_tree(proc)
        job_guard.close()

    record_file_audit(
        operation="run_command",
        root_path=str(root),
        target_path=command[:120],
        allowed=True,
        detail=f"tier={decision.tier} exit={-1 if (timed_out or cancelled) else (proc.returncode or 0)}",
    )
    return {
        "command": command,
        "cwd": str(root),
        "policy_tier": decision.tier,
        "exit_code": -1 if (timed_out or cancelled) else (proc.returncode or 0),
        "timed_out": timed_out,
        "cancelled": cancelled,
        "output_truncated": output_truncated,
        "stdout": "".join(stdout_chunks),
        "stderr": "".join(stderr_chunks),
    }


async def run_tests(
    sandbox: PathSandbox,
    root_path: str,
    command: str | None = None,
    timeout_seconds: int = 180,
    on_chunk: Callable[[str, str], Awaitable[None]] | None = None,
    *,
    allow_high_risk: bool = False,
) -> dict[str, Any]:
    root = sandbox.verify_workspace_root(root_path)
    effective_cmd = command.strip() if command and command.strip() else detect_test_command(root)
    result = await run_command(
        sandbox,
        root_path,
        effective_cmd,
        timeout_seconds=timeout_seconds,
        on_chunk=on_chunk,
        allow_high_risk=allow_high_risk,
    )
    result["passed"] = (result["exit_code"] == 0) and not result["timed_out"] and not result["cancelled"]
    return result
