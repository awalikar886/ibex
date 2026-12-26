"""Phase 13 Security Operations Center, SAST/DAST/SCA, Agent Policy, Remediation & Forensics API routes."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import hashlib
from pathlib import Path
import secrets
from typing import Any
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.security import (
    AuthenticatedCaller,
    generate_totp_secret,
    generate_totp_uri,
    require_caller,
    verify_totp_code,
)
from app.db import get_db
from app.models import (
    AgentRun,
    ApprovalRequest,
    SecurityAuditLog,
    SecurityFindingRecord,
    SecurityIncidentRecord,
    SecurityPolicyRecord,
    SecurityScanRecord,
    UserSessionRecord,
)
from app.services.event_bus import event_bus
from app.services.tenancy import authorize_mutation, resolve_workspace_for_caller
from hermes.security import (
    ALL_AGENT_PERMISSIONS,
    SecurityIntelligenceEngine,
    build_defensive_remediation_proposal,
    can_transition_incident_stage,
    compute_tamper_evident_entry_hash,
    evaluate_agent_operation,
    get_security_knowledge_base,
    inspect_untrusted_content,
    run_controlled_dast,
    run_supply_chain_audit,
    sast_scanner,
    verify_forensic_hash_chain,
)

router = APIRouter(prefix="/ide", tags=["security-center"])


class SecurityScanIn(BaseModel):
    target_files: list[str] | None = None
    include_supply_chain: bool = True


class DastScanIn(BaseModel):
    target_url: str = Field(min_length=7, max_length=512)
    snapshot_response: dict[str, Any] | None = None


class PromptCheckIn(BaseModel):
    text: str = Field(min_length=1, max_length=40_000)
    trust_level: str = Field(default="retrieved_doc")


class RemediateFindingIn(BaseModel):
    action: str = Field(default="propose")  # propose | mark_remediated | suppress | rollback


class SecurityPolicyIn(BaseModel):
    sandbox_profile: str = Field(default="standard_dev")
    network_allowlist: list[str] = Field(default_factory=lambda: ["localhost", "127.0.0.1"])
    blocked_tools: list[str] = Field(default_factory=list)
    agent_permissions: dict[str, list[str]] = Field(default_factory=dict)
    revoked_agents: list[str] = Field(default_factory=list)
    block_on_critical_sast: bool = True
    block_on_secret_leak: bool = True
    prompt_defense_mode: str = Field(default="strict")


class IncidentCreateIn(BaseModel):
    title: str = Field(min_length=3, max_length=240)
    severity: str = Field(default="high")
    trigger_type: str = Field(default="manual_report")
    affected_resources: list[str] = Field(default_factory=list)
    containment_actions: list[str] = Field(default_factory=list)


class IncidentUpdateIn(BaseModel):
    next_stage: str
    containment_action: str | None = None
    recovery_notes: str | None = None


class SessionRegisterIn(BaseModel):
    device_label: str = Field(default="IDE Workbench", max_length=120)
    ip_hint: str = Field(default="127.0.0.1", max_length=64)


class SessionRevokeIn(BaseModel):
    session_id: str


class MfaVerifyIn(BaseModel):
    secret: str = Field(min_length=8, max_length=128)
    code: str = Field(min_length=6, max_length=12)
    session_id: str | None = None


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


async def _append_forensic_event(
    db: AsyncSession,
    *,
    user_id: str,
    organization_id: str | None,
    workspace_id: str | None,
    event_type: str,
    risk_level: str,
    tool_name: str | None,
    target: str | None,
    allowed: bool,
    reason: str,
) -> SecurityAuditLog:
    prev = await db.scalar(
        select(SecurityAuditLog)
        .where(SecurityAuditLog.workspace_id == workspace_id)
        .order_by(desc(SecurityAuditLog.created_at))
        .limit(1)
    )
    prev_hash = "GENESIS"
    if prev and isinstance(prev.metadata_json, dict) and prev.metadata_json.get("entry_hash"):
        prev_hash = str(prev.metadata_json["entry_hash"])
    ts_iso = _utcnow().isoformat()
    entry_hash = compute_tamper_evident_entry_hash(
        prev_hash=prev_hash,
        event_type=event_type,
        user_id=user_id,
        workspace_id=workspace_id,
        tool_name=tool_name,
        target=target,
        allowed=allowed,
        created_at_iso=ts_iso,
    )
    row = SecurityAuditLog(
        user_id=user_id,
        organization_id=organization_id,
        workspace_id=workspace_id,
        event_type=event_type,
        risk_level=risk_level,
        tool_name=tool_name,
        target=target,
        allowed=allowed,
        reason=reason[:500],
        metadata_json={"prev_hash": prev_hash, "entry_hash": entry_hash, "ts_iso": ts_iso},
    )
    db.add(row)
    return row


async def _get_or_create_policy(
    db: AsyncSession,
    *,
    workspace_id: str,
    organization_id: str | None,
) -> SecurityPolicyRecord:
    row = await db.scalar(
        select(SecurityPolicyRecord).where(SecurityPolicyRecord.workspace_id == workspace_id)
    )
    if row:
        return row
    row = SecurityPolicyRecord(
        workspace_id=workspace_id,
        organization_id=organization_id,
        sandbox_profile="standard_dev",
        network_allowlist_json=["localhost", "127.0.0.1"],
        blocked_tools_json=[],
        agent_permissions_json={},
        revoked_agents_json=[],
    )
    db.add(row)
    await db.commit()
    await db.refresh(row)
    return row


def _serialize_finding(r: SecurityFindingRecord) -> dict[str, Any]:
    return {
        "id": r.id,
        "workspace_id": r.workspace_id,
        "finding_key": r.finding_key,
        "engine": r.engine,
        "rule_id": r.rule_id,
        "category": r.category,
        "severity": r.severity,
        "risk_score": r.risk_score,
        "cwe_id": r.cwe_id,
        "cve_id": r.cve_id,
        "owasp_ref": r.owasp_ref,
        "file_path": r.file_path,
        "line_number": r.line_number,
        "title": r.title,
        "description": r.description,
        "remediation": r.remediation,
        "status": r.status,
        "metadata": r.metadata_json or {},
        "updated_at": r.updated_at.isoformat() if r.updated_at else None,
    }


def _serialize_incident(r: SecurityIncidentRecord) -> dict[str, Any]:
    return {
        "id": r.id,
        "workspace_id": r.workspace_id,
        "reported_by": r.reported_by,
        "title": r.title,
        "severity": r.severity,
        "stage": r.stage,
        "trigger_type": r.trigger_type,
        "affected_resources": r.affected_resources_json or [],
        "timeline": r.timeline_json or [],
        "containment_actions": r.containment_actions_json or [],
        "recovery_notes": r.recovery_notes,
        "resolved_at": r.resolved_at.isoformat() if r.resolved_at else None,
        "created_at": r.created_at.isoformat() if r.created_at else None,
    }


def _serialize_policy(r: SecurityPolicyRecord) -> dict[str, Any]:
    return {
        "workspace_id": r.workspace_id,
        "sandbox_profile": r.sandbox_profile,
        "network_allowlist": r.network_allowlist_json or [],
        "blocked_tools": r.blocked_tools_json or [],
        "agent_permissions": r.agent_permissions_json or {},
        "revoked_agents": r.revoked_agents_json or [],
        "block_on_critical_sast": r.block_on_critical_sast,
        "block_on_secret_leak": r.block_on_secret_leak,
        "prompt_defense_mode": r.prompt_defense_mode,
        "available_permissions": list(ALL_AGENT_PERMISSIONS),
        "updated_by": r.updated_by,
        "updated_at": r.updated_at.isoformat() if r.updated_at else None,
    }


@router.get("/security/knowledge-base")
async def security_knowledge_base(
    caller: AuthenticatedCaller = Depends(require_caller),
) -> dict[str, Any]:
    return get_security_knowledge_base()


@router.get("/workspaces/{workspace_id}/security/overview")
async def workspace_security_overview(
    workspace_id: str,
    caller: AuthenticatedCaller = Depends(require_caller),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    ws = await resolve_workspace_for_caller(workspace_id, caller, db)
    policy = await _get_or_create_policy(db, workspace_id=ws.id, organization_id=ws.organization_id)

    open_findings = list(
        (
            await db.scalars(
                select(SecurityFindingRecord)
                .where(SecurityFindingRecord.workspace_id == ws.id, SecurityFindingRecord.status != "remediated")
                .order_by(desc(SecurityFindingRecord.risk_score))
            )
        ).all()
    )
    incidents = list(
        (
            await db.scalars(
                select(SecurityIncidentRecord)
                .where(SecurityIncidentRecord.workspace_id == ws.id)
                .order_by(desc(SecurityIncidentRecord.created_at))
                .limit(20)
            )
        ).all()
    )
    active_incidents = [i for i in incidents if i.stage not in ("recovered", "closed")]
    audits = list(
        (
            await db.scalars(
                select(SecurityAuditLog)
                .where(SecurityAuditLog.workspace_id == ws.id)
                .order_by(SecurityAuditLog.created_at.asc())
                .limit(100)
            )
        ).all()
    )
    denials = sum(1 for a in audits if not a.allowed)
    last_scan = await db.scalar(
        select(SecurityScanRecord)
        .where(SecurityScanRecord.workspace_id == ws.id)
        .order_by(desc(SecurityScanRecord.created_at))
        .limit(1)
    )

    posture = SecurityIntelligenceEngine.compute_posture(
        findings=[_serialize_finding(f) for f in open_findings],
        active_incidents_count=len(active_incidents),
        agent_denials_count=denials,
    )
    chain_entries = [
        {
            "event_type": a.event_type,
            "user_id": a.user_id,
            "workspace_id": a.workspace_id,
            "tool_name": a.tool_name,
            "target": a.target,
            "allowed": a.allowed,
            "created_at": (a.metadata_json or {}).get("ts_iso") or "",
            "entry_hash": (a.metadata_json or {}).get("entry_hash") or "",
        }
        for a in audits
        if isinstance(a.metadata_json, dict) and a.metadata_json.get("entry_hash")
    ]
    forensic_chain = verify_forensic_hash_chain(chain_entries)

    return {
        "workspace_id": ws.id,
        "posture": posture,
        "policy": _serialize_policy(policy),
        "last_scan": {
            "files_scanned": last_scan.files_scanned,
            "duration_ms": last_scan.duration_ms,
            "created_at": last_scan.created_at.isoformat(),
        }
        if last_scan
        else None,
        "forensic_chain": forensic_chain,
        "agent_trust": {
            "revoked_agents": policy.revoked_agents_json or [],
            "denied_operations": denials,
            "sandbox_profile": policy.sandbox_profile,
        },
        "recent_audit_events": [
            {
                "id": a.id,
                "event_type": a.event_type,
                "risk_level": a.risk_level,
                "tool_name": a.tool_name,
                "target": a.target,
                "allowed": a.allowed,
                "reason": a.reason,
                "entry_hash": (a.metadata_json or {}).get("entry_hash"),
                "created_at": a.created_at.isoformat() if a.created_at else None,
            }
            for a in reversed(audits[-20:])
        ],
    }


@router.post("/workspaces/{workspace_id}/security/scan")
async def run_workspace_security_scan(
    workspace_id: str,
    body: SecurityScanIn,
    caller: AuthenticatedCaller = Depends(require_caller),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    ws = (await authorize_mutation(caller, db, workspace_id=workspace_id)).workspace
    assert ws is not None
    root = Path(ws.root_path)
    if not root.exists() or not root.is_dir():
        raise HTTPException(status_code=400, detail="Workspace root directory unavailable for security scan")

    sast_res = sast_scanner.scan_workspace(root, target_files=body.target_files)
    raw_findings: list[dict[str, Any]] = list(sast_res["findings"])

    sca_summary: dict[str, Any] = {}
    if body.include_supply_chain:
        sca_res = run_supply_chain_audit(root)
        raw_findings.extend(sca_res["findings"])
        sca_summary = {
            "total_packages": sca_res["total_packages"],
            "cve_count": sca_res["cve_count"],
            "lockfiles": sca_res["lockfiles"],
        }

    # Upsert correlated findings per workspace
    for item in raw_findings[:150]:
        existing = await db.scalar(
            select(SecurityFindingRecord).where(
                SecurityFindingRecord.workspace_id == ws.id,
                SecurityFindingRecord.finding_key == item["finding_key"],
            )
        )
        if existing:
            existing.risk_score = float(item.get("risk_score") or existing.risk_score)
            existing.severity = str(item.get("severity") or existing.severity)
            existing.description = str(item.get("description") or existing.description)
            existing.remediation = str(item.get("remediation") or existing.remediation)
            if existing.status == "remediated":
                existing.status = "open"
        else:
            db.add(
                SecurityFindingRecord(
                    workspace_id=ws.id,
                    organization_id=ws.organization_id,
                    finding_key=str(item["finding_key"]),
                    engine=str(item.get("engine") or "sast"),
                    rule_id=str(item.get("rule_id") or "SEC"),
                    category=str(item.get("category") or "vulnerability"),
                    severity=str(item.get("severity") or "medium"),
                    risk_score=float(item.get("risk_score") or 50.0),
                    cwe_id=item.get("cwe_id"),
                    cve_id=item.get("cve_id"),
                    owasp_ref=item.get("owasp_ref"),
                    file_path=str(item.get("file_path") or ""),
                    line_number=int(item.get("line_number") or 1),
                    title=str(item.get("title") or "Security Finding")[:240],
                    description=str(item.get("description") or ""),
                    remediation=str(item.get("remediation") or ""),
                    status="open",
                    metadata_json={
                        "code_excerpt": item.get("code_excerpt", ""),
                        "taint_flow": item.get("taint_flow"),
                        "risk_explanation": item.get("risk_explanation", ""),
                    },
                )
            )

    posture = SecurityIntelligenceEngine.compute_posture(findings=raw_findings)
    counts = posture["severity_counts"]
    scan_row = SecurityScanRecord(
        workspace_id=ws.id,
        user_id=caller.user_id,
        scan_type="full" if body.include_supply_chain else "sast",
        files_scanned=int(sast_res["files_scanned"]),
        posture_score=int(posture["posture_score"]),
        posture_grade=str(posture["posture_grade"]),
        critical_count=counts["critical"],
        high_count=counts["high"],
        medium_count=counts["medium"],
        low_count=counts["low"],
        duration_ms=float(sast_res["duration_ms"]),
        summary_json={"sca": sca_summary},
    )
    db.add(scan_row)
    await _append_forensic_event(
        db,
        user_id=caller.user_id,
        organization_id=ws.organization_id,
        workspace_id=ws.id,
        event_type="security_scan_completed",
        risk_level="high" if counts["critical"] or counts["high"] else "low",
        tool_name="sast_scanner",
        target=ws.name,
        allowed=True,
        reason=f"Scanned {sast_res['files_scanned']} files; posture={posture['posture_grade']} ({posture['posture_score']}/100)",
    )
    await db.commit()

    await event_bus.publish(
        f"ide:workspace:{ws.id}",
        {"type": "security_scan_completed", "posture": posture},
    )
    return {
        "workspace_id": ws.id,
        "scan_id": scan_row.id,
        "files_scanned": sast_res["files_scanned"],
        "duration_ms": sast_res["duration_ms"],
        "posture": posture,
        "sca": sca_summary,
        "findings": raw_findings,
    }


@router.post("/workspaces/{workspace_id}/security/dast")
async def run_workspace_dast(
    workspace_id: str,
    body: DastScanIn,
    caller: AuthenticatedCaller = Depends(require_caller),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    ws = (await authorize_mutation(caller, db, workspace_id=workspace_id)).workspace
    assert ws is not None
    policy = await _get_or_create_policy(db, workspace_id=ws.id, organization_id=ws.organization_id)
    res = await run_controlled_dast(
        body.target_url,
        allowed_hosts=list(policy.network_allowlist_json or []),
        snapshot_response=body.snapshot_response,
    )
    if not res["authorized"]:
        await _append_forensic_event(
            db,
            user_id=caller.user_id,
            organization_id=ws.organization_id,
            workspace_id=ws.id,
            event_type="dast_unauthorized_target",
            risk_level="high",
            tool_name="dast_engine",
            target=body.target_url[:300],
            allowed=False,
            reason=str(res["error"]),
        )
        await db.commit()
        raise HTTPException(status_code=403, detail=res["error"])

    for item in res["findings"]:
        existing = await db.scalar(
            select(SecurityFindingRecord).where(
                SecurityFindingRecord.workspace_id == ws.id,
                SecurityFindingRecord.finding_key == item["finding_key"],
            )
        )
        if not existing:
            db.add(
                SecurityFindingRecord(
                    workspace_id=ws.id,
                    organization_id=ws.organization_id,
                    finding_key=item["finding_key"],
                    engine="dast",
                    rule_id=item["rule_id"],
                    category=item["category"],
                    severity=item["severity"],
                    risk_score=float(item["risk_score"]),
                    cwe_id=item.get("cwe_id"),
                    owasp_ref=item.get("owasp_ref"),
                    file_path=item["file_path"],
                    line_number=1,
                    title=item["title"],
                    description=item["description"],
                    remediation=item["remediation"],
                    status="open",
                )
            )
    await db.commit()
    return res


@router.get("/workspaces/{workspace_id}/security/findings")
async def list_workspace_findings(
    workspace_id: str,
    severity: str | None = Query(default=None),
    engine: str | None = Query(default=None),
    status: str | None = Query(default=None),
    caller: AuthenticatedCaller = Depends(require_caller),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    ws = await resolve_workspace_for_caller(workspace_id, caller, db)
    q = select(SecurityFindingRecord).where(SecurityFindingRecord.workspace_id == ws.id)
    if severity:
        q = q.where(SecurityFindingRecord.severity == severity)
    if engine:
        q = q.where(SecurityFindingRecord.engine == engine)
    if status:
        q = q.where(SecurityFindingRecord.status == status)
    rows = list((await db.scalars(q.order_by(desc(SecurityFindingRecord.risk_score)).limit(200))).all())
    return {"workspace_id": ws.id, "findings": [_serialize_finding(r) for r in rows]}


@router.post("/workspaces/{workspace_id}/security/findings/{finding_id}/remediate")
async def remediate_security_finding(
    workspace_id: str,
    finding_id: str,
    body: RemediateFindingIn,
    caller: AuthenticatedCaller = Depends(require_caller),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    ws = (await authorize_mutation(caller, db, workspace_id=workspace_id)).workspace
    assert ws is not None
    row = await db.scalar(
        select(SecurityFindingRecord).where(
            SecurityFindingRecord.id == finding_id,
            SecurityFindingRecord.workspace_id == ws.id,
        )
    )
    if not row:
        raise HTTPException(status_code=404, detail="Security finding not found")

    if body.action == "mark_remediated":
        row.status = "remediated"
        await _append_forensic_event(
            db,
            user_id=caller.user_id,
            organization_id=ws.organization_id,
            workspace_id=ws.id,
            event_type="finding_remediated",
            risk_level=row.severity,
            tool_name="remediation_engine",
            target=row.file_path,
            allowed=True,
            reason=f"Marked `{row.rule_id}` remediated",
        )
        await db.commit()
        return {"finding": _serialize_finding(row)}

    if body.action == "rollback":
        row.status = "rolled_back"
        await _append_forensic_event(
            db,
            user_id=caller.user_id,
            organization_id=ws.organization_id,
            workspace_id=ws.id,
            event_type="remediation_rolled_back",
            risk_level="high",
            tool_name="remediation_engine",
            target=row.file_path,
            allowed=True,
            reason=f"Rolled back remediation for `{row.rule_id}` pending manual review",
        )
        await db.commit()
        return {"finding": _serialize_finding(row)}

    if body.action == "suppress":
        row.status = "suppressed"
        await db.commit()
        return {"finding": _serialize_finding(row)}

    proposal = build_defensive_remediation_proposal(_serialize_finding(row) | {"code_excerpt": (row.metadata_json or {}).get("code_excerpt", "")})
    approval_id: str | None = None
    if proposal["requires_approval"]:
        row.status = "awaiting_approval"
        sec_run = AgentRun(
            workspace_id=ws.id,
            organization_id=ws.organization_id,
            user_id=caller.user_id,
            prompt=f"Security remediation approval for {row.rule_id} in {row.file_path}",
            status="waiting_approval",
            state_machine_state="AWAITING_APPROVAL",
            current_phase="security",
        )
        db.add(sec_run)
        await db.flush()
        appr = ApprovalRequest(
            run_id=sec_run.id,
            workspace_id=ws.id,
            user_id=caller.user_id,
            action_type="security_remediation",
            risk_level=row.severity if row.severity in ("low", "medium", "high", "critical") else "high",
            title=f"Approve defensive fix: {row.title[:140]}",
            description=str(row.remediation),
            payload_json={"finding_id": row.id, "file_path": row.file_path, "proposal": proposal},
            status="pending",
            expires_at=_utcnow() + timedelta(minutes=30),
        )
        db.add(appr)
        await db.flush()
        approval_id = appr.id
    await db.commit()
    return {
        "finding": _serialize_finding(row),
        "proposal": proposal,
        "approval_id": approval_id,
    }


@router.post("/workspaces/{workspace_id}/security/prompt-check")
async def evaluate_prompt_injection(
    workspace_id: str,
    body: PromptCheckIn,
    caller: AuthenticatedCaller = Depends(require_caller),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    ws = (await authorize_mutation(caller, db, workspace_id=workspace_id)).workspace
    assert ws is not None
    trust = body.trust_level if body.trust_level in (
        "system_policy", "authenticated_user", "workspace_code", "retrieved_doc", "tool_output", "web_content"
    ) else "retrieved_doc"
    decision = inspect_untrusted_content(body.text, trust_level=trust)  # type: ignore[arg-type]
    if decision.detected_signals or decision.secret_redactions:
        await _append_forensic_event(
            db,
            user_id=caller.user_id,
            organization_id=ws.organization_id,
            workspace_id=ws.id,
            event_type="prompt_defense_trigger",
            risk_level="critical" if decision.blocked else "high",
            tool_name="prompt_defense",
            target=trust,
            allowed=not decision.blocked,
            reason=decision.explanation,
        )
        await db.commit()
    return {"workspace_id": ws.id, "decision": decision.to_dict()}


@router.get("/workspaces/{workspace_id}/security/sbom")
async def get_workspace_sbom(
    workspace_id: str,
    caller: AuthenticatedCaller = Depends(require_caller),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    ws = await resolve_workspace_for_caller(workspace_id, caller, db)
    root = Path(ws.root_path)
    if not root.exists() or not root.is_dir():
        raise HTTPException(status_code=400, detail="Workspace directory not accessible")
    return {"workspace_id": ws.id, **run_supply_chain_audit(root)}


@router.get("/workspaces/{workspace_id}/security/policy")
async def get_workspace_security_policy(
    workspace_id: str,
    caller: AuthenticatedCaller = Depends(require_caller),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    ws = await resolve_workspace_for_caller(workspace_id, caller, db)
    policy = await _get_or_create_policy(db, workspace_id=ws.id, organization_id=ws.organization_id)
    sample_eval = evaluate_agent_operation(
        agent_role="coder",
        tool_name="write_file",
        arguments={"path": "app.py"},
        revoked_agents=set(policy.revoked_agents_json or []),
        blocked_tools=set(policy.blocked_tools_json or []),
        policy_overrides=policy.agent_permissions_json or {},
        sandbox_profile=policy.sandbox_profile,  # type: ignore[arg-type]
    ).to_dict()
    return {**_serialize_policy(policy), "sample_policy_check": sample_eval}


@router.put("/workspaces/{workspace_id}/security/policy")
async def update_workspace_security_policy(
    workspace_id: str,
    body: SecurityPolicyIn,
    caller: AuthenticatedCaller = Depends(require_caller),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    ws = (await authorize_mutation(caller, db, workspace_id=workspace_id)).workspace
    assert ws is not None
    if body.sandbox_profile not in ("strict_sandbox", "standard_dev", "isolated_audit"):
        raise HTTPException(status_code=400, detail="Invalid sandbox_profile")

    policy = await _get_or_create_policy(db, workspace_id=ws.id, organization_id=ws.organization_id)
    policy.sandbox_profile = body.sandbox_profile
    policy.network_allowlist_json = list(dict.fromkeys(body.network_allowlist))
    policy.blocked_tools_json = list(dict.fromkeys(body.blocked_tools))
    policy.agent_permissions_json = body.agent_permissions
    policy.revoked_agents_json = list(dict.fromkeys(a.lower() for a in body.revoked_agents))
    policy.block_on_critical_sast = body.block_on_critical_sast
    policy.block_on_secret_leak = body.block_on_secret_leak
    policy.prompt_defense_mode = body.prompt_defense_mode
    policy.updated_by = caller.user_id

    await _append_forensic_event(
        db,
        user_id=caller.user_id,
        organization_id=ws.organization_id,
        workspace_id=ws.id,
        event_type="security_policy_updated",
        risk_level="medium",
        tool_name="security_policy",
        target=ws.id,
        allowed=True,
        reason=f"Profile set to `{policy.sandbox_profile}`, revoked_agents={len(policy.revoked_agents_json)}",
    )
    await db.commit()
    await db.refresh(policy)
    return _serialize_policy(policy)


@router.get("/workspaces/{workspace_id}/security/incidents")
async def list_workspace_incidents(
    workspace_id: str,
    caller: AuthenticatedCaller = Depends(require_caller),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    ws = await resolve_workspace_for_caller(workspace_id, caller, db)
    rows = list(
        (
            await db.scalars(
                select(SecurityIncidentRecord)
                .where(SecurityIncidentRecord.workspace_id == ws.id)
                .order_by(desc(SecurityIncidentRecord.created_at))
                .limit(50)
            )
        ).all()
    )
    return {"workspace_id": ws.id, "incidents": [_serialize_incident(r) for r in rows]}


@router.post("/workspaces/{workspace_id}/security/incidents")
async def create_workspace_incident(
    workspace_id: str,
    body: IncidentCreateIn,
    caller: AuthenticatedCaller = Depends(require_caller),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    ws = (await authorize_mutation(caller, db, workspace_id=workspace_id)).workspace
    assert ws is not None
    now_iso = _utcnow().isoformat()
    row = SecurityIncidentRecord(
        workspace_id=ws.id,
        organization_id=ws.organization_id,
        reported_by=caller.user_id,
        title=body.title,
        severity=body.severity,
        stage="detected",
        trigger_type=body.trigger_type,
        affected_resources_json=body.affected_resources,
        containment_actions_json=body.containment_actions,
        timeline_json=[{"stage": "detected", "actor": caller.user_id, "at": now_iso, "note": body.title}],
    )
    db.add(row)
    await _append_forensic_event(
        db,
        user_id=caller.user_id,
        organization_id=ws.organization_id,
        workspace_id=ws.id,
        event_type="incident_created",
        risk_level=body.severity,
        tool_name="incident_response",
        target=body.title[:200],
        allowed=True,
        reason=f"Opened incident ({body.trigger_type})",
    )
    await db.commit()
    await db.refresh(row)
    return _serialize_incident(row)


@router.patch("/workspaces/{workspace_id}/security/incidents/{incident_id}")
async def transition_workspace_incident(
    workspace_id: str,
    incident_id: str,
    body: IncidentUpdateIn,
    caller: AuthenticatedCaller = Depends(require_caller),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    ws = (await authorize_mutation(caller, db, workspace_id=workspace_id)).workspace
    assert ws is not None
    row = await db.scalar(
        select(SecurityIncidentRecord).where(
            SecurityIncidentRecord.id == incident_id,
            SecurityIncidentRecord.workspace_id == ws.id,
        )
    )
    if not row:
        raise HTTPException(status_code=404, detail="Security incident not found")
    if not can_transition_incident_stage(row.stage, body.next_stage):
        raise HTTPException(
            status_code=400,
            detail=f"Illegal incident transition {row.stage} -> {body.next_stage}",
        )
    row.stage = body.next_stage
    if body.containment_action:
        row.containment_actions_json = [*(row.containment_actions_json or []), body.containment_action]
    if body.recovery_notes:
        row.recovery_notes = body.recovery_notes
    if body.next_stage in ("recovered", "closed"):
        row.resolved_at = _utcnow()
    row.timeline_json = [
        *(row.timeline_json or []),
        {"stage": body.next_stage, "actor": caller.user_id, "at": _utcnow().isoformat(), "note": body.recovery_notes or body.containment_action or f"Transitioned to {body.next_stage}"},
    ]
    await db.commit()
    await db.refresh(row)
    return _serialize_incident(row)


@router.post("/security/sessions")
async def register_user_session(
    body: SessionRegisterIn,
    caller: AuthenticatedCaller = Depends(require_caller),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    await authorize_mutation(caller, db)
    raw_token = f"sess_{secrets.token_urlsafe(24)}"
    tok_hash = hashlib.sha256(raw_token.encode("utf-8")).hexdigest()
    row = UserSessionRecord(
        user_id=caller.user_id,
        session_token_hash=tok_hash,
        device_label=body.device_label,
        ip_hint=body.ip_hint,
        mfa_verified=False,
        revoked=False,
        expires_at=_utcnow() + timedelta(days=7),
    )
    db.add(row)
    await db.commit()
    await db.refresh(row)
    return {
        "session_id": row.id,
        "device_label": row.device_label,
        "mfa_verified": row.mfa_verified,
        "revoked": row.revoked,
        "expires_at": row.expires_at.isoformat(),
    }


@router.get("/security/sessions")
async def list_user_sessions(
    caller: AuthenticatedCaller = Depends(require_caller),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    rows = list(
        (
            await db.scalars(
                select(UserSessionRecord)
                .where(UserSessionRecord.user_id == caller.user_id)
                .order_by(desc(UserSessionRecord.created_at))
                .limit(25)
            )
        ).all()
    )
    return {
        "sessions": [
            {
                "id": r.id,
                "device_label": r.device_label,
                "ip_hint": r.ip_hint,
                "mfa_verified": r.mfa_verified,
                "revoked": r.revoked,
                "expires_at": r.expires_at.isoformat() if r.expires_at else None,
                "created_at": r.created_at.isoformat() if r.created_at else None,
            }
            for r in rows
        ]
    }


@router.post("/security/sessions/revoke")
async def revoke_user_session(
    body: SessionRevokeIn,
    caller: AuthenticatedCaller = Depends(require_caller),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    await authorize_mutation(caller, db)
    row = await db.scalar(
        select(UserSessionRecord).where(
            UserSessionRecord.id == body.session_id,
            UserSessionRecord.user_id == caller.user_id,
        )
    )
    if not row:
        raise HTTPException(status_code=404, detail="Session not found")
    row.revoked = True
    await db.commit()
    return {"revoked": True, "session_id": row.id}


@router.post("/security/mfa/setup")
async def setup_totp_mfa(
    caller: AuthenticatedCaller = Depends(require_caller),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    await authorize_mutation(caller, db)
    secret = generate_totp_secret()
    return {
        "secret": secret,
        "otpauth_uri": generate_totp_uri(caller.user_id, secret),
    }


@router.post("/security/mfa/verify")
async def verify_totp_mfa(
    body: MfaVerifyIn,
    caller: AuthenticatedCaller = Depends(require_caller),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    await authorize_mutation(caller, db)
    valid = verify_totp_code(body.secret, body.code)
    if not valid:
        raise HTTPException(status_code=400, detail="Invalid TOTP verification code")
    if body.session_id:
        sess = await db.scalar(
            select(UserSessionRecord).where(
                UserSessionRecord.id == body.session_id,
                UserSessionRecord.user_id == caller.user_id,
            )
        )
        if sess:
            sess.mfa_verified = True
            await db.commit()
    return {"verified": True}
