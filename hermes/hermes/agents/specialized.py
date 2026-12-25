from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
import json
from typing import Any

from hermes.brain.algorithms import (
    LoopDetector,
    analyze_change_impact,
    assess_operation_risk,
    evaluate_completion,
)
from hermes.brain.dag_scheduler import DAGNode
from hermes.brain.intent import AgentRole, TaskUnderstanding
from hermes.intelligence.indexer import CodebaseIndex
from hermes.intelligence.retrieval import HybridRetriever
from hermes.memory import ProjectMemoryManager
from hermes.prompts import TOOL_SCHEMAS
from hermes.types import LLMClientProtocol, ToolExecutor


@dataclass
class AgentMessage:
    sender: AgentRole
    recipient: AgentRole
    kind: str
    payload: dict[str, Any]
    created_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())

    def to_dict(self) -> dict[str, Any]:
        return {
            "sender": self.sender,
            "recipient": self.recipient,
            "kind": self.kind,
            "payload": self.payload,
            "created_at": self.created_at,
        }


@dataclass
class SharedExecutionContext:
    run_id: str
    prompt: str
    root_path: str
    understanding: TaskUnderstanding
    onboarding: dict[str, Any]
    index: CodebaseIndex
    retriever: HybridRetriever
    memory: ProjectMemoryManager
    workspace_id: str | None = None
    dag_nodes: list[DAGNode] = field(default_factory=list)
    changed_files: list[str] = field(default_factory=list)
    diffs_by_file: dict[str, str] = field(default_factory=dict)
    test_results: list[dict[str, Any]] = field(default_factory=list)
    review_findings: list[dict[str, Any]] = field(default_factory=list)
    security_findings: list[dict[str, Any]] = field(default_factory=list)
    architecture_report: dict[str, Any] = field(default_factory=dict)
    browser_results: dict[str, Any] | None = None
    agent_messages: list[AgentMessage] = field(default_factory=list)
    followup_queue: list[str] = field(default_factory=list)
    loop_detector: LoopDetector = field(default_factory=LoopDetector)

    def post(self, sender: AgentRole, recipient: AgentRole, kind: str, payload: dict[str, Any]) -> None:
        self.agent_messages.append(AgentMessage(sender=sender, recipient=recipient, kind=kind, payload=payload))


def _extract_json(text: str) -> dict[str, Any] | list[Any] | None:
    stripped = text.strip()
    if stripped.startswith("```"):
        lines = stripped.splitlines()
        if len(lines) >= 2:
            stripped = "\n".join(lines[1:-1] if lines[-1].strip() == "```" else lines[1:]).strip()
    for open_c, close_c in (("{", "}"), ("[", "]")):
        s = stripped.find(open_c)
        e = stripped.rfind(close_c)
        if s != -1 and e > s:
            try:
                return json.loads(stripped[s : e + 1])
            except json.JSONDecodeError:
                pass
    return None


class BaseSpecializedAgent:
    role: AgentRole = "manager"

    def __init__(self, llm: LLMClientProtocol, tools: ToolExecutor) -> None:
        self.llm = llm
        self.tools = tools

    async def execute_tool_with_guard(
        self,
        ctx: SharedExecutionContext,
        tool_name: str,
        arguments: dict[str, Any],
        step_id: str | None = None,
    ) -> dict[str, Any]:
        target_files = [str(arguments["path"])] if "path" in arguments else []
        impact = analyze_change_impact(ctx.index, target_files) if target_files else None
        risk = assess_operation_risk(tool_name, arguments, impact.risk_score if impact else 0.0)
        if risk.blocked:
            return {"error": risk.block_reason or "Operation blocked by security policy", "blocked": True}

        result = await self.tools(tool_name, arguments, step_id)
        loop = ctx.loop_detector.record_tool_call(tool_name, arguments, result)
        if loop.loop_detected:
            result = dict(result)
            result["loop_warning"] = loop.reason
        if tool_name in ("write_file", "apply_patch") and "error" not in result:
            p = result.get("path") or arguments.get("path")
            if p and p not in ctx.changed_files:
                ctx.changed_files.append(p)
            if result.get("diff") and p:
                ctx.diffs_by_file[p] = result["diff"]
        return result


