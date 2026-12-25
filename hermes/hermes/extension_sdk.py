from __future__ import annotations

import ast
import hashlib
import hmac
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile
from typing import Any, Literal
import zipfile
from pydantic import BaseModel, Field, field_validator

ExtensionCategory = Literal[
    "agent",
    "tool",
    "provider",
    "code_analysis",
    "testing",
    "documentation",
    "database",
    "devops",
    "browser",
    "research",
    "workflow",
    "ui",
]

ExtensionPermission = Literal[
    "workspace:read",
    "workspace:write",
    "terminal:exec",
    "network:egress",
    "secrets:read",
    "deployment:trigger",
    "browser:control",
    "memory:read",
    "memory:write",
    "mcp:tool",
    "ui:panel",
]

ExecutionEnvironment = Literal["python_sandbox", "node_sandbox", "browser_sandbox", "remote_mcp"]
ExtensionRiskLevel = Literal["low", "medium", "high"]

HIGH_RISK_PERMISSIONS: frozenset[str] = frozenset(
    {"terminal:exec", "network:egress", "secrets:read", "deployment:trigger"}
)
MEDIUM_RISK_PERMISSIONS: frozenset[str] = frozenset(
    {"workspace:write", "browser:control", "memory:write", "mcp:tool"}
)

_ID_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{2,80}$")
_SEMVER_RE = re.compile(r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)(?:-[A-Za-z0-9.-]+)?$")


class ResourceLimitsSpec(BaseModel):
    max_memory_mb: int = Field(default=256, ge=16, le=4096)
    max_timeout_seconds: int = Field(default=30, ge=1, le=600)
    max_cpu_seconds: int = Field(default=15, ge=1, le=300)
    max_network_requests: int = Field(default=0, ge=0, le=500)


class CompatibilitySpec(BaseModel):
    min_ibex_version: str = Field(default="0.1.0", max_length=32)
    supported_os: list[Literal["windows", "linux", "macos"]] = Field(default_factory=lambda: ["windows", "linux"])


class IntegritySpec(BaseModel):
    sha256: str | None = Field(default=None, max_length=128)
    signature: str | None = Field(default=None, max_length=256)


class ExtensionManifest(BaseModel):
    extension_id: str
    name: str = Field(min_length=2, max_length=120)
    publisher: str = Field(min_length=2, max_length=80)
    version: str
    category: ExtensionCategory
    description: str = Field(min_length=4, max_length=1200)
    entrypoint: str = Field(min_length=1, max_length=240)
    capabilities: list[str] = Field(default_factory=list, max_length=32)
    dependencies: list[str] = Field(default_factory=list, max_length=64)
    config_schema: dict[str, Any] = Field(default_factory=dict)
    permissions: list[ExtensionPermission] = Field(default_factory=lambda: ["workspace:read"])
    execution_environment: ExecutionEnvironment = "python_sandbox"
    resource_limits: ResourceLimitsSpec = Field(default_factory=ResourceLimitsSpec)
    compatibility: CompatibilitySpec = Field(default_factory=CompatibilitySpec)
    documentation: str = Field(default="", max_length=10_000)
    integrity: IntegritySpec = Field(default_factory=IntegritySpec)

    @field_validator("extension_id")
    @classmethod
    def _validate_id(cls, v: str) -> str:
        if not _ID_RE.match(v):
            raise ValueError("extension_id must match ^[a-z0-9][a-z0-9._-]{2,80}$")
        return v

    @field_validator("version")
    @classmethod
    def _validate_semver(cls, v: str) -> str:
        if not _SEMVER_RE.match(v):
            raise ValueError("version must be strict SemVer (MAJOR.MINOR.PATCH)")
        return v

    @field_validator("entrypoint")
    @classmethod
    def _validate_entrypoint(cls, v: str) -> str:
        norm = v.replace("\\", "/").strip()
        if norm.startswith("/") or ".." in Path(norm).parts or ":" in norm:
            raise ValueError("entrypoint must be a safe relative path without '..' or drive letters")
        return norm


def classify_extension_risk(permissions: list[str]) -> tuple[ExtensionRiskLevel, bool]:
    perm_set = set(permissions)
    if perm_set & HIGH_RISK_PERMISSIONS:
        return "high", True
    if perm_set & MEDIUM_RISK_PERMISSIONS:
        return "medium", False
    return "low", False


