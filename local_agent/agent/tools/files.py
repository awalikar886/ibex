from __future__ import annotations

import base64
import difflib
import hashlib
import json
import os
from pathlib import Path
import secrets
import tempfile
import threading
from typing import Any

from agent.security import PathSandbox, is_sensitive_path, record_file_audit

EMPTY_SHA256 = hashlib.sha256(b"").hexdigest()

IGNORED_DIRS = {
    ".git",
    ".ibex-worktrees",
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
    ".turbo",
    ".pgdata",
    "generated",
}

BINARY_EXTS = {
    ".png",
    ".jpg",
    ".jpeg",
    ".gif",
    ".webp",
    ".ico",
    ".woff",
    ".woff2",
    ".ttf",
    ".eot",
    ".mp4",
    ".webm",
    ".zip",
    ".tar",
    ".gz",
    ".exe",
    ".dll",
    ".pyd",
    ".node",
    ".pdf",
    ".docx",
    ".db",
    ".sqlite",
    ".sqlite3",
}


class AgentSnapshotStore:
    """Stores exact pre-mutation file bytes on local_agent for lossless rollback."""

    def __init__(self, store_path: Path | None = None, max_snapshots: int = 500) -> None:
        self.store_path = store_path
        self.max_snapshots = max_snapshots
        self._lock = threading.Lock()
        self._snapshots: dict[str, dict[str, Any]] = {}
        self._order: list[str] = []
        if self.store_path is not None and self.store_path.exists():
            self._load_locked()

    def _load_locked(self) -> None:
        if self.store_path is None or not self.store_path.exists():
            return
        try:
            raw = json.loads(self.store_path.read_text(encoding="utf-8"))
        except Exception:
            return
        if isinstance(raw, dict):
            self._snapshots = {str(k): dict(v) for k, v in raw.items() if isinstance(v, dict)}
            self._order = list(self._snapshots.keys())

    def _save_locked(self) -> None:
        if self.store_path is None:
            return
        _atomic_write_bytes(
            self.store_path,
            json.dumps(self._snapshots, separators=(",", ":"), sort_keys=True).encode("utf-8"),
        )

    def capture(
        self,
        *,
        root_path: str,
        rel_path: str,
        existed: bool,
        before_bytes: bytes,
        after_bytes: bytes,
    ) -> str:
        snap_id = f"snap_{secrets.token_hex(12)}"
        norm_root = str(Path(root_path).expanduser().resolve())
        norm_rel = rel_path.replace("\\", "/")
        entry = {
            "snapshot_id": snap_id,
            "root_path": norm_root,
            "path": norm_rel,
            "existed": existed,
            "sha256_before": hashlib.sha256(before_bytes).hexdigest() if existed else None,
            "sha256_after": hashlib.sha256(after_bytes).hexdigest() if after_bytes is not None else None,
            "bytes_b64": base64.b64encode(before_bytes).decode("ascii"),
        }
        with self._lock:
            self._load_locked()
            self._snapshots[snap_id] = entry
            self._order.append(snap_id)
            while len(self._order) > self.max_snapshots:
                oldest = self._order.pop(0)
                self._snapshots.pop(oldest, None)
            self._save_locked()
        return snap_id

    def get(self, snapshot_id: str) -> dict[str, Any] | None:
        with self._lock:
            self._load_locked()
            item = self._snapshots.get(snapshot_id)
            return dict(item) if item else None

    def latest_for_path(self, root_path: str, rel_path: str) -> dict[str, Any] | None:
        norm_root = str(Path(root_path).expanduser().resolve())
        norm_rel = rel_path.replace("\\", "/")
        with self._lock:
            self._load_locked()
            for sid in reversed(self._order):
                item = self._snapshots.get(sid)
                if item and item.get("root_path") == norm_root and item.get("path") == norm_rel:
                    return dict(item)
            return None


_DEFAULT_SNAPSHOT_STORE = AgentSnapshotStore()