class PlannerAgent(BaseSpecializedAgent):
    role: AgentRole = "planner"

    async def create_dag(self, ctx: SharedExecutionContext) -> list[DAGNode]:
        retrieved = ctx.retriever.search(ctx.prompt, token_budget=2500, top_k=8)
        mem = ctx.memory.retrieve(ctx.prompt, workspace_id=ctx.workspace_id, top_k=4, index=ctx.index)
        planner_prompt = (
            "You are Fox Planner Agent. Decompose the user task into a valid DAG JSON object:\n"
            '{"nodes": [{"id": "n1", "title": "...", "description": "...", "agent_role": "research|coding|debugging|testing|architecture|security|code_review", '
            '"capability": "planning|reasoning|coding|debugging|code_review|documentation", "depends_on": [], "target_files": []}]}\n'
            "Only create essential nodes (2-6). Independent tasks that edit different files may share the same dependencies for parallel execution."
        )
        user_payload = json.dumps(
            {
                "objective": ctx.understanding.primary_objective,
                "intent": ctx.understanding.to_dict(),
                "stack": ctx.onboarding.get("frameworks", []),
                "top_files": [h["file_path"] for h in retrieved["hits"]],
                "relevant_memory": [m["title"] for m in mem],
            }
        )
        resp = await self.llm.complete(
            capability="planning",
            messages=[
                {"role": "system", "content": planner_prompt},
                {"role": "user", "content": user_payload},
            ],
            temperature=0.1,
        )
        parsed = _extract_json(resp.content)
        raw_nodes = parsed.get("nodes") if isinstance(parsed, dict) else (parsed if isinstance(parsed, list) else [])
        nodes: list[DAGNode] = []
        valid_roles = {"research", "coding", "debugging", "testing", "architecture", "security", "code_review"}
        valid_caps = {"planning", "reasoning", "coding", "debugging", "code_review", "documentation"}
        for idx, item in enumerate(raw_nodes or [], start=1):
            if not isinstance(item, dict):
                continue
            role = str(item.get("agent_role") or "coding")
            if role not in valid_roles:
                role = "coding"
            cap = str(item.get("capability") or "coding")
            if cap not in valid_caps:
                cap = "coding"
            nid = str(item.get("id") or f"step-{idx}")
            nodes.append(
                DAGNode(
                    id=nid,
                    title=str(item.get("title") or f"Task {idx}"),
                    description=str(item.get("description") or item.get("title") or ""),
                    agent_role=role,  # type: ignore[arg-type]
                    capability=cap,  # type: ignore[arg-type]
                    depends_on=[str(d) for d in (item.get("depends_on") or []) if str(d) != nid],
                    target_files=[str(f) for f in (item.get("target_files") or [])],
                )
            )
        if not nodes:
            nodes = self._deterministic_fallback_dag(ctx)
        ctx.dag_nodes = nodes
        ctx.post("planner", "manager", "dag_created", {"node_count": len(nodes)})
        return nodes

    @staticmethod
    def _deterministic_fallback_dag(ctx: SharedExecutionContext) -> list[DAGNode]:
        roles = set(ctx.understanding.recommended_agents)
        nodes: list[DAGNode] = []
        if "architecture" in roles or "research" in roles:
            nodes.append(
                DAGNode(
                    id="step-1",
                    title="Analyze codebase & dependencies",
                    description="Inspect architecture, symbols, and relevant code chunks.",
                    agent_role="architecture" if "architecture" in roles else "research",
                    capability="reasoning",
                )
            )
        if "coding" in roles:
            nodes.append(
                DAGNode(
                    id="step-2",
                    title="Implement requested changes",
                    description=ctx.understanding.primary_objective,
                    agent_role="coding",
                    capability="coding",
                    depends_on=["step-1"] if nodes else [],
                )
            )
        if "testing" in roles:
            nodes.append(
                DAGNode(
                    id="step-3",
                    title="Run & verify tests",
                    description="Execute project test suite and validate changes.",
                    agent_role="testing",
                    capability="debugging",
                    depends_on=[nodes[-1].id] if nodes else [],
                )
            )
        if not nodes:
            nodes.append(
                DAGNode(
                    id="step-1",
                    title="Inspect & report",
                    description=ctx.understanding.primary_objective,
                    agent_role="research",
                    capability="reasoning",
                )
            )
        return nodes


