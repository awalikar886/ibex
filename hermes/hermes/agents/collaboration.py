from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Literal
import uuid

from hermes.agents.communication import AgentMessageBus
from hermes.agents.contracts import get_agent_profile
from hermes.brain.dag_scheduler import DAGNode, compute_critical_path

WorkflowKind = Literal[
    "full_stack",
    "bug_investigation",
    "security_review",
    "performance_optimization",
    "architecture_design",
]

ConflictType = Literal[
    "concurrent_file_edit",
    "contract_mismatch",
    "architecture_incompatibility",
    "security_rejection",
]


@dataclass(frozen=True)
class TeamWorkflowBlueprint:
    kind: WorkflowKind
    title: str
    description: str
    roles: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "title": self.title,
            "description": self.description,
            "roles": list(self.roles),
        }


TEAM_WORKFLOWS: dict[WorkflowKind, TeamWorkflowBlueprint] = {
    "full_stack": TeamWorkflowBlueprint(
        kind="full_stack",
        title="Full-Stack Development Team",
        description="Requirements -> Architect -> Frontend/Backend/DB -> Integration -> Test -> Review -> Verify",
        roles=(
            "requirements_engineer",
            "architect",
            "database_engineer",
            "backend_engineer",
            "frontend_engineer",
            "coder",
            "tester",
            "reviewer",
            "verifier",
        ),
    ),
    "bug_investigation": TeamWorkflowBlueprint(
        kind="bug_investigation",
        title="Bug Investigation Team",
        description="Investigate -> Reproduce -> RCA -> Fix -> Regression Test -> Independent Verify",
        roles=("debugger", "tester", "coder", "verifier"),
    ),
    "security_review": TeamWorkflowBlueprint(
        kind="security_review",
        title="Security Review Team",
        description="Security Scan -> Threat Analysis -> Dependency Audit -> Permission Review -> Report -> Approval",
        roles=("security", "architect", "reviewer", "verifier"),
    ),
    "performance_optimization": TeamWorkflowBlueprint(
        kind="performance_optimization",
        title="Performance Optimization Team",
        description="Profile -> Bottleneck Analysis -> Optimize -> Before/After Benchmark -> Regression Verification",
        roles=("performance_engineer", "architect", "coder", "tester", "verifier"),
    ),
    "architecture_design": TeamWorkflowBlueprint(
        kind="architecture_design",
        title="Architecture Design Team",
        description="Requirements -> System Architecture -> Database Design -> API Design -> Security -> Independent Review",
        roles=("requirements_engineer", "architect", "database_engineer", "backend_engineer", "security", "reviewer"),
    ),
}


def select_team_for_task(
    *,
    task_type: str,
    complexity_score: float,
    target_files: list[str] | None = None,
    workflow_override: WorkflowKind | None = None,
) -> tuple[WorkflowKind, list[str]]:
    """Complexity-gated specialist selector (never spawns unnecessary agents on trivial tasks)."""
    if workflow_override and workflow_override in TEAM_WORKFLOWS:
        wf = TEAM_WORKFLOWS[workflow_override]
        if complexity_score < 0.35:
            # Trim to minimal focused subset even for overridden blueprint when low-complexity
            minimal = [r for r in wf.roles if r in ("debugger", "backend_engineer", "frontend_engineer", "security", "performance_engineer", "tester", "verifier")]
            return wf.kind, minimal[:3] or list(wf.roles[:3])
        return wf.kind, list(wf.roles)

    low_type = task_type.lower()
    files = target_files or []
    has_fe = any(f.endswith((".tsx", ".ts", ".jsx", ".css")) or "frontend/" in f for f in files)
    has_be = any(f.endswith(".py") or "backend/" in f for f in files)
    has_db = any("models" in f or "alembic" in f or f.endswith(".sql") for f in files)

    if "security" in low_type:
        roles = ["security", "verifier"] if complexity_score < 0.45 else list(TEAM_WORKFLOWS["security_review"].roles)
        return "security_review", roles
    if "perf" in low_type or "optimi" in low_type:
        roles = ["performance_engineer", "tester", "verifier"] if complexity_score < 0.45 else list(TEAM_WORKFLOWS["performance_optimization"].roles)
        return "performance_optimization", roles
    if "debug" in low_type or "bug" in low_type or "fix" in low_type:
        roles = ["debugger", "tester", "verifier"] if complexity_score < 0.5 else ["debugger", "tester", "coder", "reviewer", "verifier"]
        return "bug_investigation", roles
    if "arch" in low_type or "design" in low_type:
        roles = ["architect", "reviewer"] if complexity_score < 0.4 else list(TEAM_WORKFLOWS["architecture_design"].roles)
        return "architecture_design", roles

    # Feature / full-stack: only include specialists whose layers are actually implicated or complexity demands it
    selected: list[str] = []
    if complexity_score >= 0.55:
        selected.extend(["requirements_engineer", "architect"])
    if has_db or complexity_score >= 0.7:
        selected.append("database_engineer")
    if has_be or not files or complexity_score >= 0.5:
        selected.append("backend_engineer")
    if has_fe or complexity_score >= 0.65:
        selected.append("frontend_engineer")
    if complexity_score >= 0.5:
        selected.append("coder")
    selected.extend(["tester", "reviewer", "verifier"] if complexity_score >= 0.45 else ["tester", "verifier"])
    # Preserve order without duplicates
    deduped = list(dict.fromkeys(selected))
    return "full_stack", deduped