def _atomic_write_bytes(target: Path, data: bytes) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".ibex_tmp_", dir=str(target.parent))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, target)
    except Exception:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def _atomic_write_text(target: Path, content: str) -> None:
    _atomic_write_bytes(target, content.replace("\r\n", "\n").encode("utf-8"))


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
    snapshot_store: AgentSnapshotStore | None = None,
) -> dict[str, Any]:
    target = sandbox.resolve_in_workspace(root_path, path, for_write=True)
    existed = target.exists()
    before_bytes = target.read_bytes() if existed else b""
    actual_sha = hashlib.sha256(before_bytes).hexdigest()

    if existed:
        if not expected_sha256:
            record_file_audit(
                operation="write_file",
                root_path=root_path,
                target_path=path.replace("\\", "/"),
                allowed=False,
                detail="Missing expected_sha256 when overwriting existing file",
            )
            raise ValueError(
                f"expected_sha256 is required when overwriting existing file '{path}'."
            )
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
    elif expected_sha256 is not None and expected_sha256 != "" and expected_sha256 != EMPTY_SHA256:
        record_file_audit(
            operation="write_file",
            root_path=root_path,
            target_path=path.replace("\\", "/"),
            allowed=False,
            detail="Expected sha256 provided for non-existent file",
        )
        raise RuntimeError(
            f"Concurrent modification conflict in '{path}': file does not exist, expected sha256 {expected_sha256[:12]}."
        )

    before = before_bytes.decode("utf-8", errors="replace") if existed else ""
    _atomic_write_text(target, content)
    after_bytes = target.read_bytes()
    new_sha = hashlib.sha256(after_bytes).hexdigest()

    store = snapshot_store or _DEFAULT_SNAPSHOT_STORE
    snap_id = store.capture(
        root_path=root_path,
        rel_path=path,
        existed=existed,
        before_bytes=before_bytes,
        after_bytes=after_bytes,
    )

    diff = "".join(
        difflib.unified_diff(
            before.splitlines(keepends=True),
            content.splitlines(keepends=True),
            fromfile=f"a/{path}",
            tofile=f"b/{path}",
        )
    )
    record_file_audit(
        operation="write_file",
        root_path=root_path,
        target_path=path.replace("\\", "/"),
        allowed=True,
        detail=f"{'created' if not existed else 'updated'} {len(after_bytes)} bytes",
    )
    return {
        "path": path.replace("\\", "/"),
        "created": not existed,
        "bytes_written": len(after_bytes),
        "previous_sha256": actual_sha if existed else None,
        "sha256": new_sha,
        "snapshot_id": snap_id,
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
    snapshot_store: AgentSnapshotStore | None = None,
) -> dict[str, Any]:
    """Applies one or more exact search/replace edits safely and returns unified diff."""
    target = sandbox.resolve_in_workspace(root_path, path, for_write=True)
    if not target.exists() or not target.is_file():
        raise FileNotFoundError(f"File not found for patch: {path}")

    raw = target.read_bytes()
    actual_sha = hashlib.sha256(raw).hexdigest()
    if not expected_sha256:
        record_file_audit(
            operation="apply_patch",
            root_path=root_path,
            target_path=path.replace("\\", "/"),
            allowed=False,
            detail="Missing expected_sha256 on apply_patch",
        )
        raise ValueError(f"expected_sha256 is required when patching '{path}'.")
    if actual_sha != expected_sha256:
        record_file_audit(
            operation="apply_patch",
            root_path=root_path,
            target_path=path.replace("\\", "/"),
            allowed=False,
            detail="Optimistic hash mismatch during patch",
        )
        raise RuntimeError(
            f"Concurrent modification conflict during patch on '{path}': expected {expected_sha256[:12]}, found {actual_sha[:12]}."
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
    after_bytes = target.read_bytes()
    new_sha = hashlib.sha256(after_bytes).hexdigest()

    store = snapshot_store or _DEFAULT_SNAPSHOT_STORE
    snap_id = store.capture(
        root_path=root_path,
        rel_path=path,
        existed=True,
        before_bytes=raw,
        after_bytes=after_bytes,
    )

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
        "previous_sha256": actual_sha,
        "sha256": new_sha,
        "snapshot_id": snap_id,
        "diff": diff,
    }


def delete_file(
    sandbox: PathSandbox,
    root_path: str,
    path: str,
    *,
    snapshot_store: AgentSnapshotStore | None = None,
) -> dict[str, Any]:
    root = sandbox.verify_workspace_root(root_path)
    target = sandbox.resolve_in_workspace(root_path, path, for_write=True)
    if target == root:
        raise PermissionError("Cannot delete workspace root directory.")
    if not target.exists():
        return {"path": path.replace("\\", "/"), "deleted": False}
    if target.is_dir():
        raise IsADirectoryError(f"Refusing to delete directory via delete_file: {path}")
    before_bytes = target.read_bytes()
    prev_sha = hashlib.sha256(before_bytes).hexdigest()
    store = snapshot_store or _DEFAULT_SNAPSHOT_STORE
    snap_id = store.capture(
        root_path=root_path,
        rel_path=path,
        existed=True,
        before_bytes=before_bytes,
        after_bytes=b"",
    )
    target.unlink()
    record_file_audit(
        operation="delete_file",
        root_path=str(root),
        target_path=path.replace("\\", "/"),
        allowed=True,
        detail="deleted file",
    )
    return {
        "path": path.replace("\\", "/"),
        "deleted": True,
        "previous_sha256": prev_sha,
        "snapshot_id": snap_id,
    }


