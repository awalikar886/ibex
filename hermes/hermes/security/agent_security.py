"""Granular 12-Permission Agent Security Policy, Behavioral Anomaly Analytics, and Security Intelligence Engine."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Literal

from hermes.agents.contracts import is_tool_authorized_for_role
from hermes.security.prompt_defense import validate_llm_tool_call_safety

AgentPermission = Literal[
    "file_read",
    "file_write",
    "file_delete",
    "terminal_exec",
    "package_install",
    "network_access",
    "db_access",
    "env_access",
    "browser_ops",
    "external_api",
    "git_ops",
    "deploy_ops",
]

ALL_AGENT_PERMISSIONS: tuple[AgentPermission, ...] = (
    "file_read",
    "file_write",
    "file_delete",
    "terminal_exec",
    "package_install",
    "network_access",
    "db_access",
    "env_access",
    "browser_ops",
    "external_api",
    "git_ops",
    "deploy_ops",
)

ExecutionSecurityProfile = Literal["strict_sandbox", "standard_dev", "isolated_audit"]

DEFAULT_ROLE_PERMISSIONS: dict[str, frozenset[AgentPermission]] = {
    "planner": frozenset({"file_read"}),
    "research": frozenset({"file_read"}),
    "architect": frozenset({"file_read", "git_ops"}),
    "reviewer": frozenset({"file_read", "git_ops"}),
    "code_review": frozenset({"file_read", "git_ops"}),
    "security": frozenset({"file_read", "git_ops"}),
    "documentation": frozenset({"file_read", "file_write"}),
    "tester": frozenset({"file_read", "file_write", "terminal_exec", "browser_ops"}),
    "testing": frozenset({"file_read", "file_write", "terminal_exec", "browser_ops"}),
    "debugger": frozenset({"file_read", "file_write", "terminal_exec", "git_ops"}),
    "debugging": frozenset({"file_read", "file_write", "terminal_exec", "git_ops"}),
    "coder": frozenset({"file_read", "file_write", "terminal_exec", "git_ops"}),
    "coding": frozenset({"file_read", "file_write", "terminal_exec", "git_ops"}),
    "devops_engineer": frozenset({"file_read", "file_write", "terminal_exec", "deploy_ops"}),
    "manager": frozenset({"file_read", "file_write", "terminal_exec", "git_ops", "browser_ops"}),
}

_TOOL_PERMISSION_MAP: dict[str, AgentPermission] = {
    "list_files": "file_read",
    "read_file": "file_read",
    "search_code": "file_read",
    "semantic_search": "file_read",
    "graph_impact": "file_read",
    "related_symbols": "file_read",
    "architecture_advice": "file_read",
    "audit_dependencies": "file_read",
    "scan_performance": "file_read",
    "detect_stale_docs": "file_read",
    "analyze_refactoring": "file_read",
    "synthesize_tests": "file_write",
    "write_file": "file_write",
    "apply_patch": "file_write",
    "delete_file": "file_delete",
    "run_command": "terminal_exec",
    "run_tests": "terminal_exec",
    "browser_test": "browser_ops",
    "git_status": "git_ops",
    "git_diff": "git_ops",
    "git_commit": "git_ops",
    "git_intelligence": "git_ops",
}

_HIGH_PRIVILEGE_PERMISSIONS: frozenset[AgentPermission] = frozenset(
    {"file_delete", "package_install", "network_access", "env_access", "external_api", "deploy_ops"}
)


def infer_required_permission(tool_name: str, arguments: dict[str, Any] | None = None) -> AgentPermission:
    if tool_name == "run_command":
        cmd = str((arguments or {}).get("command") or "").lower()
        if any(tok in cmd for tok in ("pip install", "npm install", "pnpm add", "pnpm install", "uv add")):
            return "package_install"
        if any(tok in cmd for tok in ("deploy", "vercel ", "railway ", "kubectl apply", "terraform apply")):
            return "deploy_ops"
        if any(tok in cmd for tok in ("curl ", "wget ", "invoke-webrequest")):
            return "network_access"
        if any(tok in cmd for tok in ("printenv", "get-childitem env:", "cat .env")):
            return "env_access"
    return _TOOL_PERMISSION_MAP.get(tool_name, "terminal_exec")


@dataclass
class AgentOperationDecision:
    allowed: bool
    requires_approval: bool
    agent_role: str
    operation: str
    required_permission: AgentPermission
    risk_level: Literal["low", "medium", "high", "critical"]
    sandbox_profile: ExecutionSecurityProfile
    reason: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "allowed": self.allowed,
            "requires_approval": self.requires_approval,
            "agent_role": self.agent_role,
            "operation": self.operation,
            "required_permission": self.required_permission,
            "risk_level": self.risk_level,
            "sandbox_profile": self.sandbox_profile,
            "reason": self.reason,
        }


def evaluate_agent_operation(
    *,
    agent_role: str,
    tool_name: str,
    arguments: dict[str, Any] | None = None,
    revoked_agents: set[str] | None = None,
    blocked_tools: set[str] | None = None,
    policy_overrides: dict[str, list[str]] | None = None,
    sandbox_profile: ExecutionSecurityProfile = "standard_dev",
) -> AgentOperationDecision:
    """Deterministic 9-step agent authorization & execution boundary evaluator."""
    role = (agent_role or "coder").lower()
    req_perm = infer_required_permission(tool_name, arguments)

    if revoked_agents and role in revoked_agents:
        return AgentOperationDecision(
            allowed=False,
            requires_approval=False,
            agent_role=role,
            operation=tool_name,
            required_permission=req_perm,
            risk_level="critical",
            sandbox_profile=sandbox_profile,
            reason=f"Agent role '{role}' has been revoked by workspace security policy.",
        )

    if blocked_tools and tool_name in blocked_tools:
        return AgentOperationDecision(
            allowed=False,
            requires_approval=False,
            agent_role=role,
            operation=tool_name,
            required_permission=req_perm,
            risk_level="high",
            sandbox_profile=sandbox_profile,
            reason=f"Tool '{tool_name}' is explicitly blocked by workspace security policy.",
        )

    if not is_tool_authorized_for_role(role, tool_name):
        return AgentOperationDecision(
            allowed=False,
            requires_approval=False,
            agent_role=role,
            operation=tool_name,
            required_permission=req_perm,
            risk_level="high",
            sandbox_profile=sandbox_profile,
            reason=f"Tool '{tool_name}' is outside least-privilege role contract for '{role}'.",
        )

    role_perms = set(DEFAULT_ROLE_PERMISSIONS.get(role, frozenset({"file_read"})))
    if policy_overrides and role in policy_overrides:
        # Policy overrides can narrow permissions deterministically; unrestricted inheritance is denied
        configured = set(policy_overrides[role]) & set(ALL_AGENT_PERMISSIONS)
        role_perms = role_perms & configured if configured else role_perms

    if sandbox_profile == "isolated_audit" and req_perm != "file_read":
        return AgentOperationDecision(
            allowed=False,
            requires_approval=False,
            agent_role=role,
            operation=tool_name,
            required_permission=req_perm,
            risk_level="medium",
            sandbox_profile=sandbox_profile,
            reason="Profile `isolated_audit` permits read-only inspection only.",
        )

    if req_perm not in role_perms and req_perm not in _HIGH_PRIVILEGE_PERMISSIONS:
        return AgentOperationDecision(
            allowed=False,
            requires_approval=False,
            agent_role=role,
            operation=tool_name,
            required_permission=req_perm,
            risk_level="high",
            sandbox_profile=sandbox_profile,
            reason=f"Role '{role}' lacks granular permission '{req_perm}'.",
        )

    safe_args, safety_msg = validate_llm_tool_call_safety(tool_name, arguments or {})
    if not safe_args:
        return AgentOperationDecision(
            allowed=False,
            requires_approval=False,
            agent_role=role,
            operation=tool_name,
            required_permission=req_perm,
            risk_level="critical",
            sandbox_profile=sandbox_profile,
            reason=safety_msg,
        )

    requires_approval = req_perm in _HIGH_PRIVILEGE_PERMISSIONS or (
        sandbox_profile == "strict_sandbox" and req_perm in ("file_write", "terminal_exec", "git_ops")
    )
    risk: Literal["low", "medium", "high", "critical"] = (
        "critical" if req_perm in ("deploy_ops", "env_access") else (
            "high" if req_perm in _HIGH_PRIVILEGE_PERMISSIONS else ("medium" if req_perm != "file_read" else "low")
        )
    )
    return AgentOperationDecision(
        allowed=True,
        requires_approval=requires_approval,
        agent_role=role,
        operation=tool_name,
        required_permission=req_perm,
        risk_level=risk,
        sandbox_profile=sandbox_profile,
        reason=f"Authorized via deterministic policy ({req_perm}, profile={sandbox_profile}).",
    )


@dataclass
class BehavioralTelemetryMonitor:
    """Tracks per-run agent actions and flags mass modifications, permission probing, or suspicious spikes."""

    max_writes_per_run: int = 25
    max_denials_before_interrupt: int = 3
    write_count: int = 0
    denial_count: int = 0
    suspicious_events: list[dict[str, Any]] = field(default_factory=list)
    interrupted: bool = False

    def record_event(self, *, agent_role: str, tool_name: str, allowed: bool, target: str = "") -> list[dict[str, Any]]:
        alerts: list[dict[str, Any]] = []
        ts = datetime.now(timezone.utc).isoformat()
        if not allowed:
            self.denial_count += 1
            if self.denial_count >= self.max_denials_before_interrupt:
                self.interrupted = True
                alerts.append(
                    {
                        "type": "repeated_policy_violations",
                        "severity": "high",
                        "agent_role": agent_role,
                        "tool_name": tool_name,
                        "detail": f"{self.denial_count} unauthorized operations attempted; autonomous execution suspended.",
                        "timestamp": ts,
                    }
                )
        elif tool_name in ("write_file", "apply_patch", "delete_file"):
            self.write_count += 1
            if self.write_count > self.max_writes_per_run:
                self.interrupted = True
                alerts.append(
                    {
                        "type": "unexpected_mass_file_modification",
                        "severity": "critical",
                        "agent_role": agent_role,
                        "tool_name": tool_name,
                        "detail": f"Exceeded {self.max_writes_per_run} file mutations in a single run ({target}).",
                        "timestamp": ts,
                    }
                )
        if any(tok in (target or "").lower() for tok in (".env", "id_rsa", ".pem", "shadow", "sam")):
            alerts.append(
                {
                    "type": "unusual_credential_access",
                    "severity": "critical",
                    "agent_role": agent_role,
                    "tool_name": tool_name,
                    "detail": f"Agent touched sensitive credential target `{target}`.",
                    "timestamp": ts,
                }
            )
        self.suspicious_events.extend(alerts)
        return alerts


class SecurityIntelligenceEngine:
    """Centralized posture evaluator correlating SAST, SCA, DAST, Prompt Defense, and Agent Behavior."""

    @staticmethod
    def compute_posture(
        *,
        findings: list[dict[str, Any]],
        active_incidents_count: int = 0,
        agent_denials_count: int = 0,
    ) -> dict[str, Any]:
        counts = {"critical": 0, "high": 0, "medium": 0, "low": 0, "info": 0}
        for f in findings:
            sev = str(f.get("severity") or "medium").lower()
            counts[sev] = counts.get(sev, 0) + 1

        penalty = (
            counts["critical"] * 18
            + counts["high"] * 9
            + counts["medium"] * 3
            + counts["low"] * 1
            + active_incidents_count * 12
            + min(15, agent_denials_count * 3)
        )
        posture_score = max(0, min(100, 100 - penalty))
        if posture_score >= 90:
            grade = "A"
        elif posture_score >= 75:
            grade = "B"
        elif posture_score >= 60:
            grade = "C"
        elif posture_score >= 40:
            grade = "D"
        else:
            grade = "F"

        recommendations: list[str] = []
        if counts["critical"] > 0:
            recommendations.append(f"Remediate {counts['critical']} critical finding(s) before deployment or patch apply.")
        if counts["high"] > 0:
            recommendations.append(f"Review {counts['high']} high-risk finding(s) across source/dependencies.")
        if active_incidents_count > 0:
            recommendations.append(f"Contain and verify {active_incidents_count} active security incident(s).")
        if not recommendations:
            recommendations.append("Workspace posture is clean; maintain incremental SAST and lockfile verification.")

        return {
            "posture_score": posture_score,
            "posture_grade": grade,
            "severity_counts": counts,
            "total_findings": len(findings),
            "active_incidents_count": active_incidents_count,
            "recommendations": recommendations,
        }