def build_team_workflow_dag(
    workflow_kind: WorkflowKind,
    goal: str,
    *,
    target_files: list[str] | None = None,
    complexity_score: float = 0.75,
) -> dict[str, Any]:
    """Builds a dependency-aware acyclic DAG of DAGNodes for a collaborative multi-agent team."""
    kind, roles = select_team_for_task(
        task_type=workflow_kind,
        complexity_score=complexity_score,
        target_files=target_files,
        workflow_override=workflow_kind,
    )
    files = list(target_files or [])
    fe_files = [f for f in files if f.endswith((".tsx", ".ts", ".jsx", ".css")) or "frontend/" in f]
    db_files = [f for f in files if "models" in f or "alembic" in f or f.endswith(".sql")]
    be_files = [f for f in files if f.endswith(".py") and f not in db_files]

    nodes: list[DAGNode] = []
    lead_deps: list[str] = []
    impl_ids: list[str] = []

    def _add_node(nid: str, role: str, title: str, deps: list[str], scoped_files: list[str], priority: int) -> None:
        prof = get_agent_profile(role)
        nodes.append(
            DAGNode(
                id=nid,
                title=title,
                description=f"{prof.responsibility} Goal: {goal[:240]}",
                agent_role=prof.role,  # type: ignore[arg-type]
                capability=prof.primary_capability,
                depends_on=deps,
                target_files=scoped_files,
                priority=priority,
                permissions_required=[prof.permission_tier],
                verification_criteria=list(prof.evaluation_criteria),
            )
        )

    step_num = 1
    # Upstream analysis / design roles run sequentially
    for role in roles:
        if role in ("requirements_engineer", "architect", "security", "performance_engineer") and step_num <= 2:
            nid = f"team-{step_num}-{role}"
            _add_node(nid, role, f"{role.replace('_', ' ').title()}: Analyze & Design", list(lead_deps), [], 120 - step_num * 5)
            lead_deps = [nid]
            step_num += 1

    # Parallel domain implementation / diagnosis roles (file-disjoint where possible)
    parallel_roles = ("database_engineer", "backend_engineer", "frontend_engineer", "debugger")
    for role in roles:
        if any(n.agent_role == role for n in nodes):
            continue
        if role in parallel_roles:
            nid = f"team-{step_num}-{role}"
            scoped = db_files if role == "database_engineer" else (fe_files if role == "frontend_engineer" else be_files)
            _add_node(nid, role, f"{role.replace('_', ' ').title()}: Execute", list(lead_deps), scoped, 100 - step_num * 3)
            impl_ids.append(nid)
            step_num += 1

    # Integration & sequential QA / Verification gate
    downstream_deps = impl_ids or lead_deps
    for role in roles:
        if any(n.agent_role == role for n in nodes):
            continue
        nid = f"team-{step_num}-{role}"
        scoped = [] if role in ("tester", "reviewer", "verifier", "documentation") else files
        _add_node(nid, role, f"{role.replace('_', ' ').title()}: Verify & Finalize", list(downstream_deps), scoped, 90 - step_num * 3)
        downstream_deps = [nid]
        step_num += 1

    cp = compute_critical_path(nodes)
    return {
        "workflow_kind": kind,
        "selected_roles": roles,
        "critical_path": cp,
        "nodes": [n.to_dict() for n in nodes],
    }


