from __future__ import annotations

from dataclasses import dataclass, field
import json
from pathlib import Path, PurePosixPath
from typing import Any

from hermes.brain.dag_scheduler import DAGNode, compute_critical_path, detect_dag_cycle
from hermes.brain.intent import TaskUnderstanding
from hermes.intelligence.indexer import CodebaseIndex
from hermes.intelligence.knowledge_graph import CodeKnowledgeGraph
from hermes.intelligence.retrieval import HybridRetriever
from hermes.prompts import PLANNER_SYSTEM_PROMPT
from hermes.types import Capability, LLMClientProtocol

VALID_CAPABILITIES: set[str] = {
    "reasoning",
    "planning",
    "coding",
    "debugging",
    "code_review",
    "documentation",
    "vision",
    "tool_calling",
}

VALID_AGENT_ROLES: set[str] = {
    "research",
    "architect",
    "architecture",
    "coding",
    "coder",
    "debugging",
    "debugger",
    "testing",
    "tester",
    "code_review",
    "reviewer",
    "security",
    "documentation",
}

_SENSITIVE_MARKERS = (".env", "id_rsa", "id_ed25519", ".pem", ".key", "secrets")


def _extract_json(text: str) -> dict[str, Any] | None:
    stripped = text.strip()
    if stripped.startswith("```"):
        lines = stripped.splitlines()
        if len(lines) >= 2:
            stripped = "\n".join(lines[1:-1] if lines[-1].strip() == "```" else lines[1:]).strip()
    start = stripped.find("{")
    end = stripped.rfind("}")
    if start == -1 or end == -1 or end <= start:
        return None
    try:
        parsed = json.loads(stripped[start : end + 1])
        return parsed if isinstance(parsed, dict) else None
    except json.JSONDecodeError:
        return None


def _normalize_capability(raw: str | None) -> Capability:
    if raw and raw in VALID_CAPABILITIES:
        return raw  # type: ignore[return-value]
    return "coding"


def validate_workspace_paths(
    proposed_paths: list[str],
    root_path: str | Path,
) -> tuple[list[str], list[str]]:
    """Rejects path traversals, absolute host paths, drive prefixes, and secret files proposed by LLMs."""
    valid: list[str] = []
    rejected: list[str] = []
    root_resolved = Path(root_path).resolve()

    for raw in proposed_paths:
        s = str(raw or "").strip().replace("\\", "/")
        if not s:
            continue
        if s.startswith("/") or ":" in s or s.startswith("~"):
            rejected.append(str(raw))
            continue
        parts = PurePosixPath(s).parts
        if ".." in parts:
            rejected.append(str(raw))
            continue
        low = s.lower()
        if any(m in low for m in _SENSITIVE_MARKERS):
            rejected.append(str(raw))
            continue
        try:
            candidate = (root_resolved / s).resolve()
            candidate.relative_to(root_resolved)
        except Exception:
            rejected.append(str(raw))
            continue
        clean_rel = "/".join(p for p in parts if p not in (".", ""))
        if clean_rel and clean_rel not in valid:
            valid.append(clean_rel)
    return valid, rejected


def _break_cycles_safely(nodes: list[DAGNode]) -> list[DAGNode]:
    id_order = {n.id: idx for idx, n in enumerate(nodes)}
    for n in nodes:
        n.depends_on = [d for d in n.depends_on if d in id_order and id_order[d] < id_order[n.id]]
    if detect_dag_cycle(nodes):
        for idx, n in enumerate(nodes):
            n.depends_on = [nodes[idx - 1].id] if idx > 0 else []
    return nodes


@dataclass
class ExecutionPlanSpec:
    task_id: str
    user_requirement: str
    task_category: str
    complexity_estimate: dict[str, Any]
    required_agents: list[str]
    affected_files: list[str]
    dependencies: dict[str, list[str]]
    steps: list[DAGNode]
    risk_level: str
    required_permissions: list[str]
    expected_outputs: list[str]
    verification_criteria: list[str]
    rejected_paths: list[str] = field(default_factory=list)
    critical_path: list[str] = field(default_factory=list)
    analysis: str = ""
    fast_path: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "task_id": self.task_id,
            "user_requirement": self.user_requirement,
            "task_category": self.task_category,
            "complexity_estimate": self.complexity_estimate,
            "required_agents": self.required_agents,
            "affected_files": self.affected_files,
            "dependencies": self.dependencies,
            "steps": [s.to_dict() for s in self.steps],
            "risk_level": self.risk_level,
            "required_permissions": self.required_permissions,
            "expected_outputs": self.expected_outputs,
            "verification_criteria": self.verification_criteria,
            "rejected_paths": self.rejected_paths,
            "critical_path": self.critical_path,
            "analysis": self.analysis,
            "fast_path": self.fast_path,
        }


