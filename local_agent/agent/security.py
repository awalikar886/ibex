from __future__ import annotations

from pathlib import Path


class SandboxViolationError(PermissionError):
    """Raised when a path escapes an authorized workspace folder."""


_SENSITIVE_NAMES = {".env", "id_rsa", "id_ed25519", ".npmrc", ".pypirc"}
_ALLOWED_ENV_TEMPLATES = {".env.example", ".env.sample", ".env.template"}
_SENSITIVE_EXTS = {".pem", ".key", ".p12", ".pfx"}


def is_sensitive_path(relative_path: str) -> bool:
    name = Path(relative_path).name.lower()
    if name in _ALLOWED_ENV_TEMPLATES:
        return False
    for marker in _SENSITIVE_NAMES:
        if name == marker or name.startswith(f"{marker}."):
            return True
    return Path(name).suffix.lower() in _SENSITIVE_EXTS


class PathSandbox:
    def __init__(self, authorized_folders: list[str]) -> None:
        self.roots: list[Path] = [
            Path(folder).expanduser().resolve() for folder in authorized_folders if folder.strip()
        ]

    def verify_workspace_root(self, root_path: str) -> Path:
        if not self.roots:
            raise SandboxViolationError("No authorized folders configured on this Windows Local Agent.")
        resolved_root = Path(root_path).expanduser().resolve()
        if not any(
            resolved_root == allowed or resolved_root.is_relative_to(allowed)
            for allowed in self.roots
        ):
            raise SandboxViolationError(
                f"Workspace root '{resolved_root}' is not within authorized folders."
            )
        if not resolved_root.exists() or not resolved_root.is_dir():
            raise FileNotFoundError(f"Workspace directory does not exist: {resolved_root}")
        return resolved_root

    def resolve_in_workspace(
        self,
        root_path: str,
        relative_or_subpath: str = "",
        *,
        allow_sensitive: bool = False,
    ) -> Path:
        root = self.verify_workspace_root(root_path)
        clean = (relative_or_subpath or "").strip()
        if not clean or clean in (".", "./", ".\\"):
            return root
        candidate = Path(clean)
        resolved = (
            candidate.resolve()
            if candidate.is_absolute()
            else (root / candidate).resolve()
        )
        if resolved != root and not resolved.is_relative_to(root):
            raise SandboxViolationError(
                f"Path '{relative_or_subpath}' escapes workspace root '{root}'."
            )
        # Never allow mutating internal .git metadata directly via file tools
        try:
            rel_path = resolved.relative_to(root)
            rel_parts = rel_path.parts
            if rel_parts and rel_parts[0] == ".git":
                raise SandboxViolationError("Direct access to .git internal metadata is blocked.")
        except ValueError:
            raise SandboxViolationError(f"Path '{relative_or_subpath}' escapes workspace root.")
        if not allow_sensitive and rel_parts and is_sensitive_path(rel_path.as_posix()):
            raise SandboxViolationError(
                f"Access to sensitive credential file '{rel_path.as_posix()}' is blocked."
            )
        return resolved