@dataclass
class AgentProposal:
    agent_role: str
    proposal_id: str
    summary: str
    target_files: list[str] = field(default_factory=list)
    api_contracts: dict[str, Any] = field(default_factory=dict)  # e.g. {"/users": ["id", "email"]}
    architecture_choice: str = ""
    tests_passed: bool = False
    security_rejected: bool = False
    security_reason: str = ""
    requirement_coverage: float = 1.0  # 0.0..1.0
    evidence: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "agent_role": self.agent_role,
            "proposal_id": self.proposal_id,
            "summary": self.summary,
            "target_files": list(self.target_files),
            "api_contracts": dict(self.api_contracts),
            "architecture_choice": self.architecture_choice,
            "tests_passed": self.tests_passed,
            "security_rejected": self.security_rejected,
            "security_reason": self.security_reason,
            "requirement_coverage": round(self.requirement_coverage, 3),
            "evidence": list(self.evidence),
        }


@dataclass
class AgentConflict:
    conflict_id: str
    conflict_type: ConflictType
    involved_agents: list[str]
    affected_files: list[str]
    description: str
    options: list[AgentProposal]

    def to_dict(self) -> dict[str, Any]:
        return {
            "conflict_id": self.conflict_id,
            "conflict_type": self.conflict_type,
            "involved_agents": list(self.involved_agents),
            "affected_files": list(self.affected_files),
            "description": self.description,
            "options": [o.to_dict() for o in self.options],
        }


@dataclass
class ConflictResolutionResult:
    conflict_id: str
    conflict_type: ConflictType
    resolved: bool
    chosen_proposal_id: str | None
    chosen_agent_role: str | None
    resolution_strategy: str
    requires_approval: bool
    rationale: str
    audit_timestamp: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())

    def to_dict(self) -> dict[str, Any]:
        return {
            "conflict_id": self.conflict_id,
            "conflict_type": self.conflict_type,
            "resolved": self.resolved,
            "chosen_proposal_id": self.chosen_proposal_id,
            "chosen_agent_role": self.chosen_agent_role,
            "resolution_strategy": self.resolution_strategy,
            "requires_approval": self.requires_approval,
            "rationale": self.rationale,
            "audit_timestamp": self.audit_timestamp,
        }


def detect_agent_conflicts(proposals: list[AgentProposal]) -> list[AgentConflict]:
    """Detects concurrent file edits, API contract mismatches, architecture incompatibility, and security rejections."""
    conflicts: list[AgentConflict] = []

    # 1. Security rejection blockers
    sec_rejects = [p for p in proposals if p.security_rejected]
    if sec_rejects:
        conflicts.append(
            AgentConflict(
                conflict_id=f"conf-sec-{uuid.uuid4().hex[:8]}",
                conflict_type="security_rejection",
                involved_agents=[p.agent_role for p in proposals],
                affected_files=sorted({f for p in proposals for f in p.target_files}),
                description="; ".join(p.security_reason or p.summary for p in sec_rejects),
                options=proposals,
            )
        )

    # 2. Concurrent file modification collision across different agent roles
    file_owners: dict[str, list[AgentProposal]] = {}
    for p in proposals:
        for fp in p.target_files:
            file_owners.setdefault(fp, []).append(p)
    for fp, props in sorted(file_owners.items()):
        if len({p.agent_role for p in props}) > 1:
            conflicts.append(
                AgentConflict(
                    conflict_id=f"conf-file-{uuid.uuid4().hex[:8]}",
                    conflict_type="concurrent_file_edit",
                    involved_agents=[p.agent_role for p in props],
                    affected_files=[fp],
                    description=f"Multiple agents ({', '.join(p.agent_role for p in props)}) target `{fp}` concurrently.",
                    options=props,
                )
            )

    # 3. API contract schema disagreements across agents sharing an endpoint path
    endpoint_schemas: dict[str, list[tuple[AgentProposal, Any]]] = {}
    for p in proposals:
        for ep, schema in p.api_contracts.items():
            endpoint_schemas.setdefault(ep, []).append((p, schema))
    for ep, entries in sorted(endpoint_schemas.items()):
        serialized = {str(s) for _, s in entries}
        if len(serialized) > 1:
            opts = [p for p, _ in entries]
            conflicts.append(
                AgentConflict(
                    conflict_id=f"conf-api-{uuid.uuid4().hex[:8]}",
                    conflict_type="contract_mismatch",
                    involved_agents=[p.agent_role for p in opts],
                    affected_files=sorted({f for p in opts for f in p.target_files}),
                    description=f"Conflicting API contracts declared for `{ep}` across collaborating agents.",
                    options=opts,
                )
            )

    # 4. Architecture choice incompatibility
    choices = {p.architecture_choice.strip().lower(): p for p in proposals if p.architecture_choice.strip()}
    if len(choices) > 1:
        conflicts.append(
            AgentConflict(
                conflict_id=f"conf-arch-{uuid.uuid4().hex[:8]}",
                conflict_type="architecture_incompatibility",
                involved_agents=[p.agent_role for p in proposals if p.architecture_choice.strip()],
                affected_files=sorted({f for p in proposals for f in p.target_files}),
                description=f"Incompatible architecture proposals: {', '.join(choices.keys())}.",
                options=[p for p in proposals if p.architecture_choice.strip()],
            )
        )

    return conflicts


