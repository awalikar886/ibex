"""Phase 13 Unified Security Engine package."""

from hermes.security.agent_security import (
    ALL_AGENT_PERMISSIONS,
    AgentOperationDecision,
    AgentPermission,
    BehavioralTelemetryMonitor,
    ExecutionSecurityProfile,
    SecurityIntelligenceEngine,
    evaluate_agent_operation,
    infer_required_permission,
)
from hermes.security.dast_engine import (
    analyze_http_response_snapshot,
    is_authorized_dast_target,
    run_controlled_dast,
)
from hermes.security.knowledge_base import (
    CURATED_CVE_ADVISORIES,
    KNOWLEDGE_BASE_VERSION,
    get_security_knowledge_base,
)
from hermes.security.prompt_defense import (
    InjectionDecision,
    TrustLevel,
    inspect_untrusted_content,
    redact_sensitive_context,
    validate_llm_tool_call_safety,
)
from hermes.security.remediation_and_forensics import (
    build_defensive_remediation_proposal,
    can_transition_incident_stage,
    compute_tamper_evident_entry_hash,
    review_code_changes,
    verify_forensic_hash_chain,
)
from hermes.security.risk_scoring import RiskScoreBreakdown, score_security_finding
from hermes.security.sast_engine import SASTFinding, SASTScanner, sast_scanner
from hermes.security.supply_chain import run_supply_chain_audit

__all__ = [
    "ALL_AGENT_PERMISSIONS",
    "AgentOperationDecision",
    "AgentPermission",
    "BehavioralTelemetryMonitor",
    "CURATED_CVE_ADVISORIES",
    "ExecutionSecurityProfile",
    "InjectionDecision",
    "KNOWLEDGE_BASE_VERSION",
    "RiskScoreBreakdown",
    "SASTFinding",
    "SASTScanner",
    "SecurityIntelligenceEngine",
    "TrustLevel",
    "analyze_http_response_snapshot",
    "build_defensive_remediation_proposal",
    "can_transition_incident_stage",
    "compute_tamper_evident_entry_hash",
    "evaluate_agent_operation",
    "get_security_knowledge_base",
    "infer_required_permission",
    "inspect_untrusted_content",
    "is_authorized_dast_target",
    "redact_sensitive_context",
    "review_code_changes",
    "run_controlled_dast",
    "run_supply_chain_audit",
    "sast_scanner",
    "score_security_finding",
    "validate_llm_tool_call_safety",
    "verify_forensic_hash_chain",
]
