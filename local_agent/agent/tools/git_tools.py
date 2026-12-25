from __future__ import annotations

import asyncio
import re
from typing import Any

from agent.security import PathSandbox


async def _run_git(root: str, args: list[str]) -> tuple[int, str, str]:
    proc = await asyncio.create_subprocess_exec(
        "git",
        *args,
        cwd=root,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    stdout_b, stderr_b = await proc.communicate()
    return (
        proc.returncode or 0,
        stdout_b.decode("utf-8", errors="replace"),
        stderr_b.decode("utf-8", errors="replace"),
    )


async def git_status(sandbox: PathSandbox, root_path: str) -> dict[str, Any]:
    root = sandbox.verify_workspace_root(root_path)
    code, out, err = await _run_git(str(root), ["status", "--porcelain=v1", "-b"])
    if code != 0:
        return {"is_git_repo": False, "error": err.strip(), "files": []}

    lines = out.splitlines()
    branch = None
    files: list[dict[str, str]] = []
    for line in lines:
        if line.startswith("## "):
            branch = line[3:].split("...")[0].strip()
        elif len(line) >= 4:
            status_code = line[:2]
            file_path = line[3:].strip()
            files.append({"status": status_code, "path": file_path})
    return {
        "is_git_repo": True,
        "branch": branch,
        "clean": len(files) == 0,
        "files": files,
    }


async def git_diff(
    sandbox: PathSandbox,
    root_path: str,
    staged: bool = False,
    path: str | None = None,
) -> dict[str, Any]:
    root = sandbox.verify_workspace_root(root_path)
    args = ["diff"]
    if staged:
        args.append("--cached")
    if path:
        sandbox.resolve_in_workspace(root_path, path)
        args.extend(["--", path])

    code, out, err = await _run_git(str(root), args)
    if code != 0:
        if "not a git repository" in err.lower():
            return {"is_git_repo": False, "staged": staged, "path": path, "diff": ""}
        raise RuntimeError(f"git diff failed: {err.strip()}")
    return {"is_git_repo": True, "staged": staged, "path": path, "diff": out[:200_000]}


async def git_commit(
    sandbox: PathSandbox,
    root_path: str,
    message: str,
    paths: list[str] | None = None,
) -> dict[str, Any]:
    root = sandbox.verify_workspace_root(root_path)
    if not message.strip():
        raise ValueError("Commit message must not be empty.")

    if paths:
        for p in paths:
            sandbox.resolve_in_workspace(root_path, p)
        add_code, _, add_err = await _run_git(str(root), ["add", "--", *paths])
    else:
        add_code, _, add_err = await _run_git(str(root), ["add", "-A"])

    if add_code != 0:
        raise RuntimeError(f"git add failed: {add_err.strip()}")

    code, out, err = await _run_git(str(root), ["commit", "-m", message.strip()])
    if code != 0:
        raise RuntimeError(f"git commit failed: {(err or out).strip()}")

    _, sha, _ = await _run_git(str(root), ["rev-parse", "HEAD"])
    return {"committed": True, "sha": sha.strip(), "output": out.strip()}


_SAFE_GIT_REF_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/~^-]{0,120}$")


async def git_rollback(
    sandbox: PathSandbox,
    root_path: str,
    paths: list[str] | None = None,
    target_ref: str = "HEAD",
) -> dict[str, Any]:
    root = sandbox.verify_workspace_root(root_path)
    clean_ref = (target_ref or "HEAD").strip()
    if not _SAFE_GIT_REF_RE.match(clean_ref) or ".." in clean_ref or clean_ref.startswith("-"):
        raise ValueError(f"Unsafe or invalid git target_ref: '{target_ref}'")

    args: list[str] = ["checkout", clean_ref, "--"]
    if paths:
        safe_paths: list[str] = []
        for p in paths:
            resolved = sandbox.resolve_in_workspace(root_path, p)
            safe_paths.append(resolved.relative_to(root).as_posix())
        args.extend(safe_paths)
    else:
        args.append(".")

    code, out, err = await _run_git(str(root), args)
    if code != 0:
        raise RuntimeError(f"git rollback failed: {(err or out).strip()}")
    return {"rolled_back": True, "target_ref": clean_ref, "paths": paths or ["."]}