def resolve_conflict_by_evidence(
    conflict: AgentConflict,
    *,
    bus: AgentMessageBus | None = None,
) -> ConflictResolutionResult:
    """Resolves disagreements strictly via Security -> Verified Tests -> Requirements/Evidence (never majority vote)."""
    if conflict.conflict_type == "security_rejection":
        safe_opts = [o for o in conflict.options if not o.security_rejected and o.agent_role not in ("security", "reviewer")]
        # Prefer explicit remediation / security-safe rejection over unsafe code
        res = ConflictResolutionResult(
            conflict_id=conflict.conflict_id,
            conflict_type=conflict.conflict_type,
            resolved=False if not safe_opts else True,
            chosen_proposal_id=None,
            chosen_agent_role="security",
            resolution_strategy="security_policy_veto",
            requires_approval=True,
            rationale=f"Security constraint blocks unsafe proposal: {conflict.description}. Remediate before merge.",
        )
        if bus:
            bus.send(
                sender="conflict_resolver",
                receiver="planner",
                message_type="conflict_resolution",
                payload={"conflict_id": res.conflict_id, "chosen_option": res.resolution_strategy, "rationale": res.rationale},
            )
        return res

    # Rank non-rejected options strictly by verified test success -> requirement coverage -> concrete evidence count
    eligible = [o for o in conflict.options if not o.security_rejected]
    if not eligible:
        return ConflictResolutionResult(
            conflict_id=conflict.conflict_id,
            conflict_type=conflict.conflict_type,
            resolved=False,
            chosen_proposal_id=None,
            chosen_agent_role=None,
            resolution_strategy="escalated_no_safe_candidate",
            requires_approval=True,
            rationale="No candidate satisfied security constraints.",
        )

    def _score(p: AgentProposal) -> tuple[int, float, int, int]:
        return (
            1 if p.tests_passed else 0,
            float(p.requirement_coverage),
            len(p.evidence),
            1 if p.agent_role in ("architect", "backend_engineer", "database_engineer") else 0,
        )

    ranked = sorted(eligible, key=_score, reverse=True)
    winner = ranked[0]
    tie = len(ranked) > 1 and _score(ranked[0])[:3] == _score(ranked[1])[:3]
    needs_approval = tie or conflict.conflict_type == "architecture_incompatibility"

    strategy = (
        "serialize_locked_edits_by_evidence"
        if conflict.conflict_type == "concurrent_file_edit"
        else ("evidence_and_test_precedence" if not tie else "human_approval_tiebreak")
    )
    rationale = (
        f"Selected `{winner.agent_role}` ({winner.proposal_id}): tests_passed={winner.tests_passed}, "
        f"req_coverage={winner.requirement_coverage:.2f}, evidence_count={len(winner.evidence)}."
    )
    if tie:
        rationale += " Equal evidence score across options; human approval required."

    res = ConflictResolutionResult(
        conflict_id=conflict.conflict_id,
        conflict_type=conflict.conflict_type,
        resolved=not tie,
        chosen_proposal_id=winner.proposal_id,
        chosen_agent_role=winner.agent_role,
        resolution_strategy=strategy,
        requires_approval=needs_approval,
        rationale=rationale,
    )
    if bus:
        bus.send(
            sender="conflict_resolver",
            receiver=winner.agent_role,
            message_type="conflict_resolution",
            payload={"conflict_id": res.conflict_id, "chosen_option": winner.proposal_id, "rationale": res.rationale},
        )
    return res
