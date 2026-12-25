"""Normalized 0-100 internal Security Risk Scoring Engine (distinct from official CVSS)."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal

SeverityLevel = Literal["critical", "high", "medium", "low", "info"]

_BASE_SEVERITY_POINTS: dict[str, float] = {
    "critical": 90.0,
    "high": 72.0,
    "medium": 48.0,
    "low": 22.0,
    "info": 8.0,
}

_EXPOSURE_MULTIPLIER: dict[str, float] = {
    "public": 1.15,
    "api_endpoint": 1.10,
    "workspace_code": 1.0,
    "ci_infra": 1.08,
    "local_only": 0.85,
}


@dataclass
class RiskScoreBreakdown:
    risk_score: float  # 0.0 - 100.0 (internal Ibex Risk Score, NOT official CVSS)
    label: str
    factors: dict[str, float] = field(default_factory=dict)
    explanation: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "risk_score": round(self.risk_score, 1),
            "label": self.label,
            "score_standard": "ibex_internal_risk_v1",
            "factors": {k: round(v, 3) for k, v in self.factors.items()},
            "explanation": self.explanation,
        }


def score_security_finding(
    *,
    severity: str,
    exploitability: float = 0.8,
    exposure: str = "workspace_code",
    asset_criticality: float = 1.0,
    privilege_required: Literal["none", "user", "admin"] = "user",
    confidence: float = 0.9,
    mitigating_controls: int = 0,
) -> RiskScoreBreakdown:
    """Computes transparent 0-100 internal risk score with explainable factors."""
    sev_norm = severity.lower() if severity.lower() in _BASE_SEVERITY_POINTS else "medium"
    base = _BASE_SEVERITY_POINTS[sev_norm]
    exp_mult = _EXPOSURE_MULTIPLIER.get(exposure, 1.0)
    priv_mult = 1.12 if privilege_required == "none" else (1.0 if privilege_required == "user" else 0.82)
    mitigation_factor = max(0.55, 1.0 - 0.12 * max(0, mitigating_controls))

    raw = (
        base
        * max(0.3, min(1.15, exploitability))
        * exp_mult
        * max(0.7, min(1.25, asset_criticality))
        * priv_mult
        * max(0.4, min(1.0, confidence))
        * mitigation_factor
    )
    score = round(max(0.0, min(100.0, raw)), 1)
    if score >= 80.0:
        label = "critical"
    elif score >= 60.0:
        label = "high"
    elif score >= 35.0:
        label = "medium"
    else:
        label = "low"

    explanation = (
        f"Ibex Risk Score {score}/100 ({label}): base {sev_norm}={base:.0f}, "
        f"exploitability={exploitability:.2f}, exposure={exposure} ({exp_mult:.2f}x), "
        f"confidence={confidence:.2f}, controls={mitigating_controls}."
    )
    return RiskScoreBreakdown(
        risk_score=score,
        label=label,
        factors={
            "base_severity": base,
            "exploitability": exploitability,
            "exposure_multiplier": exp_mult,
            "asset_criticality": asset_criticality,
            "privilege_multiplier": priv_mult,
            "confidence": confidence,
            "mitigation_factor": mitigation_factor,
        },
        explanation=explanation,
    )
