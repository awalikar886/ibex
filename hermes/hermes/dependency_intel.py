from __future__ import annotations

from dataclasses import dataclass, field
import json
from pathlib import Path
import re
import subprocess
from typing import Any

try:
    import tomllib  # Python 3.11+
except ImportError:  # pragma: no cover
    tomllib = None  # type: ignore[assignment]


@dataclass
class DependencyFinding:
    finding_id: str
    ecosystem: str  # python | node
    package: str
    category: str  # duplicate | unpinned | floating_version | vulnerability_advisory | version_conflict
    severity: str  # low | medium | high
    manifest_file: str
    detail: str
    recommended_action: str
    requires_approval: bool = True

    def to_dict(self) -> dict[str, Any]:
        return {
            "finding_id": self.finding_id,
            "ecosystem": self.ecosystem,
            "package": self.package,
            "category": self.category,
            "severity": self.severity,
            "manifest_file": self.manifest_file,
            "detail": self.detail,
            "recommended_action": self.recommended_action,
            "requires_approval": self.requires_approval,
        }


@dataclass
class DependencyReport:
    manifests_scanned: list[str] = field(default_factory=list)
    total_packages: int = 0
    findings: list[DependencyFinding] = field(default_factory=list)
    auto_upgrade_blocked: bool = True
    summary: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "manifests_scanned": list(self.manifests_scanned),
            "total_packages": self.total_packages,
            "finding_count": len(self.findings),
            "findings": [f.to_dict() for f in self.findings],
            "auto_upgrade_blocked": self.auto_upgrade_blocked,
            "summary": self.summary,
        }


_REQ_LINE_RE = re.compile(r"^([A-Za-z0-9_.\-]+)(?:\[[^\]]+\])?\s*(.*)$")


def _parse_requirements(path: Path, rel: str) -> tuple[int, list[DependencyFinding]]:
    findings: list[DependencyFinding] = []
    seen: dict[str, list[str]] = {}
    count = 0
    for raw_line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw_line.split("#", 1)[0].strip()
        if not line or line.startswith(("-r", "--", "-e", "git+")):
            continue
        m = _REQ_LINE_RE.match(line)
        if not m:
            continue
        pkg = m.group(1).lower()
        spec = m.group(2).strip()
        count += 1
        seen.setdefault(pkg, []).append(spec or "<unpinned>")
        if not spec:
            findings.append(
                DependencyFinding(
                    finding_id=f"unpinned:py:{rel}:{pkg}",
                    ecosystem="python",
                    package=pkg,
                    category="unpinned",
                    severity="low",
                    manifest_file=rel,
                    detail=f"Python package `{pkg}` has no version pin in `{rel}`.",
                    recommended_action=f"Pin `{pkg}` to a tested compatible version range (requires approval before modifying production deps).",
                )
            )
    for pkg, specs in seen.items():
        if len(specs) > 1:
            findings.append(
                DependencyFinding(
                    finding_id=f"dup:py:{rel}:{pkg}",
                    ecosystem="python",
                    package=pkg,
                    category="duplicate",
                    severity="high" if len(set(specs)) > 1 else "medium",
                    manifest_file=rel,
                    detail=f"Duplicate dependency `{pkg}` declared multiple times in `{rel}`: {', '.join(specs)}.",
                    recommended_action=f"Consolidate `{pkg}` to a single canonical specifier and re-run regression tests.",
                )
            )
    return count, findings


