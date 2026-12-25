from __future__ import annotations

from collections import deque
from datetime import datetime, timezone
import logging
import os
from pathlib import Path
import re
from typing import Any

_audit_logger = logging.getLogger("ibex.local_agent.audit")
_FILE_AUDIT_RING: deque[dict[str, Any]] = deque(maxlen=500)


class SandboxViolationError(PermissionError):
    """Raised when a path escapes an authorized workspace folder or violates policy."""


_SENSITIVE_NAMES = {".env", "id_rsa", "id_ed25519", ".npmrc", ".pypirc", ".netrc"}
_ALLOWED_ENV_TEMPLATES = {".env.example", ".env.sample", ".env.template"}
_SENSITIVE_EXTS = {".pem", ".key", ".p12", ".pfx", ".jks"}
_WINDOWS_RESERVED_NAMES = re.compile(r"^(?:CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\.|$)", re.I)


def is_sensitive_path(relative_path: str) -> bool:
    name = Path(relative_path).name.lower()
    if name in _ALLOWED_ENV_TEMPLATES:
        return False
    for marker in _SENSITIVE_NAMES:
        if name == marker or name.startswith(f"{marker}."):
            return True
    return Path(name).suffix.lower() in _SENSITIVE_EXTS


def record_file_audit(
    *,
    operation: str,
    root_path: str,
    target_path: str,
    allowed: bool,
    detail: str = "",
) -> dict[str, Any]:
    entry = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "operation": operation,
        "root_path": root_path,
        "target_path": target_path,
        "allowed": allowed,
        "detail": detail[:240],
    }
    _FILE_AUDIT_RING.append(entry)
    level = logging.INFO if allowed else logging.WARNING
    _audit_logger.log(level, "fs_audit %s target=%s allowed=%s detail=%s", operation, target_path, allowed, detail[:120])
    return entry


def get_file_audit_log(limit: int = 100) -> list[dict[str, Any]]:
    items = list(_FILE_AUDIT_RING)
    return list(reversed(items[-limit:]))


def _is_reparse_or_symlink(path: Path) -> bool:
    if path.is_symlink():
        return True
    if os.name == "nt" and hasattr(path, "is_junction") and path.is_junction():
        return True
    return False


class PathSandbox:
    def __init__(
        self,
        authorized_folders: list[str],
        *,
        workspace_permissions: dict[str, str] | None = None,
    ) -> None:
        self.roots: list[Path] = [
            Path(folder).expanduser().resolve() for folder in authorized_folders if folder.strip()
        ]
        # Permission levels per workspace root: "read_only" | "read_write" (default)
        self.workspace_permissions: dict[str, str] = {
            str(Path(k).expanduser().resolve()): v
            for k, v in (workspace_permissions or {}).items()
        }

    def get_workspace_permission(self, root_path: str) -> str:
        resolved = str(Path(root_path).expanduser().resolve())
        return self.workspace_permissions.get(resolved, "read_write")

    def require_write_permission(self, root_path: str) -> None:
        if self.get_workspace_permission(root_path) == "read_only":
            raise SandboxViolationError(
                f"Workspace '{root_path}' is configured as read_only; write operations are blocked."
            )

    def verify_workspace_root(self, root_path: str) -> Path:
        if not self.roots:
            raise SandboxViolationError("No authorized folders configured on this Windows Local Agent.")
        resolved_root = Path(root_path).expanduser().resolve()
        if not any(
            resolved_root == allowed or resolved_root.is_relative_to(allowed)
            for allowed in self.roots
        ):
            record_file_audit(
                operation="verify_root",
                root_path=root_path,
                target_path=str(resolved_root),
                allowed=False,
                detail="Outside authorized folders",
            )
            raise SandboxViolationError(
                f"Workspace root '{resolved_root}' is not within authorized folders."
            )
        if not resolved_root.exists() or not resolved_root.is_dir():
            raise FileNotFoundError(f"Workspace directory does not exist: {resolved_root}")
        return resolved_root

    def _validate_component_chain(self, root: Path, rel_path: Path) -> None:
        cursor = root
        for part in rel_path.parts:
            if _WINDOWS_RESERVED_NAMES.match(part):
                raise SandboxViolationError(f"Reserved device filename blocked: '{part}'")
            if ":" in part:
                raise SandboxViolationError(f"NTFS alternate data stream / colon syntax blocked: '{part}'")
            cursor = cursor / part
            if cursor.exists() or _is_reparse_or_symlink(cursor):
                if _is_reparse_or_symlink(cursor):
                    resolved_link = cursor.resolve()
                    if resolved_link != root and not resolved_link.is_relative_to(root):
                        raise SandboxViolationError(
                            f"Symlink/junction '{cursor}' escapes workspace root '{root}'."
                        )

    def resolve_in_workspace(
        self,
        root_path: str,
        relative_or_subpath: str = "",
        *,
        allow_sensitive: bool = False,
        for_write: bool = False,
    ) -> Path:
        root = self.verify_workspace_root(root_path)
        if for_write:
            self.require_write_permission(str(root))

        clean = (relative_or_subpath or "").strip()
        if not clean or clean in (".", "./", ".\\"):
            return root
        if "\x00" in clean:
            raise SandboxViolationError("Null byte in path is blocked.")

        candidate = Path(clean)
        # Disallow drive-relative Windows ADS or explicit drive mismatch
        lexical = candidate if candidate.is_absolute() else (root / candidate)
        resolved = lexical.resolve()

        if resolved != root and not resolved.is_relative_to(root):
            record_file_audit(
                operation="resolve",
                root_path=str(root),
                target_path=clean,
                allowed=False,
                detail="Path escapes workspace root",
            )
            raise SandboxViolationError(
                f"Path '{relative_or_subpath}' escapes workspace root '{root}'."
            )

        try:
            rel_path = resolved.relative_to(root)
        except ValueError as exc:
            raise SandboxViolationError(f"Path '{relative_or_subpath}' escapes workspace root.") from exc

        rel_parts = rel_path.parts
        if rel_parts and rel_parts[0] == ".git":
            raise SandboxViolationError("Direct access to .git internal metadata is blocked.")

        # Also validate raw relative parts if non-absolute to catch symlinks before resolution
        if not candidate.is_absolute():
            raw_parts = Path(clean.replace("\\", "/")).parts
            probe = root
            for part in raw_parts:
                if part in ("", "."):
                    continue
                if part == "..":
                    probe = probe.parent
                    continue
                if _WINDOWS_RESERVED_NAMES.match(part) or ":" in part:
                    raise SandboxViolationError(f"Unsafe path segment blocked: '{part}'")
                probe = probe / part
                if _is_reparse_or_symlink(probe):
                    link_target = probe.resolve()
                    if link_target != root and not link_target.is_relative_to(root):
                        record_file_audit(
                            operation="resolve",
                            root_path=str(root),
                            target_path=clean,
                            allowed=False,
                            detail="Symlink/junction escape",
                        )
                        raise SandboxViolationError(
                            f"Symlink or Windows junction '{clean}' escapes workspace boundary."
                        )

        self._validate_component_chain(root, rel_path)

        if not allow_sensitive and rel_parts and is_sensitive_path(rel_path.as_posix()):
            record_file_audit(
                operation="resolve",
                root_path=str(root),
                target_path=rel_path.as_posix(),
                allowed=False,
                detail="Sensitive credential file access blocked",
            )
            raise SandboxViolationError(
                f"Access to sensitive credential file '{rel_path.as_posix()}' is blocked."
            )
        return resolved