class StructuredPlanner:
    """Module 1 & 4: Context-grounded hierarchical planner with workspace path sanitization & critical-path DAGs."""

    @staticmethod
    def select_complexity_budget(understanding: TaskUnderstanding) -> dict[str, Any]:
        lvl = understanding.complexity.level
        if lvl == "low":
            return {"max_concurrency": 1, "verification_depth": "light", "max_fix_iterations": 1, "timeout_multiplier": 0.6}
        if lvl == "medium":
            return {"max_concurrency": 2, "verification_depth": "standard", "max_fix_iterations": 2, "timeout_multiplier": 1.0}
        if lvl == "high":
            return {"max_concurrency": 3, "verification_depth": "thorough", "max_fix_iterations": 3, "timeout_multiplier": 1.3}
        return {"max_concurrency": 4, "verification_depth": "thorough", "max_fix_iterations": 3, "timeout_multiplier": 1.6}

    async def build_plan(
        self,
        *,
        task_id: str,
        prompt: str,
        root_path: str,
        understanding: TaskUnderstanding,
        index: CodebaseIndex,
        retriever: HybridRetriever,
        kg: CodeKnowledgeGraph,
        workspace_context: str,
        llm: LLMClientProtocol,
        resume_nodes: list[dict[str, Any]] | None = None,
    ) -> ExecutionPlanSpec:
        if resume_nodes:
            nodes: list[DAGNode] = []
            rejected_all: list[str] = []
            for item in resume_nodes:
                valid_tf, bad_tf = validate_workspace_paths([str(f) for f in (item.get("target_files") or [])], root_path)
                rejected_all.extend(bad_tf)
                nodes.append(
                    DAGNode(
                        id=str(item.get("id") or f"step-{len(nodes) + 1}"),
                        title=str(item.get("title") or "Resume task"),
                        description=str(item.get("description") or ""),
                        agent_role=item.get("agent_role") or "coding",
                        capability=_normalize_capability(item.get("capability")),
                        depends_on=[str(d) for d in (item.get("depends_on") or [])],
                        target_files=valid_tf,
                        status=item.get("status") if item.get("status") != "in_progress" else "pending",
                    )
                )
            crit = compute_critical_path(nodes)
            return ExecutionPlanSpec(
                task_id=task_id,
                user_requirement=prompt,
                task_category=understanding.primary_task_type,
                complexity_estimate=understanding.complexity.to_dict(),
                required_agents=list(understanding.recommended_agents),
                affected_files=sorted({f for n in nodes for f in n.target_files}),
                dependencies={n.id: list(n.depends_on) for n in nodes},
                steps=nodes,
                risk_level="medium",
                required_permissions=["read", "write", "test"],
                expected_outputs=["Resumed subtask outputs"],
                verification_criteria=list(understanding.acceptance_criteria),
                rejected_paths=rejected_all,
                critical_path=crit,
            )

        p_low = prompt.lower()
        can_fast_plan = (
            understanding.primary_task_type in ("project_research", "documentation")
            and len(understanding.requirements) <= 2
            and not any(
                kw in p_low
                for kw in ("write", "edit", "modify", "fix", "create", "implement", "refactor", "test", "build", "update", "delete", "rbac", "password")
            )
        )
        if can_fast_plan:
            cap: Capability = "reasoning" if understanding.primary_task_type == "project_research" else "documentation"
            nodes = [
                DAGNode(
                    id="step-1",
                    title="Research codebase & answer directly",
                    description=prompt,
                    agent_role="research",
                    capability=cap,
                    priority=120,
                    permissions_required=["read"],
                    verification_criteria=["Cite verified file paths and symbols"],
                )
            ]
            crit = compute_critical_path(nodes)
            return ExecutionPlanSpec(
                task_id=task_id,
                user_requirement=prompt,
                task_category=understanding.primary_task_type,
                complexity_estimate=understanding.complexity.to_dict(),
                required_agents=["manager", "research", "verifier"],
                affected_files=[],
                dependencies={"step-1": []},
                steps=nodes,
                risk_level="low",
                required_permissions=["read"],
                expected_outputs=["Source-attributed answer"],
                verification_criteria=list(understanding.acceptance_criteria),
                critical_path=crit,
                fast_path=True,
            )

        # Ground planner with Phase 2 RAG hits & GraphRAG impact
        rag_res = retriever.search(prompt, token_budget=2400, top_k=6, mode="hybrid_graph")
        cand_files = sorted({h["file_path"] for h in rag_res.get("hits") or []})
        graph_impact = kg.impact_analysis(cand_files, max_hops=2) if cand_files else {}

        plan_resp = await llm.complete(
            capability="planning",
            messages=[
                {"role": "system", "content": PLANNER_SYSTEM_PROMPT},
                {
                    "role": "user",
                    "content": (
                        f"User Request:\n{prompt}\n\n"
                        f"Task Analysis:\n{json.dumps(understanding.to_dict())}\n\n"
                        f"Candidate Files (RAG):\n{json.dumps(cand_files)}\n"
                        f"Graph Impact:\n{json.dumps(graph_impact)[:2000]}\n\n"
                        f"Workspace Context:\n{workspace_context[:4500]}"
                    ),
                },
            ],
            temperature=0.1,
        )
        parsed_plan = _extract_json(plan_resp.content) or {}
        raw_steps = parsed_plan.get("steps") or parsed_plan.get("nodes") or []

        nodes = []
        rejected_paths: list[str] = []
        for idx, item in enumerate(raw_steps, start=1):
            if not isinstance(item, dict):
                continue
            valid_tf, bad_tf = validate_workspace_paths([str(f) for f in (item.get("target_files") or [])], root_path)
            rejected_paths.extend(bad_tf)
            raw_role = str(item.get("agent_role") or "coding")
            if raw_role not in VALID_AGENT_ROLES:
                raw_role = "coding"
            nid = str(item.get("id") or f"step-{idx}")
            nodes.append(
                DAGNode(
                    id=nid,
                    title=str(item.get("title") or f"Step {idx}"),
                    description=str(item.get("description") or item.get("title") or prompt),
                    agent_role=raw_role,  # type: ignore[arg-type]
                    capability=_normalize_capability(item.get("capability")),
                    depends_on=[str(d) for d in (item.get("depends_on") or [])],
                    target_files=valid_tf,
                    priority=int(item.get("priority") or (120 - idx * 5)),
                    parent_task_id=str(item.get("parent_task_id")) if item.get("parent_task_id") else None,
                    permissions_required=["read", "write"] if raw_role in ("coding", "coder", "debugging", "tester") else ["read"],
                    verification_criteria=[str(c) for c in (item.get("verification_criteria") or [])] or [f"Step '{item.get('title') or nid}' produces verified output"],
                )
            )

        if not nodes:
            nodes = self._hierarchical_fallback_dag(prompt, understanding, cand_files)

        nodes = _break_cycles_safely(nodes)
        crit = compute_critical_path(nodes)
        all_files = sorted({f for n in nodes for f in n.target_files} | set(cand_files[:5]))
        perms = sorted({p for n in nodes for p in n.permissions_required}) or ["read"]
        risk = "high" if understanding.complexity.security_implications else (
            "medium" if any(n.agent_role in ("coding", "coder", "tester", "debugging") for n in nodes) else "low"
        )
        return ExecutionPlanSpec(
            task_id=task_id,
            user_requirement=prompt,
            task_category=understanding.primary_task_type,
            complexity_estimate=understanding.complexity.to_dict(),
            required_agents=list(understanding.recommended_agents),
            affected_files=all_files,
            dependencies={n.id: list(n.depends_on) for n in nodes},
            steps=nodes,
            risk_level=risk,
            required_permissions=perms,
            expected_outputs=[n.title for n in nodes],
            verification_criteria=list(understanding.acceptance_criteria),
            rejected_paths=rejected_paths,
            critical_path=crit,
            analysis=str(parsed_plan.get("analysis") or ""),
            fast_path=False,
        )

    @staticmethod
    def _hierarchical_fallback_dag(
        prompt: str,
        understanding: TaskUnderstanding,
        candidate_files: list[str],
    ) -> list[DAGNode]:
        """Decomposes multi-requirement prompts into a dependency-aware hierarchical DAG."""
        reqs = understanding.requirements or [prompt]
        nodes: list[DAGNode] = [
            DAGNode(
                id="step-1",
                title="Analyze existing modules & graph impact",
                description=f"Inspect architecture and impacted symbols for: {prompt[:200]}",
                agent_role="research",
                capability="reasoning",
                priority=120,
                permissions_required=["read"],
            )
        ]
        impl_ids: list[str] = []
        for idx, req in enumerate(reqs[:4], start=1):
            nid = f"step-impl-{idx}"
            tf = [candidate_files[idx - 1]] if idx - 1 < len(candidate_files) else []
            nodes.append(
                DAGNode(
                    id=nid,
                    title=f"Implement: {req[:64]}",
                    description=req,
                    agent_role="coding",
                    capability="coding",
                    depends_on=["step-1"],
                    target_files=tf,
                    parent_task_id="impl-group",
                    priority=110 - idx * 5,
                    permissions_required=["read", "write"],
                )
            )
            impl_ids.append(nid)

        if "testing" in understanding.recommended_agents or impl_ids:
            nodes.append(
                DAGNode(
                    id="step-test",
                    title="Generate & execute verification tests",
                    description="Run unit/integration tests and verify zero regressions.",
                    agent_role="testing",
                    capability="debugging",
                    depends_on=impl_ids or ["step-1"],
                    priority=95,
                    permissions_required=["read", "test"],
                )
            )
        return nodes
