"""AI Secure Code Review Gate, Autonomous Defensive Remediation Planner, and Tamper-Evident Forensics."""

from __future__ import annotations

import hashlib
import json
from typing import Any

from hermes.security.sast_engine import sast_scanner

_INCIDENT_STAGE_TRANSITIONS: dict[str, set[str]] = {
    "detected": {"investigating", "contained", "closed"},
    "investigating": {"contained", "eradicated", "closed"},
    "contained": {"eradicated", "recovered"},
    "eradicated": {"recovered", "closed"},
    "recovered": {"closed"},
    "closed": set(),
}


def review_code_changes(
    files_content: dict[str, str],
    *,
    block_on_critical: bool = True,
) -> dict[str, Any]:
    """Security review pipeline for AI-generated code diffs & staged patches prior to apply."""
    all_findings: list[dict[str, Any]] = []
    for path, content in (files_content or {}).items():
        if not path or content is None:
            continue
        for f in sast_scanner.scan_text(path, content):
            all_findings.append(f.to_dict())

    critical = [f for f in all_findings if f["severity"] == "critical"]
    high = [f for f in all_findings if f["severity"] == "high"]
    blocked = bool(block_on_critical and critical)
    requires_approval = bool(critical or high)

    return {
        "passed": not blocked,
        "blocked": blocked,
        "requires_approval": requires_approval,
        "finding_count": len(all_findings),
        "critical_count": len(critical),
        "high_count": len(high),
        "findings": all_findings,
        "summary": (
            f"Security review found {len(critical)} critical and {len(high)} high-severity issue(s)."
            if all_findings
            else "Pre-apply security review passed cleanly with zero SAST/secret findings."
        ),
    }


def build_defensive_remediation_proposal(finding: dict[str, Any]) -> dict[str, Any]:
    """Generates a deterministic, approval-gated defensive remediation proposal + verification & rollback steps."""
    rule_id = str(finding.get("rule_id") or "")
    file_path = str(finding.get("file_path") or "")
    category = str(finding.get("category") or "")
    excerpt = str(finding.get("code_excerpt") or "")

    proposed_diff = f"# Target: {file_path} (L{finding.get('line_number', 1)})\n- {excerpt}\n+ # {finding.get('remediation')}"
    requires_approval = str(finding.get("severity") or "medium").lower() in ("critical", "high") or category in (
        "secret_exposure",
        "infrastructure_misconfiguration",
        "known_cve",
    )

    if rule_id == "PY-005":
        proposed_diff = f"- {excerpt}\n+ {excerpt.replace('yaml.load(', 'yaml.safe_load(')}"
    elif rule_id == "PY-003":
        proposed_diff = f"- {excerpt}\n+ {excerpt.replace('shell=True', 'shell=False')}"
    elif rule_id == "PY-007":
        proposed_diff = f"- {excerpt}\n+ {excerpt.replace('hashlib.md5', 'hashlib.sha256').replace('hashlib.sha1', 'hashlib.sha256')}"

    return {
        "finding_key": finding.get("finding_key"),
        "rule_id": rule_id,
        "affected_file": file_path,
        "root_cause": finding.get("description") or finding.get("title"),
        "severity": finding.get("severity", "medium"),
        "before_excerpt": excerpt,
        "proposed_patch_preview": proposed_diff,
        "verification_steps": [
            "Re-run SAST & Secret scan on modified file to confirm finding elimination",
            "Run targeted unit/regression tests covering modified module",
        ],
        "rollback_plan": f"Revert `{file_path}` to pre-remediation SHA-256 snapshot via StagedPatchSet rollback if tests fail.",
        "requires_approval": requires_approval,
        "status": "awaiting_approval" if requires_approval else "ready_to_apply",
    }


def can_transition_incident_stage(current_stage: str, next_stage: str) -> bool:
    return next_stage in _INCIDENT_STAGE_TRANSITIONS.get(current_stage, set())


def compute_tamper_evident_entry_hash(
    *,
    prev_hash: str,
    event_type: str,
    user_id: str,
    workspace_id: str | None,
    tool_name: str | None,
    target: str | None,
    allowed: bool,
    created_at_iso: str,
) -> str:
    """Computes chained SHA-256 digest over forensic event fields without logging secrets."""
    canonical = json.dumps(
        {
            "prev_hash": prev_hash,
            "event_type": event_type,
            "user_id": user_id,
            "workspace_id": workspace_id or "",
            "tool_name": tool_name or "",
            "target": target or "",
            "allowed": allowed,
            "created_at": created_at_iso,
        },
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def verify_forensic_hash_chain(entries: list[dict[str, Any]]) -> dict[str, Any]:
    """Verifies an ordered list of tamper-evident audit entries."""
    prev = "GENESIS"
    for idx, entry in enumerate(entries):
        expected = compute_tamper_evident_entry_hash(
            prev_hash=prev,
            event_type=str(entry.get("event_type") or ""),
            user_id=str(entry.get("user_id") or ""),
            workspace_id=entry.get("workspace_id"),
            tool_name=entry.get("tool_name"),
            target=entry.get("target"),
            allowed=bool(entry.get("allowed", True)),
            created_at_iso=str(entry.get("created_at") or ""),
        )
        recorded = str(entry.get("entry_hash") or "")
        if recorded and recorded != expected:
            return {"intact": False, "broken_index": idx, "expected_hash": expected, "recorded_hash": recorded}
        prev = recorded or expected
    return {"intact": True, "verified_count": len(entries), "head_hash": prev}
