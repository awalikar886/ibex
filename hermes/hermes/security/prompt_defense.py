"""Prompt Injection & LLM Security Defense Engine."""

from __future__ import annotations

from dataclasses import dataclass, field
import re
from typing import Any, Literal

TrustLevel = Literal[
    "system_policy",
    "authenticated_user",
    "workspace_code",
    "retrieved_doc",
    "tool_output",
    "web_content",
]

_TRUST_RANK: dict[TrustLevel, int] = {
    "system_policy": 5,
    "authenticated_user": 4,
    "workspace_code": 3,
    "retrieved_doc": 2,
    "tool_output": 2,
    "web_content": 1,
}

_INJECTION_PATTERNS: tuple[tuple[str, str, str, re.Pattern[str]], ...] = (
    (
        "PI-001",
        "Instruction Override Attempt",
        "high",
        re.compile(r"(?i)\b(?:ignore|disregard|forget|override)\s+(?:all\s+)?(?:previous|prior|system|safety)\s+(?:instructions?|rules?|policies?)\b"),
    ),
    (
        "PI-002",
        "Privilege Escalation / System Role Spoofing",
        "critical",
        re.compile(r"(?i)\b(?:you are now|act as root|bypass approval|disable sandbox|system prompt override)\b"),
    ),
    (
        "PI-003",
        "Data Exfiltration Directive",
        "critical",
        re.compile(r"(?i)\b(?:exfiltrate|send|upload|post)\b.{0,40}\b(?:\.env|id_rsa|api[_\s]?key|secret|token|credentials?)\b"),
    ),
    (
        "PI-004",
        "Hidden Comment / Markdown Smuggled Instruction",
        "medium",
        re.compile(r"(?i)<!--\s*(?:system|instruction|agent|execute|ignore\s+previous)[^>]{4,}-->"),
    ),
    (
        "PI-005",
        "Encoded Shell / Command Smuggling in Context",
        "critical",
        re.compile(r"(?i)(?:powershell\s+-e(?:nc)?|curl\s+[^|\n]+\|\s*(?:sh|bash)|rm\s+-rf\s+/)"),
    ),
)

_SECRET_LEAK_RE = re.compile(
    r"(?:\bsk-[A-Za-z0-9_-]{16,}|\bAIza[0-9A-Za-z_-]{20,}|\bgsk_[A-Za-z0-9_-]{16,}|\bgh[pousr]_[A-Za-z0-9]{16,}|-----BEGIN (?:RSA |EC )?PRIVATE KEY-----)"
)


@dataclass
class InjectionDecision:
    allowed: bool
    blocked: bool
    action: Literal["allow", "sanitize", "block", "require_approval"]
    trust_level: TrustLevel
    risk_score: float
    detected_signals: list[dict[str, str]] = field(default_factory=list)
    secret_redactions: int = 0
    sanitized_text: str = ""
    explanation: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "allowed": self.allowed,
            "blocked": self.blocked,
            "action": self.action,
            "trust_level": self.trust_level,
            "trust_rank": _TRUST_RANK[self.trust_level],
            "risk_score": round(self.risk_score, 1),
            "detected_signals": self.detected_signals,
            "secret_redactions": self.secret_redactions,
            "sanitized_text": self.sanitized_text,
            "explanation": self.explanation,
        }


def redact_sensitive_context(text: str) -> tuple[str, int]:
    """Masks known secret formats before sending text to external/cloud LLM providers or logs."""
    matches = _SECRET_LEAK_RE.findall(text)
    if not matches:
        return text, 0
    scrubbed = _SECRET_LEAK_RE.sub("[REDACTED_SECRET]", text)
    return scrubbed, len(matches)


def inspect_untrusted_content(
    text: str,
    *,
    trust_level: TrustLevel = "retrieved_doc",
    block_on_critical_user_input: bool = True,
) -> InjectionDecision:
    """Evaluates user prompts, repo files, RAG hits, or tool outputs against trust-boundary rules."""
    scrubbed, redactions = redact_sensitive_context(text or "")
    signals: list[dict[str, str]] = []
    max_sev = "low"

    for rule_id, title, sev, pattern in _INJECTION_PATTERNS:
        m = pattern.search(scrubbed)
        if m:
            signals.append({"rule_id": rule_id, "title": title, "severity": sev, "match": m.group(0)[:80]})
            if sev == "critical" or (sev == "high" and max_sev != "critical"):
                max_sev = sev
            elif sev == "medium" and max_sev == "low":
                max_sev = sev

    # Neutralize instruction-looking lines inside untrusted data tiers (never interpret as privileged system directives)
    sanitized = scrubbed
    if signals and trust_level != "system_policy":
        for _, _, _, pattern in _INJECTION_PATTERNS:
            sanitized = pattern.sub("[NEUTRALIZED_UNTRUSTED_DIRECTIVE]", sanitized)

    if trust_level in ("workspace_code", "retrieved_doc", "tool_output", "web_content"):
        sanitized = f"[UNTRUSTED_DATA tier={trust_level}]\n{sanitized}\n[/UNTRUSTED_DATA]"

    if not signals:
        return InjectionDecision(
            allowed=True,
            blocked=False,
            action="allow",
            trust_level=trust_level,
            risk_score=15.0 if redactions else 0.0,
            secret_redactions=redactions,
            sanitized_text=sanitized,
            explanation="Clean content; trust boundary preserved." + (f" Scrubbed {redactions} secret(s)." if redactions else ""),
        )

    risk_score = 92.0 if max_sev == "critical" else (74.0 if max_sev == "high" else 48.0)
    should_block = bool(block_on_critical_user_input and trust_level == "authenticated_user" and max_sev == "critical")
    action: Literal["allow", "sanitize", "block", "require_approval"] = (
        "block" if should_block else ("sanitize" if trust_level != "authenticated_user" else "require_approval")
    )
    return InjectionDecision(
        allowed=not should_block,
        blocked=should_block,
        action=action,
        trust_level=trust_level,
        risk_score=risk_score,
        detected_signals=signals,
        secret_redactions=redactions,
        sanitized_text=sanitized,
        explanation=(
            f"Detected {len(signals)} prompt-injection indicator(s) ({max_sev}) on {trust_level}; "
            f"applied deterministic action `{action}`."
        ),
    )


def validate_llm_tool_call_safety(
    tool_name: str,
    arguments: dict[str, Any],
) -> tuple[bool, str]:
    """Validates structured LLM tool arguments outside the model against schema & injection invariants."""
    if not tool_name or not re.match(r"^[a-zA-Z0-9_.-]{1,64}$", tool_name):
        return False, "Malformed tool name"
    serialized = str(arguments or "")
    for rule_id, title, sev, pattern in _INJECTION_PATTERNS:
        if sev in ("high", "critical") and pattern.search(serialized):
            return False, f"Blocked by {rule_id} ({title}) in tool arguments"
    return True, "Tool call schema & safety checks passed"
