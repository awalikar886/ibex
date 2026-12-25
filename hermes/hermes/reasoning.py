"""Phase 11 Milestone 11.1: Reasoning Architecture Foundation.

Provides structured, auditable reasoning artifacts without exposing or persisting
hidden chain-of-thought, calibrated complexity/resource budgets, workspace-grounded
evidence collection, and explicit separation of facts vs assumptions vs gaps.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
import re
from typing import Any, Literal
import uuid

from hermes.brain.intent import TaskUnderstanding, classify_intent
from hermes.intelligence.indexer import CodebaseIndex
from hermes.intelligence.knowledge_graph import CodeKnowledgeGraph
from hermes.intelligence.retrieval import HybridRetriever
from hermes.memory import ProjectMemoryManager

ComplexityTier = Literal["simple", "moderate", "complex", "critical"]
VerificationDepth = Literal["light", "standard", "thorough", "strict"]
EvidenceSourceType = Literal[
    "workspace_file",
    "rag_hit",
    "knowledge_graph",
    "project_memory",
    "test_result",
    "command_output",
    "user_constraint",
]
UncertaintyLevel = Literal["low", "medium", "high"]
ReasoningStatus = Literal["active", "verified", "needs_clarification", "blocked", "completed"]

_RAW_COT_BLOCK_RE = re.compile(
    r"<\s*(?:think|thought|thinking|reasoning|scratchpad)\b[^>]*>.*?<\s*/\s*(?:think|thought|thinking|reasoning|scratchpad)\s*>",
    flags=re.IGNORECASE | re.DOTALL,
)
_SECRET_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\bsk-[A-Za-z0-9_-]{12,}\b"), "[REDACTED_API_KEY]"),
    (re.compile(r"\bAIza[0-9A-Za-z_-]{16,}\b"), "[REDACTED_GOOGLE_KEY]"),
    (re.compile(r"\bgsk_[A-Za-z0-9_-]{16,}\b"), "[REDACTED_GROQ_KEY]"),
    (re.compile(r"\bnvapi-[A-Za-z0-9_-]{16,}\b"), "[REDACTED_NVIDIA_KEY]"),
    (re.compile(r"\bgh[pousr]_[A-Za-z0-9]{16,}\b"), "[REDACTED_GITHUB_TOKEN]"),
    (re.compile(r"\bBearer\s+[A-Za-z0-9._-]{12,}\b", flags=re.IGNORECASE), "Bearer [REDACTED_TOKEN]"),
    (
        re.compile(
            r"(?i)\b(password|passwd|api[_-]?key|secret|token|connection_string)\s*[:=]\s*['\"]?[^\s'\";,]{6,}"
        ),
        r"\1=[REDACTED]",
    ),
)

_HIGH_RISK_SIGNALS = (
    "auth",
    "rbac",
    "permission",
    "secret",
    "credential",
    "token",
    "migration",
    "drop table",
    "delete",
    "production",
    "deploy",
    "billing",
    "encryption",
)


def utcnow_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def sanitize_reasoning_text(text: str | None, *, max_length: int = 1200) -> str:
    """Strips hidden chain-of-thought tags and scrubs common credential formats."""
    if not text:
        return ""
    cleaned = _RAW_COT_BLOCK_RE.sub("", str(text))
    for pattern, replacement in _SECRET_PATTERNS:
        cleaned = pattern.sub(replacement, cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    if len(cleaned) > max_length:
        return cleaned[: max_length - 3].rstrip() + "..."
    return cleaned


@dataclass(frozen=True)
class ReasoningBudget:
    complexity_tier: ComplexityTier
    max_tokens: int
    max_model_calls: int
    max_tool_calls: int
    max_parallel_agents: int
    max_time_seconds: int
    verification_depth: VerificationDepth
    max_fix_iterations: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "complexity_tier": self.complexity_tier,
            "max_tokens": self.max_tokens,
            "max_model_calls": self.max_model_calls,
            "max_tool_calls": self.max_tool_calls,
            "max_parallel_agents": self.max_parallel_agents,
            "max_time_seconds": self.max_time_seconds,
            "verification_depth": self.verification_depth,
            "max_fix_iterations": self.max_fix_iterations,
        }


_TIER_BUDGETS: dict[ComplexityTier, ReasoningBudget] = {
    "simple": ReasoningBudget(
        complexity_tier="simple",
        max_tokens=8_000,
        max_model_calls=2,
        max_tool_calls=6,
        max_parallel_agents=1,
        max_time_seconds=45,
        verification_depth="light",
        max_fix_iterations=1,
    ),
    "moderate": ReasoningBudget(
        complexity_tier="moderate",
        max_tokens=24_000,
        max_model_calls=6,
        max_tool_calls=18,
        max_parallel_agents=2,
        max_time_seconds=120,
        verification_depth="standard",
        max_fix_iterations=2,
    ),
    "complex": ReasoningBudget(
        complexity_tier="complex",
        max_tokens=64_000,
        max_model_calls=14,
        max_tool_calls=45,
        max_parallel_agents=3,
        max_time_seconds=300,
        verification_depth="thorough",
        max_fix_iterations=3,
    ),
    "critical": ReasoningBudget(
        complexity_tier="critical",
        max_tokens=120_000,
        max_model_calls=24,
        max_tool_calls=80,
        max_parallel_agents=4,
        max_time_seconds=600,
        verification_depth="strict",
        max_fix_iterations=3,
    ),
}


def get_budget_for_tier(tier: ComplexityTier) -> ReasoningBudget:
    return _TIER_BUDGETS[tier]


@dataclass
class ComplexityClassification:
    tier: ComplexityTier
    score: float
    budget: ReasoningBudget
    task_type: str
    risk_signals: list[str] = field(default_factory=list)
    reasons: list[str] = field(default_factory=list)
    recommended_agents: list[str] = field(default_factory=list)
    requires_human_approval: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "tier": self.tier,
            "score": round(self.score, 3),
            "budget": self.budget.to_dict(),
            "task_type": self.task_type,
            "risk_signals": self.risk_signals,
            "reasons": self.reasons,
            "recommended_agents": self.recommended_agents,
            "requires_human_approval": self.requires_human_approval,
        }


def classify_reasoning_complexity(
    prompt: str,
    *,
    understanding: TaskUnderstanding | None = None,
    onboarding_overview: dict[str, Any] | None = None,
    target_files: list[str] | None = None,
    index: CodebaseIndex | None = None,
    knowledge_graph: CodeKnowledgeGraph | None = None,
    explicit_risk_signals: list[str] | None = None,
) -> ComplexityClassification:
    """Classifies task complexity into 4 deterministic tiers and assigns a bounded ReasoningBudget."""
    parsed = understanding or classify_intent(prompt, onboarding_overview)
    lower = prompt.lower()

    reasons: list[str] = [
        f"Intent '{parsed.primary_task_type}' classified with base score {parsed.complexity.score:.2f}"
    ]
    score = float(parsed.complexity.score)

    risk_signals = list(dict.fromkeys(explicit_risk_signals or []))
    for sig in _HIGH_RISK_SIGNALS:
        if sig in lower and sig not in risk_signals:
            risk_signals.append(sig)
    if parsed.complexity.security_implications and "security_sensitive" not in risk_signals:
        risk_signals.append("security_sensitive")

    scoped_files = [f for f in (target_files or []) if f]
    if len(scoped_files) >= 5:
        score = min(1.0, score + 0.14)
        reasons.append(f"Touches {len(scoped_files)} explicit files (+0.14)")
    elif len(scoped_files) >= 2:
        score = min(1.0, score + 0.06)
        reasons.append(f"Touches {len(scoped_files)} files (+0.06)")

    impacted_count = 0
    if knowledge_graph and scoped_files:
        impact = knowledge_graph.impact_analysis(scoped_files, max_hops=2)
        impacted_count = len(impact.get("impacted_files") or [])
        if impacted_count >= 6:
            score = min(1.0, score + 0.15)
            reasons.append(f"Graph impact spans {impacted_count} downstream files (+0.15)")
        elif impacted_count >= 2:
            score = min(1.0, score + 0.05)
            reasons.append(f"Graph impact reaches {impacted_count} downstream files (+0.05)")

    indexed_files = len(index.file_hashes) if index else 0
    if indexed_files > 250 and len(scoped_files) == 0 and parsed.primary_task_type not in ("project_research", "documentation"):
        score = min(1.0, score + 0.05)
        reasons.append(f"Large repository context ({indexed_files} indexed files)")

    if any(r in ("migration", "drop table", "production", "deploy", "rbac", "credential", "secret", "delete") for r in risk_signals):
        score = max(score, 0.72)
        reasons.append(f"High-risk operational signal detected: {', '.join(risk_signals[:4])}")

    if score >= 0.72:
        tier: ComplexityTier = "critical"
    elif score >= 0.48:
        tier = "complex"
    elif score >= 0.28:
        tier = "moderate"
    else:
        tier = "simple"

    requires_approval = tier == "critical" or bool(
        {"migration", "drop table", "production", "deploy", "delete", "secret"} & set(risk_signals)
    )

    return ComplexityClassification(
        tier=tier,
        score=score,
        budget=get_budget_for_tier(tier),
        task_type=parsed.primary_task_type,
        risk_signals=risk_signals,
        reasons=reasons,
        recommended_agents=[str(a) for a in parsed.recommended_agents],
        requires_human_approval=requires_approval,
    )


@dataclass
class EvidenceItem:
    id: str
    source_type: EvidenceSourceType
    source_ref: str
    excerpt: str
    verified: bool
    verified_by: str
    line_range: str | None = None
    relevance_score: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "source_type": self.source_type,
            "source_ref": self.source_ref,
            "excerpt": sanitize_reasoning_text(self.excerpt, max_length=400),
            "verified": self.verified,
            "verified_by": self.verified_by,
            "line_range": self.line_range,
            "relevance_score": round(float(self.relevance_score), 3),
        }


@dataclass
class ReasoningDecisionSummary:
    decision_id: str
    stage: str
    selected_option: str
    rationale: str
    alternatives_considered: list[str] = field(default_factory=list)
    supporting_evidence_ids: list[str] = field(default_factory=list)
    assumptions_made: list[str] = field(default_factory=list)
    risk_level: Literal["low", "medium", "high", "critical"] = "low"
    created_at: str = field(default_factory=utcnow_iso)

    def to_dict(self) -> dict[str, Any]:
        return {
            "decision_id": self.decision_id,
            "stage": self.stage,
            "selected_option": sanitize_reasoning_text(self.selected_option, max_length=240),
            "rationale": sanitize_reasoning_text(self.rationale, max_length=600),
            "alternatives_considered": [sanitize_reasoning_text(a, max_length=200) for a in self.alternatives_considered],
            "supporting_evidence_ids": list(self.supporting_evidence_ids),
            "assumptions_made": [sanitize_reasoning_text(a, max_length=240) for a in self.assumptions_made],
            "risk_level": self.risk_level,
            "created_at": self.created_at,
        }


@dataclass
class UncertaintyAssessment:
    level: UncertaintyLevel
    evidence_coverage: float  # Heuristic coverage of known facts vs gaps (not LLM probability)
    known_facts_count: int
    assumptions_count: int
    missing_info_count: int
    conflicting_evidence_count: int
    requires_clarification: bool
    reasons: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "level": self.level,
            "evidence_coverage": round(self.evidence_coverage, 3),
            "known_facts_count": self.known_facts_count,
            "assumptions_count": self.assumptions_count,
            "missing_info_count": self.missing_info_count,
            "conflicting_evidence_count": self.conflicting_evidence_count,
            "requires_clarification": self.requires_clarification,
            "reasons": self.reasons,
        }


@dataclass
class ReasoningArtifact:
    artifact_id: str
    objective: str
    constraints: list[str]
    known_facts: list[EvidenceItem]
    assumptions: list[str]
    missing_info: list[str]
    conflicting_evidence: list[str]
    decisions: list[ReasoningDecisionSummary]
    uncertainty: UncertaintyAssessment
    verification_status: Literal["pending", "verified", "needs_remediation", "failed"] = "pending"
    verification_notes: str = ""
    safe_summary: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "artifact_id": self.artifact_id,
            "objective": sanitize_reasoning_text(self.objective, max_length=320),
            "constraints": [sanitize_reasoning_text(c, max_length=240) for c in self.constraints],
            "known_facts": [e.to_dict() for e in self.known_facts],
            "assumptions": [sanitize_reasoning_text(a, max_length=240) for a in self.assumptions],
            "missing_info": [sanitize_reasoning_text(m, max_length=240) for m in self.missing_info],
            "conflicting_evidence": [sanitize_reasoning_text(c, max_length=240) for c in self.conflicting_evidence],
            "decisions": [d.to_dict() for d in self.decisions],
            "uncertainty": self.uncertainty.to_dict(),
            "verification_status": self.verification_status,
            "verification_notes": sanitize_reasoning_text(self.verification_notes, max_length=400),
            "safe_summary": sanitize_reasoning_text(self.safe_summary, max_length=800),
        }


@dataclass
class ReasoningSession:
    session_id: str
    workspace_id: str | None
    task_id: str | None
    prompt_summary: str
    classification: ComplexityClassification
    artifact: ReasoningArtifact
    status: ReasoningStatus = "active"
    created_at: str = field(default_factory=utcnow_iso)
    updated_at: str = field(default_factory=utcnow_iso)

    def to_dict(self) -> dict[str, Any]:
        return {
            "session_id": self.session_id,
            "workspace_id": self.workspace_id,
            "task_id": self.task_id,
            "prompt_summary": sanitize_reasoning_text(self.prompt_summary, max_length=320),
            "classification": self.classification.to_dict(),
            "artifact": self.artifact.to_dict(),
            "status": self.status,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }


def compute_uncertainty(
    *,
    known_facts: list[EvidenceItem],
    assumptions: list[str],
    missing_info: list[str],
    conflicting_evidence: list[str],
    risk_signals: list[str],
) -> UncertaintyAssessment:
    fact_count = sum(1 for item in known_facts if item.verified)
    gap_weight = len(missing_info) * 1.5 + len(assumptions) * 0.8 + len(conflicting_evidence) * 2.0
    total_signal = max(1.0, float(fact_count) + gap_weight)
    coverage = max(0.0, min(1.0, float(fact_count) / total_signal))

    reasons: list[str] = []
    if fact_count == 0:
        reasons.append("No verified workspace facts grounded yet")
    if missing_info:
        reasons.append(f"{len(missing_info)} missing context item(s) identified")
    if conflicting_evidence:
        reasons.append(f"{len(conflicting_evidence)} conflicting signal(s) require reconciliation")
    if assumptions:
        reasons.append(f"{len(assumptions)} explicit assumption(s) remain unverified")

    if conflicting_evidence or (fact_count == 0 and len(missing_info) >= 1) or (risk_signals and coverage < 0.45):
        level: UncertaintyLevel = "high"
    elif missing_info or len(assumptions) > fact_count or coverage < 0.72:
        level = "medium"
    else:
        level = "low"

    requires_clarification = level == "high" and len(missing_info) >= 2
    return UncertaintyAssessment(
        level=level,
        evidence_coverage=coverage,
        known_facts_count=fact_count,
        assumptions_count=len(assumptions),
        missing_info_count=len(missing_info),
        conflicting_evidence_count=len(conflicting_evidence),
        requires_clarification=requires_clarification,
        reasons=reasons,
    )


def collect_workspace_evidence(
    prompt: str,
    *,
    target_files: list[str] | None = None,
    index: CodebaseIndex | None = None,
    retriever: HybridRetriever | None = None,
    knowledge_graph: CodeKnowledgeGraph | None = None,
    memory: ProjectMemoryManager | None = None,
    workspace_id: str | None = None,
    max_items: int = 12,
) -> tuple[list[EvidenceItem], list[str], list[str]]:
    """Collects verified facts from index/GraphRAG/memory and identifies missing targets cleanly."""
    evidence: list[EvidenceItem] = []
    missing_info: list[str] = []
    assumptions: list[str] = []
    seen_refs: set[str] = set()

    for idx_num, fpath in enumerate(target_files or [], start=1):
        norm = str(fpath).strip().replace("\\", "/")
        if not norm:
            continue
        if index and norm in index.file_hashes:
            seen_refs.add(norm)
            evidence.append(
                EvidenceItem(
                    id=f"ev-file-{idx_num}",
                    source_type="workspace_file",
                    source_ref=norm,
                    excerpt=f"Indexed workspace file present (sha256 prefix {index.file_hashes[norm][:10]})",
                    verified=True,
                    verified_by="codebase_index",
                    relevance_score=1.0,
                )
            )
        elif index:
            missing_info.append(f"Target file '{norm}' was not found in the indexed workspace snapshot.")
        else:
            assumptions.append(f"Target file '{norm}' exists inside the authorized workspace.")

    if retriever and index and index.file_hashes:
        rag_result = retriever.search(prompt, token_budget=2000, top_k=min(6, max_items), mode="hybrid_graph")
        for hit_i, hit in enumerate(rag_result.get("hits") or [], start=1):
            if len(evidence) >= max_items:
                break
            fpath = str(hit.get("file_path") or "")
            if not fpath:
                continue
            start_l = hit.get("start_line")
            end_l = hit.get("end_line")
            line_range = f"L{start_l}-L{end_l}" if start_l and end_l else None
            seen_refs.add(fpath)
            symbol = hit.get("symbol_name") or ""
            snippet = str(hit.get("content") or hit.get("summary") or "")
            evidence.append(
                EvidenceItem(
                    id=f"ev-rag-{hit_i}",
                    source_type="rag_hit",
                    source_ref=fpath,
                    excerpt=f"{f'Symbol {symbol}: ' if symbol else ''}{snippet[:260]}",
                    verified=True,
                    verified_by="hybrid_retriever",
                    line_range=line_range,
                    relevance_score=float(hit.get("score") or 0.5),
                )
            )
    elif not index or not index.file_hashes:
        missing_info.append("Workspace code index is empty or unavailable; semantic retrieval skipped.")

    if knowledge_graph and (target_files or seen_refs):
        seed = list(dict.fromkeys([*(target_files or []), *sorted(seen_refs)]))[:5]
        impact = knowledge_graph.impact_analysis(seed, max_hops=2)
        impacted = impact.get("impacted_files") or []
        if impacted and len(evidence) < max_items:
            evidence.append(
                EvidenceItem(
                    id="ev-graph-1",
                    source_type="knowledge_graph",
                    source_ref=", ".join(str(x) for x in impacted[:5]),
                    excerpt=f"Graph impact analysis identified {len(impacted)} dependent/related file(s).",
                    verified=True,
                    verified_by="code_knowledge_graph",
                    relevance_score=0.85,
                )
            )

    if memory and workspace_id and len(evidence) < max_items:
        recalled = memory.retrieve(prompt, workspace_id=workspace_id, top_k=3, index=index)
        for mem_i, entry in enumerate(recalled or [], start=1):
            if len(evidence) >= max_items:
                break
            evidence.append(
                EvidenceItem(
                    id=f"ev-mem-{mem_i}",
                    source_type="project_memory",
                    source_ref=f"memory:{entry.get('category', 'note')}:{entry.get('id', mem_i)}",
                    excerpt=f"{entry.get('title', '')}: {str(entry.get('content', ''))[:220]}",
                    verified=bool(entry.get("verified_fact") or entry.get("source_files")),
                    verified_by="project_memory",
                    relevance_score=0.65,
                )
            )

    return evidence[:max_items], assumptions, missing_info


def build_reasoning_session(
    prompt: str,
    *,
    workspace_id: str | None = None,
    task_id: str | None = None,
    target_files: list[str] | None = None,
    understanding: TaskUnderstanding | None = None,
    onboarding_overview: dict[str, Any] | None = None,
    index: CodebaseIndex | None = None,
    retriever: HybridRetriever | None = None,
    knowledge_graph: CodeKnowledgeGraph | None = None,
    memory: ProjectMemoryManager | None = None,
    explicit_assumptions: list[str] | None = None,
    explicit_missing_info: list[str] | None = None,
    conflicting_evidence: list[str] | None = None,
    explicit_risk_signals: list[str] | None = None,
) -> ReasoningSession:
    """Builds a structured, non-CoT ReasoningSession grounded in real workspace evidence."""
    parsed = understanding or classify_intent(prompt, onboarding_overview)
    classification = classify_reasoning_complexity(
        prompt,
        understanding=parsed,
        onboarding_overview=onboarding_overview,
        target_files=target_files,
        index=index,
        knowledge_graph=knowledge_graph,
        explicit_risk_signals=explicit_risk_signals,
    )

    known_facts, auto_assumptions, auto_missing = collect_workspace_evidence(
        prompt,
        target_files=target_files,
        index=index,
        retriever=retriever,
        knowledge_graph=knowledge_graph,
        memory=memory,
        workspace_id=workspace_id,
    )

    assumptions = list(dict.fromkeys([*auto_assumptions, *(explicit_assumptions or [])]))
    missing_info = list(dict.fromkeys([*auto_missing, *(explicit_missing_info or [])]))
    conflicts = list(dict.fromkeys(conflicting_evidence or []))

    if parsed.primary_task_type in ("feature_implementation", "bug_fixing", "refactoring") and not any(
        f.source_type in ("workspace_file", "rag_hit") for f in known_facts
    ):
        missing_info.append("No matching implementation files grounded yet; inspect workspace before editing.")

    uncertainty = compute_uncertainty(
        known_facts=known_facts,
        assumptions=assumptions,
        missing_info=missing_info,
        conflicting_evidence=conflicts,
        risk_signals=classification.risk_signals,
    )

    initial_decision = ReasoningDecisionSummary(
        decision_id=f"dec-{uuid.uuid4().hex[:8]}",
        stage="intake_and_budgeting",
        selected_option=f"Proceed with {classification.tier} budget ({classification.budget.verification_depth} verification)",
        rationale=(
            f"Classified as {classification.tier} complexity ({classification.task_type}); "
            f"grounded {len(known_facts)} verified fact(s) with {uncertainty.level} uncertainty."
        ),
        alternatives_considered=["Escalate tier immediately", "Fast read-only response"],
        supporting_evidence_ids=[ev.id for ev in known_facts[:4]],
        assumptions_made=assumptions[:3],
        risk_level="high" if classification.requires_human_approval else ("medium" if classification.tier in ("complex", "critical") else "low"),
    )

    safe_summary = sanitize_reasoning_text(
        (
            f"Objective: {parsed.primary_objective}. Tier: {classification.tier} "
            f"(max_tokens={classification.budget.max_tokens}, verification={classification.budget.verification_depth}). "
            f"Grounded {uncertainty.known_facts_count} fact(s), {uncertainty.assumptions_count} assumption(s), "
            f"{uncertainty.missing_info_count} open gap(s). Uncertainty: {uncertainty.level}."
        ),
        max_length=800,
    )

    artifact = ReasoningArtifact(
        artifact_id=f"art-{uuid.uuid4().hex[:10]}",
        objective=parsed.primary_objective,
        constraints=list(parsed.constraints),
        known_facts=known_facts,
        assumptions=assumptions,
        missing_info=missing_info,
        conflicting_evidence=conflicts,
        decisions=[initial_decision],
        uncertainty=uncertainty,
        verification_status="pending",
        safe_summary=safe_summary,
    )

    status: ReasoningStatus = "needs_clarification" if uncertainty.requires_clarification else "active"
    return ReasoningSession(
        session_id=f"rsn-{uuid.uuid4().hex[:12]}",
        workspace_id=workspace_id,
        task_id=task_id,
        prompt_summary=parsed.primary_objective,
        classification=classification,
        artifact=artifact,
        status=status,
    )


def record_reasoning_decision(
    session: ReasoningSession,
    *,
    stage: str,
    selected_option: str,
    rationale: str,
    alternatives_considered: list[str] | None = None,
    supporting_evidence_ids: list[str] | None = None,
    assumptions_made: list[str] | None = None,
    risk_level: Literal["low", "medium", "high", "critical"] = "low",
) -> ReasoningDecisionSummary:
    decision = ReasoningDecisionSummary(
        decision_id=f"dec-{uuid.uuid4().hex[:8]}",
        stage=stage,
        selected_option=selected_option,
        rationale=rationale,
        alternatives_considered=list(alternatives_considered or []),
        supporting_evidence_ids=list(supporting_evidence_ids or []),
        assumptions_made=list(assumptions_made or []),
        risk_level=risk_level,
    )
    session.artifact.decisions.append(decision)
    if assumptions_made:
        for item in assumptions_made:
            cleaned = sanitize_reasoning_text(item, max_length=240)
            if cleaned and cleaned not in session.artifact.assumptions:
                session.artifact.assumptions.append(cleaned)
        session.artifact.uncertainty = compute_uncertainty(
            known_facts=session.artifact.known_facts,
            assumptions=session.artifact.assumptions,
            missing_info=session.artifact.missing_info,
            conflicting_evidence=session.artifact.conflicting_evidence,
            risk_signals=session.classification.risk_signals,
        )
    session.updated_at = utcnow_iso()
    return decision


def finalize_reasoning_session(
    session: ReasoningSession,
    *,
    verification_report: dict[str, Any] | None,
    tests_passed: bool | None,
    changed_files: list[str] | None = None,
) -> ReasoningSession:
    score = float((verification_report or {}).get("score") or 0.0)
    remediation_needed = bool((verification_report or {}).get("remediation_needed"))
    missing = [str(m) for m in ((verification_report or {}).get("missing") or [])]

    if missing:
        for item in missing:
            if item not in session.artifact.missing_info:
                session.artifact.missing_info.append(item)

    if tests_passed is True and score >= 0.75 and not remediation_needed:
        session.artifact.verification_status = "verified"
        session.status = "completed"
    elif tests_passed is False or remediation_needed:
        session.artifact.verification_status = "needs_remediation"
        session.status = "blocked"
    else:
        session.artifact.verification_status = "verified" if score >= 0.5 else "pending"
        session.status = "completed" if score >= 0.5 else "active"

    session.artifact.verification_notes = sanitize_reasoning_text(
        (
            f"Verification score={score:.2f}, tests_passed={tests_passed}, "
            f"changed_files={len(changed_files or [])}, missing={len(missing)}."
        ),
        max_length=400,
    )
    session.artifact.uncertainty = compute_uncertainty(
        known_facts=session.artifact.known_facts,
        assumptions=session.artifact.assumptions,
        missing_info=session.artifact.missing_info,
        conflicting_evidence=session.artifact.conflicting_evidence,
        risk_signals=session.classification.risk_signals,
    )
    session.updated_at = utcnow_iso()
    return session
