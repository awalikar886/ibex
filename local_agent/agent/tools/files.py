from __future__ import annotations

import difflib
import hashlib
import os
from pathlib import Path
import tempfile
from typing import Any

from agent.security import PathSandbox, is_sensitive_path, record_file_audit

IGNORED_DIRS = {
    ".git",
    "node_modules",
    ".next",
    ".venv",
    "venv",
    "__pycache__",
    ".pytest_cache",
    "dist",
    "dist-electron",
    "build",
    "coverage",
}


def _atomic_write_text(target: Path, content: str) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".ibex_tmp_", dir=str(target.parent))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, target)
    except Exception:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise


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

    for dirpath, dirnames, filenames in os.walk(target, followlinks=False):
        current = Path(dirpath)
        depth = len(current.parts) - base_depth
        # Skip ignored directories AND any symlinks/junctions to external paths
        safe_dirs: list[str] = []
        for d in sorted(dirnames):
            if d in IGNORED_DIRS:
                continue
            cand = current / d
            if cand.is_symlink():
                continue
            safe_dirs.append(d)
        dirnames[:] = safe_dirs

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
            if fpath.is_symlink():
                continue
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

    record_file_audit(
        operation="list_files",
        root_path=str(root),
        target_path=subpath or ".",
        allowed=True,
        detail=f"{len(entries)} entries",
    )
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
    sha256 = hashlib.sha256(raw).hexdigest()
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

    record_file_audit(
        operation="read_file",
        root_path=root_path,
        target_path=path.replace("\\", "/"),
        allowed=True,
        detail=f"lines {s}-{e}/{total_lines}",
    )
    return {
        "path": path.replace("\\", "/"),
        "content": "\n".join(selected),
        "start_line": s,
        "end_line": e,
        "total_lines": total_lines,
        "truncated": truncated,
        "sha256": sha256,
    }


def write_file(
    sandbox: PathSandbox,
    root_path: str,
    path: str,
    content: str,
    *,
    expected_sha256: str | None = None,
) -> dict[str, Any]:
    target = sandbox.resolve_in_workspace(root_path, path, for_write=True)
    existed = target.exists()
    before_bytes = target.read_bytes() if existed else b""
    if expected_sha256 is not None:
        actual_sha = hashlib.sha256(before_bytes).hexdigest()
        if actual_sha != expected_sha256:
            record_file_audit(
                operation="write_file",
                root_path=root_path,
                target_path=path.replace("\\", "/"),
                allowed=False,
                detail="Optimistic hash mismatch (TOCTOU conflict)",
            )
            raise RuntimeError(
                f"Concurrent modification conflict in '{path}': expected sha256 {expected_sha256[:12]}, found {actual_sha[:12]}."
            )

    before = before_bytes.decode("utf-8", errors="replace") if existed else ""
    _atomic_write_text(target, content)

    diff = "".join(
        difflib.unified_diff(
            before.splitlines(keepends=True),
            content.splitlines(keepends=True),
            fromfile=f"a/{path}",
            tofile=f"b/{path}",
        )
    )
    new_sha = hashlib.sha256(target.read_bytes()).hexdigest()
    record_file_audit(
        operation="write_file",
        root_path=root_path,
        target_path=path.replace("\\", "/"),
        allowed=True,
        detail=f"{'created' if not existed else 'updated'} {len(content.encode('utf-8'))} bytes",
    )
    return {
        "path": path.replace("\\", "/"),
        "created": not existed,
        "bytes_written": len(content.encode("utf-8")),
        "sha256": new_sha,
        "diff": diff,
    }


def apply_patch(
    sandbox: PathSandbox,
    root_path: str,
    path: str,
    target_text: str | None = None,
    replacement_text: str | None = None,
    edits: list[dict[str, str]] | None = None,
    *,
    expected_sha256: str | None = None,
) -> dict[str, Any]:
    """Applies one or more exact search/replace edits safely and returns unified diff."""
    target = sandbox.resolve_in_workspace(root_path, path, for_write=True)
    if not target.exists() or not target.is_file():
        raise FileNotFoundError(f"File not found for patch: {path}")

    raw = target.read_bytes()
    if expected_sha256 is not None:
        actual_sha = hashlib.sha256(raw).hexdigest()
        if actual_sha != expected_sha256:
            raise RuntimeError(
                f"Concurrent modification conflict during patch on '{path}'."
            )

    original = raw.decode("utf-8")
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

    _atomic_write_text(target, updated)
    diff = "".join(
        difflib.unified_diff(
            original.splitlines(keepends=True),
            updated.splitlines(keepends=True),
            fromfile=f"a/{path}",
            tofile=f"b/{path}",
        )
    )
    record_file_audit(
        operation="apply_patch",
        root_path=root_path,
        target_path=path.replace("\\", "/"),
        allowed=True,
        detail=f"{len(patch_ops)} edit(s)",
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
    target = sandbox.resolve_in_workspace(root_path, path, for_write=True)
    if target == root:
        raise PermissionError("Cannot delete workspace root directory.")
    if not target.exists():
        return {"path": path.replace("\\", "/"), "deleted": False}
    if target.is_dir():
        raise IsADirectoryError(f"Refusing to delete directory via delete_file: {path}")
    target.unlink()
    record_file_audit(
        operation="delete_file",
        root_path=str(root),
        target_path=path.replace("\\", "/"),
        allowed=True,
        detail="deleted file",
    )
    return {"path": path.replace("\\", "/"), "deleted": True}