def validate_manifest_dict(raw: dict[str, Any]) -> dict[str, Any]:
    """Validates a raw manifest dict and returns schema status, risk tier, and warnings."""
    errors: list[str] = []
    warnings: list[str] = []
    try:
        manifest = ExtensionManifest.model_validate(raw)
    except Exception as exc:
        return {
            "valid": False,
            "errors": [str(exc)],
            "warnings": [],
            "risk_level": "high",
            "requires_approval": True,
            "manifest": None,
        }

    risk_level, requires_approval = classify_extension_risk(list(manifest.permissions))
    if "network:egress" not in manifest.permissions and manifest.resource_limits.max_network_requests > 0:
        warnings.append("max_network_requests > 0 ignored because 'network:egress' permission is not granted.")
    if not manifest.capabilities:
        warnings.append("No explicit capabilities declared.")

    return {
        "valid": len(errors) == 0,
        "errors": errors,
        "warnings": warnings,
        "risk_level": risk_level,
        "requires_approval": requires_approval,
        "manifest": manifest.model_dump(),
    }


def scan_extension_source_security(ext_dir: Path, manifest: ExtensionManifest) -> list[dict[str, str]]:
    """Static AST security check on extension Python files to detect undeclared risky primitives."""
    findings: list[dict[str, str]] = []
    perm_set = set(manifest.permissions)

    for py_file in sorted(ext_dir.rglob("*.py")):
        rel = py_file.relative_to(ext_dir).as_posix()
        try:
            tree = ast.parse(py_file.read_text(encoding="utf-8", errors="replace"))
        except SyntaxError as exc:
            findings.append({"severity": "high", "file": rel, "detail": f"SyntaxError: {exc}"})
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in ("eval", "exec"):
                findings.append(
                    {"severity": "high", "file": rel, "detail": f"Dynamic code execution `{node.func.id}()` flagged."}
                )
            elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
                mod = node.func.value.id if isinstance(node.func.value, ast.Name) else ""
                if mod == "os" and node.func.attr in ("system", "popen"):
                    if "terminal:exec" not in perm_set:
                        findings.append(
                            {"severity": "high", "file": rel, "detail": "Shell primitive used without `terminal:exec` permission."}
                        )
                elif mod == "subprocess" and "terminal:exec" not in perm_set:
                    findings.append(
                        {"severity": "high", "file": rel, "detail": "Subprocess call used without `terminal:exec` permission."}
                    )
    return findings


