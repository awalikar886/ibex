"""Supply Chain Security, CVE Correlation, Install Script Audit, and CycloneDX-style SBOM Engine."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
import re
from typing import Any

from hermes.dependency_intel import analyze_dependencies
from hermes.security.knowledge_base import CURATED_CVE_ADVISORIES
from hermes.security.risk_scoring import score_security_finding

_VERSION_NUM_RE = re.compile(r"(\d+)(?:\.(\d+))?(?:\.(\d+))?")
_RISKY_INSTALL_SCRIPT_RE = re.compile(
    r"(?:curl\s+|wget\s+|powershell\s+|iex\b|invoke-webrequest|bash\s+-c|sh\s+-c|nc\s+-e|base64\s+-d)",
    re.I,
)
_COPYLEFT_LICENSES = ("gpl", "agpl", "sspl")


def _parse_semver_tuple(raw: str) -> tuple[int, int, int] | None:
    m = _VERSION_NUM_RE.search(raw or "")
    if not m:
        return None
    return (int(m.group(1)), int(m.group(2) or 0), int(m.group(3) or 0))


def _version_lt(found: str, threshold: str) -> bool:
    a = _parse_semver_tuple(found)
    b = _parse_semver_tuple(threshold)
    if a is None or b is None:
        return False
    return a < b


def _collect_packages(root_path: Path) -> tuple[list[dict[str, str]], list[dict[str, Any]], dict[str, bool]]:
    packages: list[dict[str, str]] = []
    findings: list[dict[str, Any]] = []
    lockfiles = {
        "package-lock.json": (root_path / "package-lock.json").is_file() or (root_path / "frontend" / "package-lock.json").is_file(),
        "pnpm-lock.yaml": (root_path / "pnpm-lock.yaml").is_file() or (root_path / "frontend" / "pnpm-lock.yaml").is_file(),
        "requirements_pinned": False,
    }

    for pkg_json in root_path.rglob("package.json"):
        if "node_modules" in pkg_json.parts or ".next" in pkg_json.parts:
            continue
        rel = pkg_json.relative_to(root_path).as_posix()
        try:
            data = json.loads(pkg_json.read_text(encoding="utf-8", errors="replace"))
        except Exception:
            continue

        # 1. Suspicious lifecycle install scripts check
        scripts = data.get("scripts") or {}
        if isinstance(scripts, dict):
            for sname in ("preinstall", "install", "postinstall", "prepare"):
                cmd = str(scripts.get(sname) or "")
                if cmd and _RISKY_INSTALL_SCRIPT_RE.search(cmd):
                    bd = score_security_finding(severity="critical", exploitability=0.9, exposure="ci_infra")
                    findings.append(
                        {
                            "finding_key": hashlib.sha256(f"SCA-SCRIPT:{rel}:{sname}".encode("utf-8")).hexdigest()[:24],
                            "engine": "sca",
                            "rule_id": "SCA-SCRIPT-001",
                            "category": "suspicious_install_script",
                            "severity": "critical",
                            "risk_score": bd.risk_score,
                            "cwe_id": "CWE-506",
                            "owasp_ref": "A08:2021",
                            "file_path": rel,
                            "line_number": 1,
                            "title": f"Suspicious npm `{sname}` lifecycle command",
                            "description": f"Script `{sname}` executes potentially dangerous download/shell command: `{cmd[:120]}`.",
                            "remediation": "Inspect and remove remote shell execution hooks or execute with `--ignore-scripts` and explicit approval.",
                            "requires_approval": True,
                        }
                    )

        # 2. License compliance hint
        lic = str(data.get("license") or "")
        if any(cl in lic.lower() for cl in _COPYLEFT_LICENSES):
            bd = score_security_finding(severity="low", exploitability=0.4, exposure="workspace_code")
            findings.append(
                {
                    "finding_key": hashlib.sha256(f"SCA-LIC:{rel}:{lic}".encode("utf-8")).hexdigest()[:24],
                    "engine": "sca",
                    "rule_id": "SCA-LIC-001",
                    "category": "license_compliance",
                    "severity": "low",
                    "risk_score": bd.risk_score,
                    "cwe_id": "CWE-1104",
                    "owasp_ref": "A06:2021",
                    "file_path": rel,
                    "line_number": 1,
                    "title": f"Copyleft license `{lic}` detected",
                    "description": f"Manifest declares `{lic}`, which may impose distribution obligations.",
                    "remediation": "Verify legal/license compatibility with organization policy.",
                    "requires_approval": False,
                }
            )

        for dep_key in ("dependencies", "devDependencies"):
            deps = data.get(dep_key) or {}
            if isinstance(deps, dict):
                for name, spec in deps.items():
                    packages.append(
                        {
                            "ecosystem": "npm",
                            "name": str(name).lower(),
                            "version": str(spec),
                            "manifest": rel,
                            "scope": dep_key,
                        }
                    )

    for req_file in root_path.rglob("requirements*.txt"):
        if ".venv" in req_file.parts or "venv" in req_file.parts:
            continue
        rel = req_file.relative_to(root_path).as_posix()
        for raw_ln in req_file.read_text(encoding="utf-8", errors="replace").splitlines():
            ln = raw_ln.split("#", 1)[0].strip()
            if not ln or ln.startswith(("-", "git+")):
                continue
            m = re.match(r"^([A-Za-z0-9_.\-]+)(?:\[[^\]]+\])?\s*(.*)$", ln)
            if m:
                pkg = m.group(1).lower()
                ver = m.group(2).strip() or "unpinned"
                if "==" in ver:
                    lockfiles["requirements_pinned"] = True
                packages.append(
                    {
                        "ecosystem": "pypi",
                        "name": pkg,
                        "version": ver,
                        "manifest": rel,
                        "scope": "runtime",
                    }
                )

    return packages, findings, lockfiles


def run_supply_chain_audit(root_path: Path) -> dict[str, Any]:
    """Combines base dependency health, curated CVE advisories, install scripts, lockfiles, and SBOM output."""
    base_report = analyze_dependencies(root_path).to_dict()
    packages, extra_findings, lockfiles = _collect_packages(root_path)

    # Correlate offline CVE advisories
    cve_findings: list[dict[str, Any]] = []
    for pkg in packages:
        advisories = CURATED_CVE_ADVISORIES.get(pkg["name"]) or []
        for adv in advisories:
            if _version_lt(pkg["version"], adv["affected_below"]):
                bd = score_security_finding(severity=adv["severity"], exploitability=0.86, exposure="workspace_code")
                cve_findings.append(
                    {
                        "finding_key": hashlib.sha256(f"{adv['cve_id']}:{pkg['manifest']}:{pkg['name']}".encode("utf-8")).hexdigest()[:24],
                        "engine": "sca",
                        "rule_id": adv["cve_id"],
                        "cve_id": adv["cve_id"],
                        "cwe_id": adv["cwe_id"],
                        "owasp_ref": "A06:2021",
                        "category": "known_cve",
                        "severity": adv["severity"],
                        "risk_score": bd.risk_score,
                        "file_path": pkg["manifest"],
                        "line_number": 1,
                        "title": f"{pkg['name']} {pkg['version']} matches {adv['cve_id']}",
                        "description": adv["summary"],
                        "remediation": f"Upgrade `{pkg['name']}` to `{adv['fixed_in']}` after running compatibility tests (requires approval).",
                        "requires_approval": True,
                        "package": pkg["name"],
                        "fixed_in": adv["fixed_in"],
                    }
                )

    # Surface base dependency findings cleanly with normalized structure
    converted_base: list[dict[str, Any]] = []
    for bf in base_report.get("findings") or []:
        bd = score_security_finding(severity=str(bf.get("severity") or "low"), exploitability=0.55)
        converted_base.append(
            {
                "finding_key": hashlib.sha256(str(bf["finding_id"]).encode("utf-8")).hexdigest()[:24],
                "engine": "sca",
                "rule_id": str(bf["finding_id"]),
                "category": bf.get("category", "dependency_hygiene"),
                "severity": bf.get("severity", "low"),
                "risk_score": bd.risk_score,
                "cwe_id": "CWE-1104",
                "owasp_ref": "A06:2021",
                "file_path": bf.get("manifest_file", ""),
                "line_number": 1,
                "title": f"{bf.get('package')}: {bf.get('category')}",
                "description": bf.get("detail", ""),
                "remediation": bf.get("recommended_action", ""),
                "requires_approval": bool(bf.get("requires_approval", True)),
            }
        )

    combined = sorted(
        [*cve_findings, *extra_findings, *converted_base],
        key=lambda x: (-float(x["risk_score"]), str(x["file_path"])),
    )

    sbom = {
        "bomFormat": "CycloneDX-Lite",
        "specVersion": "1.5",
        "componentCount": len(packages),
        "components": [
            {
                "type": "library",
                "name": p["name"],
                "version": p["version"],
                "purl": f"pkg:{p['ecosystem']}/{p['name']}@{p['version']}",
                "manifest": p["manifest"],
            }
            for p in packages[:250]
        ],
    }
    return {
        "manifests_scanned": base_report.get("manifests_scanned", []),
        "total_packages": len(packages),
        "lockfiles": lockfiles,
        "cve_count": len(cve_findings),
        "findings": combined,
        "sbom": sbom,
        "auto_upgrade_blocked": True,
    }