def _parse_package_json(path: Path, rel: str) -> tuple[int, list[DependencyFinding]]:
    findings: list[DependencyFinding] = []
    try:
        data = json.loads(path.read_text(encoding="utf-8", errors="replace"))
    except json.JSONDecodeError:
        return 0, findings
    deps = data.get("dependencies", {}) or {}
    dev_deps = data.get("devDependencies", {}) or {}
    overlap = set(deps.keys()) & set(dev_deps.keys())
    for pkg in sorted(overlap):
        findings.append(
            DependencyFinding(
                finding_id=f"dup:npm:{rel}:{pkg}",
                ecosystem="node",
                package=pkg,
                category="duplicate",
                severity="medium",
                manifest_file=rel,
                detail=f"Package `{pkg}` appears in both `dependencies` ({deps[pkg]}) and `devDependencies` ({dev_deps[pkg]}) in `{rel}`.",
                recommended_action=f"Keep `{pkg}` in only one dependency section.",
            )
        )
    all_items = list(deps.items()) + list(dev_deps.items())
    for pkg, ver in all_items:
        v = str(ver).strip()
        if v in ("*", "latest", "next"):
            findings.append(
                DependencyFinding(
                    finding_id=f"floating:npm:{rel}:{pkg}",
                    ecosystem="node",
                    package=pkg,
                    category="floating_version",
                    severity="medium",
                    manifest_file=rel,
                    detail=f"Floating version `{v}` on `{pkg}` in `{rel}` risks non-reproducible builds.",
                    recommended_action=f"Pin `{pkg}` to an explicit semver range (approval required).",
                )
            )
    return len(all_items), findings


def analyze_dependencies(workspace_root: Path | str, *, run_npm_audit: bool = False) -> DependencyReport:
    """Audits Python & Node manifests cleanly; never auto-upgrades production dependencies."""
    root = Path(workspace_root)
    manifests: list[str] = []
    findings: list[DependencyFinding] = []
    total_pkgs = 0

    for req_path in sorted(root.glob("**/requirements*.txt")):
        if any(part in (".venv", "node_modules", ".git") for part in req_path.parts):
            continue
        rel = req_path.relative_to(root).as_posix()
        manifests.append(rel)
        c, f = _parse_requirements(req_path, rel)
        total_pkgs += c
        findings.extend(f)

    if tomllib is not None:
        for pyproj in sorted(root.glob("**/pyproject.toml")):
            if any(part in (".venv", "node_modules", ".git") for part in pyproj.parts):
                continue
            rel = pyproj.relative_to(root).as_posix()
            manifests.append(rel)
            try:
                parsed = tomllib.loads(pyproj.read_text(encoding="utf-8", errors="replace"))
                deps = parsed.get("project", {}).get("dependencies", []) or []
                total_pkgs += len(deps)
            except Exception:
                pass

    for pkg_json in sorted(root.glob("**/package.json")):
        if any(part in (".venv", "node_modules", ".git", ".next") for part in pkg_json.parts):
            continue
        rel = pkg_json.relative_to(root).as_posix()
        manifests.append(rel)
        c, f = _parse_package_json(pkg_json, rel)
        total_pkgs += c
        findings.extend(f)
        if run_npm_audit and (pkg_json.parent / "package-lock.json").is_file():
            try:
                proc = subprocess.run(
                    ["npm", "audit", "--json"],
                    cwd=str(pkg_json.parent),
                    capture_output=True,
                    text=True,
                    timeout=15,
                    check=False,
                )
                audit_data = json.loads(proc.stdout or "{}")
                for vuln_pkg, meta in (audit_data.get("vulnerabilities") or {}).items():
                    sev = str(meta.get("severity") or "medium")
                    findings.append(
                        DependencyFinding(
                            finding_id=f"vuln:npm:{rel}:{vuln_pkg}",
                            ecosystem="node",
                            package=vuln_pkg,
                            category="vulnerability_advisory",
                            severity="high" if sev in ("high", "critical") else "medium",
                            manifest_file=rel,
                            detail=f"npm audit flagged `{vuln_pkg}` ({sev}) in `{rel}`.",
                            recommended_action="Prepare reviewed upgrade patch (requires user approval).",
                        )
                    )
            except Exception:
                pass

    summary = (
        f"Scanned {len(manifests)} manifest(s) ({total_pkgs} declared packages): "
        f"found {len(findings)} dependency finding(s). Auto-upgrades remain blocked without approval."
    )
    return DependencyReport(
        manifests_scanned=manifests,
        total_packages=total_pkgs,
        findings=findings[:60],
        auto_upgrade_blocked=True,
        summary=summary,
    )