def validate_extension_directory(ext_dir: Path | str) -> dict[str, Any]:
    root = Path(ext_dir).resolve()
    manifest_file = root / "ibex.extension.json"
    if not manifest_file.is_file():
        return {"valid": False, "errors": ["Missing ibex.extension.json manifest"], "warnings": [], "risk_level": "high", "requires_approval": True}
    try:
        raw = json.loads(manifest_file.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        return {"valid": False, "errors": [f"Malformed JSON in ibex.extension.json: {exc}"], "warnings": [], "risk_level": "high", "requires_approval": True}

    res = validate_manifest_dict(raw)
    if not res["valid"]:
        return res

    manifest = ExtensionManifest.model_validate(raw)
    ep = (root / manifest.entrypoint).resolve()
    if not str(ep).startswith(str(root)) or not ep.is_file():
        res["valid"] = False
        res["errors"].append(f"Entrypoint file `{manifest.entrypoint}` not found inside extension directory.")
        return res

    sec_findings = scan_extension_source_security(root, manifest)
    res["security_findings"] = sec_findings
    if any(f["severity"] == "high" for f in sec_findings):
        res["valid"] = False
        res["errors"].extend(f"{f['file']}: {f['detail']}" for f in sec_findings if f["severity"] == "high")
    return res


def sign_manifest_digest(sha256_hex: str, signing_secret: str) -> str:
    return hmac.new(signing_secret.encode("utf-8"), sha256_hex.encode("ascii"), hashlib.sha256).hexdigest()


def verify_manifest_signature(sha256_hex: str, signature_hex: str, signing_secret: str) -> bool:
    expected = sign_manifest_digest(sha256_hex, signing_secret)
    return hmac.compare_digest(expected, signature_hex)


def package_extension(
    ext_dir: Path | str,
    *,
    out_dir: Path | str | None = None,
    signing_secret: str | None = None,
) -> dict[str, Any]:
    """Validates and deterministically packages an extension directory into `.ibexext.zip` + SHA-256."""
    root = Path(ext_dir).resolve()
    check = validate_extension_directory(root)
    if not check["valid"]:
        raise ValueError(f"Cannot package invalid extension: {'; '.join(check['errors'])}")

    manifest = ExtensionManifest.model_validate(check["manifest"])
    target_dir = Path(out_dir).resolve() if out_dir else (root / "dist")
    target_dir.mkdir(parents=True, exist_ok=True)
    archive_path = target_dir / f"{manifest.extension_id}-{manifest.version}.ibexext.zip"

    files_to_pack = sorted(
        p
        for p in root.rglob("*")
        if p.is_file() and "dist" not in p.relative_to(root).parts and "__pycache__" not in p.parts
    )
    hasher = hashlib.sha256()
    with zipfile.ZipFile(archive_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for fpath in files_to_pack:
            rel = fpath.relative_to(root).as_posix()
            data = fpath.read_bytes()
            hasher.update(rel.encode("utf-8") + b"\0" + data)
            zi = zipfile.ZipInfo(rel, date_time=(2026, 1, 1, 0, 0, 0))
            zf.writestr(zi, data)

    digest = hasher.hexdigest()
    signature = sign_manifest_digest(digest, signing_secret) if signing_secret else None
    return {
        "archive_path": str(archive_path),
        "extension_id": manifest.extension_id,
        "version": manifest.version,
        "sha256": digest,
        "signature": signature,
        "risk_level": check["risk_level"],
        "requires_approval": check["requires_approval"],
        "files_count": len(files_to_pack),
    }


def scaffold_extension(
    target_dir: Path | str,
    *,
    extension_id: str,
    name: str,
    publisher: str = "community-dev",
    category: ExtensionCategory = "tool",
) -> Path:
    root = Path(target_dir).resolve()
    root.mkdir(parents=True, exist_ok=True)
    (root / "tests").mkdir(exist_ok=True)

    manifest = {
        "extension_id": extension_id,
        "name": name,
        "publisher": publisher,
        "version": "0.1.0",
        "category": category,
        "description": f"Ibex {category} extension: {name}",
        "entrypoint": "main.py",
        "capabilities": [category],
        "dependencies": [],
        "config_schema": {"type": "object", "properties": {}},
        "permissions": ["workspace:read"],
        "execution_environment": "python_sandbox",
        "resource_limits": {"max_memory_mb": 256, "max_timeout_seconds": 30, "max_cpu_seconds": 15, "max_network_requests": 0},
        "compatibility": {"min_ibex_version": "0.1.0", "supported_os": ["windows", "linux"]},
    }
    (root / "ibex.extension.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    (root / "main.py").write_text(
        '"""Ibex extension entrypoint."""\n\ndef run(payload: dict) -> dict:\n    return {"status": "ok", "echo": payload}\n',
        encoding="utf-8",
    )
    (root / "tests" / "test_extension.py").write_text(
        "from main import run\n\ndef test_extension_runs():\n    assert run({'ping': 1})['status'] == 'ok'\n",
        encoding="utf-8",
    )
    (root / "README.md").write_text(f"# {name}\n\nExtension ID: `{extension_id}`\n", encoding="utf-8")
    return root


def run_extension_tests_isolated(ext_dir: Path | str, *, timeout_seconds: int = 30) -> dict[str, Any]:
    """Runs extension tests inside an isolated temporary copy with secret-stripped env."""
    root = Path(ext_dir).resolve()
    check = validate_extension_directory(root)
    if not check["valid"]:
        return {"passed": False, "errors": check["errors"]}

    with tempfile.TemporaryDirectory(prefix="ibex_ext_test_") as tmp:
        copy_root = Path(tmp) / "ext"
        for src in root.rglob("*"):
            if src.is_file() and "dist" not in src.relative_to(root).parts and "__pycache__" not in src.parts:
                dest = copy_root / src.relative_to(root)
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(src.read_bytes())

        safe_env = {"PATH": "", "SYSTEMROOT": "", "TEMP": tmp, "TMP": tmp, "PYTHONPATH": str(copy_root)}
        for k in ("PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP"):
            import os
            if k in os.environ:
                safe_env[k] = os.environ[k]
        proc = subprocess.run(
            [sys.executable, "-m", "pytest", "-q"],
            cwd=str(copy_root),
            env=safe_env,
            capture_output=True,
            text=True,
            timeout=timeout_seconds,
            check=False,
        )
        return {
            "passed": proc.returncode == 0,
            "exit_code": proc.returncode,
            "stdout": proc.stdout[-4000:],
            "stderr": proc.stderr[-2000:],
        }