def rollback_snapshot(
    sandbox: PathSandbox,
    root_path: str,
    *,
    snapshot_id: str | None = None,
    path: str | None = None,
    snapshot_store: AgentSnapshotStore | None = None,
) -> dict[str, Any]:
    """Restores exact pre-mutation bytes from a local agent snapshot."""
    store = snapshot_store or _DEFAULT_SNAPSHOT_STORE
    snap: dict[str, Any] | None = None
    if snapshot_id:
        snap = store.get(snapshot_id)
    elif path:
        snap = store.latest_for_path(root_path, path)
    if not snap:
        raise FileNotFoundError(f"Snapshot not found (snapshot_id={snapshot_id}, path={path})")

    norm_root = str(sandbox.verify_workspace_root(root_path))
    if snap.get("root_path") != norm_root:
        raise PermissionError("Snapshot belongs to a different workspace root.")

    rel_path = str(snap["path"])
    target = sandbox.resolve_in_workspace(root_path, rel_path, for_write=True)
    existed_before = bool(snap.get("existed"))
    raw_bytes = base64.b64decode(str(snap.get("bytes_b64") or ""))

    if existed_before:
        _atomic_write_bytes(target, raw_bytes)
        restored_sha = hashlib.sha256(target.read_bytes()).hexdigest()
    else:
        if target.exists() and target.is_file():
            target.unlink()
        restored_sha = None

    record_file_audit(
        operation="rollback_snapshot",
        root_path=norm_root,
        target_path=rel_path,
        allowed=True,
        detail=f"snapshot={snap['snapshot_id']} existed_before={existed_before}",
    )
    return {
        "rolled_back": True,
        "snapshot_id": snap["snapshot_id"],
        "path": rel_path,
        "existed_before": existed_before,
        "restored_sha256": restored_sha,
        "bytes_restored": len(raw_bytes) if existed_before else 0,
    }


def scan_manifest(
    sandbox: PathSandbox,
    root_path: str,
    *,
    known_hashes: dict[str, str] | None = None,
    max_files: int = 5000,
    max_file_bytes: int = 512_000,
) -> dict[str, Any]:
    """Scans workspace locally and returns a path + SHA-256 manifest excluding sensitive/binary files."""
    root = sandbox.verify_workspace_root(root_path)
    manifest: list[dict[str, Any]] = []

    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        current = Path(dirpath)
        safe_dirs: list[str] = []
        for d in sorted(dirnames):
            if d in IGNORED_DIRS or d.startswith(".cache"):
                continue
            cand = current / d
            if cand.is_symlink():
                continue
            safe_dirs.append(d)
        dirnames[:] = safe_dirs

        for fname in sorted(filenames):
            fpath = current / fname
            if fpath.is_symlink():
                continue
            rel = fpath.relative_to(root).as_posix()
            ext = fpath.suffix.lower()
            if ext in BINARY_EXTS or is_sensitive_path(rel):
                continue
            try:
                st = fpath.stat()
            except OSError:
                continue
            if st.st_size > max_file_bytes:
                continue
            try:
                raw = fpath.read_bytes()
            except OSError:
                continue
            if b"\x00" in raw[:2048]:
                continue
            sha = hashlib.sha256(raw).hexdigest()
            lines = raw.count(b"\n") + (1 if raw and not raw.endswith(b"\n") else 0)
            manifest.append(
                {
                    "path": rel,
                    "sha256": sha,
                    "size": st.st_size,
                    "mtime_ns": st.st_mtime_ns,
                    "ext": ext,
                    "line_count": lines,
                }
            )
            if len(manifest) >= max_files:
                break
        if len(manifest) >= max_files:
            break

    manifest_map = {item["path"]: item["sha256"] for item in manifest}
    known = known_hashes or {}
    changed_paths = [p for p, sha in manifest_map.items() if known.get(p) != sha]
    unchanged_paths = [p for p, sha in manifest_map.items() if known.get(p) == sha]
    removed_paths = [p for p in known if p not in manifest_map]

    record_file_audit(
        operation="scan_manifest",
        root_path=str(root),
        target_path=".",
        allowed=True,
        detail=f"total={len(manifest)} changed={len(changed_paths)}",
    )
    return {
        "root": str(root),
        "manifest": manifest,
        "changed_paths": changed_paths,
        "unchanged_paths": unchanged_paths,
        "removed_paths": removed_paths,
        "total_files": len(manifest),
    }


def read_files_batch(
    sandbox: PathSandbox,
    root_path: str,
    paths: list[str],
    *,
    max_total_bytes: int = 2_000_000,
) -> dict[str, Any]:
    """Reads a batch of non-sensitive files from the local workspace for incremental upload."""
    files_out: list[dict[str, Any]] = []
    skipped: list[str] = []
    total_bytes = 0

    for rel in paths:
        try:
            target = sandbox.resolve_in_workspace(root_path, rel)
            if not target.exists() or not target.is_file():
                skipped.append(rel)
                continue
            raw = target.read_bytes()
            if b"\x00" in raw[:2048]:
                skipped.append(rel)
                continue
            if total_bytes + len(raw) > max_total_bytes and files_out:
                skipped.append(rel)
                continue
            total_bytes += len(raw)
            files_out.append(
                {
                    "path": rel.replace("\\", "/"),
                    "sha256": hashlib.sha256(raw).hexdigest(),
                    "content": raw.decode("utf-8", errors="replace"),
                }
            )
        except Exception:
            skipped.append(rel)

    record_file_audit(
        operation="read_files_batch",
        root_path=root_path,
        target_path=f"{len(files_out)} file(s)",
        allowed=True,
        detail=f"bytes={total_bytes} skipped={len(skipped)}",
    )
    return {
        "files": files_out,
        "skipped": skipped,
        "total_bytes": total_bytes,
    }
