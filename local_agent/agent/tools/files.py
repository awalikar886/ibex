from __future__ import annotations

import difflib
import os
from pathlib import Path
from typing import Any

from agent.security import PathSandbox, is_sensitive_path

IGNORED_DIRS = {
    ".git",
    "node_modules",
    ".next",
    ".venv",
    "venv",
    "__pycache__",
    ".pytest_cache",
    "dist",
    "build",
    "coverage",
}


def list_files(
    sandbox: PathSandbox,
    root_path: str,
    subpath: str = "",
    max_depth: int = 4,
    max_entries: int = 1000,
) -> dict[str, Any]:
    root = sandbox.verify_workspace_root(root_path)
    target = sandbox.resolve_in_workspace(root_path, subpath)
    if not target.exists():
        raise FileNotFoundError(f"Directory not found: {subpath}")

    entries: list[dict[str, Any]] = []
    base_depth = len(target.parts)

    for dirpath, dirnames, filenames in os.walk(target):
        current = Path(dirpath)
        depth = len(current.parts) - base_depth
        dirnames[:] = sorted(d for d in dirnames if d not in IGNORED_DIRS)

        for dname in dirnames:
            dpath = current / dname
            entries.append(
                {
                    "path": dpath.relative_to(root).as_posix(),
                    "name": dname,
                    "type": "dir",
                    "depth": depth + 1,
                }
            )
            if len(entries) >= max_entries:
                return {"root": str(root), "entries": entries, "truncated": True}

        for fname in sorted(filenames):
            fpath = current / fname
            rel_posix = fpath.relative_to(root).as_posix()
            if is_sensitive_path(rel_posix):
                continue
            try:
                size = fpath.stat().st_size
            except OSError:
                size = 0
            entries.append(
                {
                    "path": rel_posix,
                    "name": fname,
                    "type": "file",
                    "size": size,
                    "depth": depth + 1,
                }
            )
            if len(entries) >= max_entries:
                return {"root": str(root), "entries": entries, "truncated": True}

        if depth + 1 >= max_depth:
            dirnames[:] = []

    return {"root": str(root), "entries": entries, "truncated": False}


def read_file(
    sandbox: PathSandbox,
    root_path: str,
    path: str,
    start_line: int | None = None,
    end_line: int | None = None,
    max_bytes: int = 250_000,
) -> dict[str, Any]:
    target = sandbox.resolve_in_workspace(root_path, path)
    if not target.exists() or not target.is_file():
        raise FileNotFoundError(f"File not found: {path}")

    raw = target.read_bytes()
    if b"\x00" in raw[:4096]:
        raise ValueError(f"File '{path}' appears to be binary and cannot be read as text.")
    if len(raw) > max_bytes and start_line is None and end_line is None:
        raw = raw[:max_bytes]
        truncated = True
    else:
        truncated = False

    text = raw.decode("utf-8", errors="replace")
    lines = text.splitlines()
    total_lines = len(lines)

    s = max(1, start_line or 1)
    e = min(total_lines, end_line or total_lines) if total_lines > 0 else 0
    selected = lines[s - 1 : e] if e >= s else []

    return {
        "path": path.replace("\\", "/"),
        "content": "\n".join(selected),
        "start_line": s,
        "end_line": e,
        "total_lines": total_lines,
        "truncated": truncated,
    }


def write_file(
    sandbox: PathSandbox,
    root_path: str,
    path: str,
    content: str,
) -> dict[str, Any]:
    target = sandbox.resolve_in_workspace(root_path, path)
    existed = target.exists()
    before = target.read_text(encoding="utf-8", errors="replace") if existed else ""
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8", newline="\n")

    diff = "".join(
        difflib.unified_diff(
            before.splitlines(keepends=True),
            content.splitlines(keepends=True),
            fromfile=f"a/{path}",
            tofile=f"b/{path}",
        )
    )
    return {
        "path": path.replace("\\", "/"),
        "created": not existed,
        "bytes_written": len(content.encode("utf-8")),
        "diff": diff,
    }


def apply_patch(
    sandbox: PathSandbox,
    root_path: str,
    path: str,
    target_text: str | None = None,
    replacement_text: str | None = None,
    edits: list[dict[str, str]] | None = None,
) -> dict[str, Any]:
    """Applies one or more exact search/replace edits safely and returns unified diff."""
    target = sandbox.resolve_in_workspace(root_path, path)
    if not target.exists() or not target.is_file():
        raise FileNotFoundError(f"File not found for patch: {path}")

    original = target.read_text(encoding="utf-8")
    updated = original

    patch_ops: list[dict[str, str]] = list(edits or [])
    if target_text is not None and replacement_text is not None:
        patch_ops.append({"target": target_text, "replacement": replacement_text})

    if not patch_ops:
        raise ValueError("No patch operations provided.")

    for idx, op in enumerate(patch_ops):
        needle = op.get("target", "")
        repl = op.get("replacement", "")
        if not needle:
            raise ValueError(f"Patch operation {idx} has empty target text.")
        count = updated.count(needle)
        if count == 0:
            raise ValueError(f"Patch target #{idx + 1} not found in '{path}'.")
        if count > 1:
            raise ValueError(
                f"Patch target #{idx + 1} matched {count} times in '{path}'; provide more context."
            )
        updated = updated.replace(needle, repl, 1)

    target.write_text(updated, encoding="utf-8", newline="\n")
    diff = "".join(
        difflib.unified_diff(
            original.splitlines(keepends=True),
            updated.splitlines(keepends=True),
            fromfile=f"a/{path}",
            tofile=f"b/{path}",
        )
    )
    return {
        "path": path.replace("\\", "/"),
        "applied_edits": len(patch_ops),
        "diff": diff,
    }


def delete_file(
    sandbox: PathSandbox,
    root_path: str,
    path: str,
) -> dict[str, Any]:
    root = sandbox.verify_workspace_root(root_path)
    target = sandbox.resolve_in_workspace(root_path, path)
    if target == root:
        raise PermissionError("Cannot delete workspace root directory.")
    if not target.exists():
        return {"path": path.replace("\\", "/"), "deleted": False}
    if target.is_dir():
        raise IsADirectoryError(f"Refusing to delete directory via delete_file: {path}")
    target.unlink()
    return {"path": path.replace("\\", "/"), "deleted": True}