class WorkerRoleAgent(BaseSpecializedAgent):
    def __init__(self, role: AgentRole, llm: LLMClientProtocol, tools: ToolExecutor) -> None:
        super().__init__(llm, tools)
        self.role = role

    async def execute_node(
        self,
        ctx: SharedExecutionContext,
        node: DAGNode,
        *,
        max_turns: int = 8,
    ) -> dict[str, Any]:
        retrieved = ctx.retriever.search(
            f"{node.title} {node.description}",
            focus_files=node.target_files,
            token_budget=3500,
            top_k=8,
        )
        mem = ctx.memory.retrieve(node.description, workspace_id=ctx.workspace_id, top_k=3, index=ctx.index)
        context_block = json.dumps(
            {
                "role": self.role,
                "task": node.to_dict(),
                "acceptance_criteria": ctx.understanding.acceptance_criteria,
                "retrieved_snippets": [
                    {
                        "file": h["file_path"],
                        "lines": f"{h['start_line']}-{h['end_line']}",
                        "symbol": h["symbol_name"],
                        "score": h["score"],
                        "text": h["text"][:1400],
                    }
                    for h in retrieved["hits"]
                ],
                "memory": [{"title": m["title"], "content": m["content"]} for m in mem],
                "circular_dependencies": ctx.index.circular_dependencies[:5],
            }
        )

        system_msg = (
            f"You are Fox {self.role.upper()} Agent working autonomously in workspace '{ctx.root_path}'. "
            "Use the provided tools for real file reads, exact apply_patch edits, searches, and tests. "
            "Never invent unverified results or skip verification. Follow up with concise factual summary."
        )
        messages: list[dict[str, Any]] = [
            {"role": "system", "content": system_msg},
            {"role": "user", "content": context_block},
        ]

        last_text = ""
        for _turn in range(max_turns):
            resp = await self.llm.complete(
                capability="tool_calling" if _turn == 0 else node.capability,
                messages=messages,
                tools=TOOL_SCHEMAS,
                temperature=0.15,
            )
            last_text = resp.content
            if not resp.tool_calls:
                break

            messages.append(
                {
                    "role": "assistant",
                    "content": resp.content or "",
                    "tool_calls": [
                        {
                            "id": tc.id,
                            "type": "function",
                            "function": {"name": tc.name, "arguments": json.dumps(tc.arguments)},
                        }
                        for tc in resp.tool_calls
                    ],
                }
            )
            for tc in resp.tool_calls:
                res = await self.execute_tool_with_guard(ctx, tc.name, tc.arguments, node.id)
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": tc.id,
                        "name": tc.name,
                        "content": json.dumps(res)[:8000],
                    }
                )
                if res.get("loop_warning"):
                    messages.append(
                        {"role": "system", "content": f"LOOP GUARD: {res['loop_warning']}. Change strategy immediately or stop."}
                    )

        ctx.post(self.role, "manager", "node_completed", {"node_id": node.id, "summary": last_text[:500]})
        return {"summary": last_text, "changed_files": list(ctx.changed_files)}


class SecurityAgent(BaseSpecializedAgent):
    role: AgentRole = "security"

    SECRET_RE_PATTERNS = (
        ("hardcoded_secret", r'(?:api[_-]?key|secret|password)\s*=\s*["\'][A-Za-z0-9_\-]{12,}["\']'),
        ("unsafe_eval", r"\beval\s*\("),
        ("shell_injection", r"subprocess\.(?:run|Popen)\([^)]*shell\s*=\s*True"),
    )

    def audit_files(self, ctx: SharedExecutionContext, files: list[str]) -> list[dict[str, Any]]:
        import re

        findings: list[dict[str, Any]] = []
        for fp in files:
            text = ctx.index.file_texts.get(fp, "")
            if not text:
                continue
            for kind, pat in self.SECRET_RE_PATTERNS:
                for m in re.finditer(pat, text, re.I):
                    line_no = text[: m.start()].count("\n") + 1
                    findings.append(
                        {
                            "file": fp,
                            "line": line_no,
                            "kind": kind,
                            "severity": "high" if kind == "hardcoded_secret" else "medium",
                        }
                    )
        ctx.security_findings = findings
        ctx.post("security", "manager", "security_audit", {"finding_count": len(findings)})
        return findings


class ArchitectureAgent(BaseSpecializedAgent):
    role: AgentRole = "architecture"

    def evaluate(self, ctx: SharedExecutionContext) -> dict[str, Any]:
        dep_summary = ctx.index.dependency_graph_summary()
        cycles = dep_summary["circular_dependencies"]
        health_score = max(0, 100 - len(cycles) * 15 - (10 if len(ctx.onboarding.get("test_frameworks", [])) == 0 else 0))
        report = {
            "health_score": health_score,
            "node_count": dep_summary["node_count"],
            "edge_count": dep_summary["edge_count"],
            "circular_dependencies": cycles,
            "frameworks": ctx.onboarding.get("frameworks", []),
            "api_endpoint_count": len(ctx.onboarding.get("api_endpoints", [])),
            "db_model_count": len(ctx.onboarding.get("database_schemas", [])),
        }
        ctx.architecture_report = report
        ctx.post("architecture", "manager", "architecture_evaluated", {"health_score": health_score})
        return report


def evaluate_run_satisfaction(ctx: SharedExecutionContext) -> dict[str, Any]:
    done = sum(1 for n in ctx.dag_nodes if n.status == "done")
    tests_ran = bool(ctx.test_results)
    tests_passed = all(r.get("exit_code") == 0 for r in ctx.test_results) if tests_ran else None
    ev = evaluate_completion(
        ctx.understanding.acceptance_criteria,
        {
            "subtasks_done": done,
            "subtasks_total": len(ctx.dag_nodes),
            "changed_files": ctx.changed_files,
            "tests_ran": tests_ran,
            "tests_passed": tests_passed,
            "security_findings": ctx.security_findings,
            "browser_requested": ctx.browser_results is not None,
            "browser_passed": bool(ctx.browser_results and ctx.browser_results.get("passed")) if ctx.browser_results else False,
        },
    )
    return ev.to_dict()
