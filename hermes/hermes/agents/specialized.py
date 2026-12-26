from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
import json
from pathlib import Path
import re
from typing import Any

from hermes.agents.communication import AgentMessageBus
from hermes.agents.contracts import (
    filter_tool_schemas_for_role,
    get_agent_profile,
    is_tool_authorized_for_role,
)
from hermes.brain.algorithms import (
    LoopDetector,
    analyze_change_impact,
    assess_operation_risk,
    evaluate_completion,
)
from hermes.brain.dag_scheduler import DAGNode
from hermes.brain.intent import AgentRole, TaskUnderstanding
from hermes.brain.planner import validate_workspace_paths
from hermes.debugging import parse_stack_trace
from hermes.intelligence.indexer import CodebaseIndex
from hermes.intelligence.retrieval import HybridRetriever
from hermes.memory import ProjectMemoryManager
from hermes.testing_engine import build_requirement_test_plan, prioritize_tests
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
    knowledge_graph: Any | None = None
    dag_nodes: list[DAGNode] = field(default_factory=list)
    changed_files: list[str] = field(default_factory=list)
    diffs_by_file: dict[str, str] = field(default_factory=dict)
    test_results: list[dict[str, Any]] = field(default_factory=list)
    review_findings: list[dict[str, Any]] = field(default_factory=list)
    critic_report: dict[str, Any] = field(default_factory=dict)
    verification_report: dict[str, Any] = field(default_factory=dict)
    security_findings: list[dict[str, Any]] = field(default_factory=list)
    architecture_report: dict[str, Any] = field(default_factory=dict)
    browser_results: dict[str, Any] | None = None
    agent_messages: list[AgentMessage] = field(default_factory=list)
    followup_queue: list[str] = field(default_factory=list)
    loop_detector: LoopDetector = field(default_factory=LoopDetector)
    bus: AgentMessageBus = field(default_factory=AgentMessageBus)

    def post(self, sender: AgentRole, recipient: AgentRole, kind: str, payload: dict[str, Any]) -> None:
        self.agent_messages.append(AgentMessage(sender=sender, recipient=recipient, kind=kind, payload=payload))
        msg_type_map = {
            "dag_created": "task_assignment",
            "node_completed": "task_completion",
            "security_audit": "review_feedback",
            "architecture_evaluated": "review_feedback",
            "critic_review": "review_feedback",
            "verification_completed": "verification_result",
        }
        self.bus.send(
            sender=sender,
            receiver=recipient,
            message_type=msg_type_map.get(kind, "context_update"),  # type: ignore[arg-type]
            payload=payload,
            task_id=self.run_id,
        )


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
        if not is_tool_authorized_for_role(self.role, tool_name):
            return {
                "error": f"Role '{self.role}' is not authorized to execute tool '{tool_name}'.",
                "blocked": True,
            }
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
        profile = get_agent_profile("planner")
        planner_prompt = (
            f"{profile.system_prompt} Decompose the user task into a valid DAG JSON object:\n"
            '{"nodes": [{"id": "n1", "title": "...", "description": "...", "agent_role": "research|coding|debugging|testing|architecture|security|code_review", '
            '"capability": "planning|reasoning|coding|debugging|code_review|documentation", "depends_on": [], "target_files": []}]}\n'
            "Only create essential nodes (2-6). Independent tasks editing different files may run in parallel."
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
            valid_files, _bad = validate_workspace_paths([str(f) for f in (item.get("target_files") or [])], ctx.root_path)
            nodes.append(
                DAGNode(
                    id=nid,
                    title=str(item.get("title") or f"Task {idx}"),
                    description=str(item.get("description") or item.get("title") or ""),
                    agent_role=role,  # type: ignore[arg-type]
                    capability=cap,  # type: ignore[arg-type]
                    depends_on=[str(d) for d in (item.get("depends_on") or []) if str(d) != nid],
                    target_files=valid_files,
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
        profile = get_agent_profile(self.role)
        role_tools = filter_tool_schemas_for_role(self.role)
        retrieved = ctx.retriever.search(
            f"{node.title} {node.description}",
            focus_files=node.target_files,
            token_budget=min(3500, profile.context_budget_tokens // 2),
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
            f"{profile.system_prompt} Working in workspace '{ctx.root_path}'. "
            "Use only your authorized tools cleanly and summarize verified changes."
        )
        messages: list[dict[str, Any]] = [
            {"role": "system", "content": system_msg},
            {"role": "user", "content": context_block},
        ]

        last_text = ""
        for _turn in range(max_turns):
            resp = await self.llm.complete(
                capability="tool_calling" if (_turn == 0 and role_tools) else profile.primary_capability,
                messages=messages,
                tools=role_tools,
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


class ReviewerAgent(BaseSpecializedAgent):
    """Module 7 & Critic Agent: Inspects actual diffs, separates confirmed issues from speculative suggestions."""

    role: AgentRole = "code_review"

    @staticmethod
    def _static_diff_checks(diff_text: str, changed_files: list[str]) -> list[dict[str, Any]]:
        confirmed: list[dict[str, Any]] = []
        added_lines = [ln[1:] for ln in diff_text.splitlines() if ln.startswith("+") and not ln.startswith("+++")]
        joined_added = "\n".join(added_lines)
        if re.search(r"\b(eval|exec)\s*\(", joined_added):
            confirmed.append(
                {
                    "file_path": changed_files[0] if changed_files else "diff",
                    "line_or_symbol": "added_code",
                    "severity": "high",
                    "explanation": "Dynamic code execution (`eval`/`exec`) detected in added diff lines.",
                    "evidence": "static diff scan matched eval/exec call",
                    "suggested_correction": "Replace eval/exec with explicit parser or safe dispatch table.",
                }
            )
        if re.search(r'(?:api[_-]?key|secret|password)\s*=\s*["\'][A-Za-z0-9_\-]{12,}["\']', joined_added, re.I):
            confirmed.append(
                {
                    "file_path": changed_files[0] if changed_files else "diff",
                    "line_or_symbol": "added_code",
                    "severity": "high",
                    "explanation": "Potential hardcoded credential detected in diff.",
                    "evidence": "static diff scan matched credential literal",
                    "suggested_correction": "Read secret from environment variable or encrypted Secret store.",
                }
            )
        return confirmed

    async def critique(
        self,
        ctx: SharedExecutionContext,
        *,
        diff_text: str,
        tests_passed: bool | None,
    ) -> dict[str, Any]:
        confirmed_issues = self._static_diff_checks(diff_text, ctx.changed_files)
        for sf in ctx.security_findings:
            confirmed_issues.append(
                {
                    "file_path": sf.get("file", "unknown"),
                    "line_or_symbol": f"line {sf.get('line', '?')}",
                    "severity": sf.get("severity", "medium"),
                    "explanation": f"Security scan detected {sf.get('kind', 'issue')}.",
                    "evidence": f"SecurityAgent rule `{sf.get('kind')}`",
                    "suggested_correction": "Remediate security violation before acceptance.",
                }
            )

        speculative: list[dict[str, Any]] = []
        summary_text = ""
        llm_approved = True

        if diff_text.strip():
            review_resp = await self.llm.complete(
                capability="code_review",
                messages=[
                    {
                        "role": "system",
                        "content": (
                            "You are Fox Independent Critic & Code Reviewer Agent.\n"
                            "Inspect ONLY actual provided diff & test evidence. Output JSON when possible:\n"
                            '{"approved": true|false, "confirmed_issues": [{"file_path": "...", "line_or_symbol": "...", "severity": "high|medium|low", "explanation": "...", "evidence": "...", "suggested_correction": "..."}], '
                            '"speculative_recommendations": [{"file_path": "...", "line_or_symbol": "...", "severity": "low", "explanation": "...", "evidence": "inference", "suggested_correction": "..."}], "summary": "..."}'
                        ),
                    },
                    {
                        "role": "user",
                        "content": json.dumps(
                            {
                                "goal": ctx.prompt,
                                "changed_files": sorted(ctx.changed_files),
                                "tests_passed": tests_passed,
                                "security_findings": ctx.security_findings,
                                "diff": diff_text[:14_000],
                            }
                        ),
                    },
                ],
                temperature=0.1,
            )
            parsed = _extract_json(review_resp.content)
            if isinstance(parsed, dict):
                if isinstance(parsed.get("approved"), bool):
                    llm_approved = parsed["approved"]
                for item in parsed.get("confirmed_issues") or []:
                    if isinstance(item, dict) and item.get("explanation"):
                        confirmed_issues.append(
                            {
                                "file_path": str(item.get("file_path") or (ctx.changed_files[0] if ctx.changed_files else "diff")),
                                "line_or_symbol": str(item.get("line_or_symbol") or "diff"),
                                "severity": str(item.get("severity") or "medium"),
                                "explanation": str(item["explanation"]),
                                "evidence": str(item.get("evidence") or "diff inspection"),
                                "suggested_correction": str(item.get("suggested_correction") or ""),
                            }
                        )
                for item in parsed.get("speculative_recommendations") or []:
                    if isinstance(item, dict) and item.get("explanation"):
                        speculative.append(item)
                summary_text = str(parsed.get("summary") or review_resp.content.strip())
            else:
                summary_text = review_resp.content.strip()

        high_confirmed = [i for i in confirmed_issues if i.get("severity") == "high"]
        approved = llm_approved and len(high_confirmed) == 0 and (tests_passed is not False)
        report = {
            "approved": approved,
            "confirmed_issues": confirmed_issues,
            "speculative_recommendations": speculative,
            "summary": summary_text or ("Diff reviewed with no confirmed blockers." if approved else "Confirmed blockers detected in Critic review."),
        }
        ctx.review_findings = confirmed_issues
        ctx.critic_report = report
        ctx.post("code_review", "manager", "critic_review", {"approved": approved, "confirmed_count": len(confirmed_issues)})
        return report


class DebuggerAgent(BaseSpecializedAgent):
    """Module 6: Evidence-driven root cause analysis & minimal repair agent."""

    role: AgentRole = "debugging"

    async def diagnose_and_repair(
        self,
        ctx: SharedExecutionContext,
        *,
        failure_output: str,
        iteration: int,
    ) -> dict[str, Any]:
        rca = parse_stack_trace(
            failure_output,
            index=ctx.index if ctx.index.file_hashes else None,
            recent_changed_files=ctx.changed_files,
        )
        rag = ctx.retriever.search(
            f"{rca.summary} {' '.join(rca.related_files[:3])}",
            focus_files=rca.related_files[:4] or ctx.changed_files[:4],
            token_budget=3000,
            top_k=6,
        )
        role_tools = filter_tool_schemas_for_role("debugger")
        resp = await self.llm.complete(
            capability="debugging",
            messages=[
                {"role": "system", "content": get_agent_profile("debugger").system_prompt},
                {
                    "role": "user",
                    "content": json.dumps(
                        {
                            "changed_files": sorted(ctx.changed_files),
                            "root_cause_analysis": rca.to_dict(),
                            "rag_context": [{"file": h["file_path"], "text": h["text"][:1000]} for h in rag["hits"][:4]],
                            "failure_output": failure_output[:5000],
                            "instruction": "Diagnose root cause and apply minimal fix via apply_patch without touching unrelated code.",
                        }
                    ),
                },
            ],
            tools=role_tools,
            temperature=0.1,
        )
        applied_tools: list[str] = []
        for tc in resp.tool_calls:
            res = await self.execute_tool_with_guard(ctx, tc.name, tc.arguments, f"fix-{iteration}")
            if "error" not in res and not res.get("blocked"):
                applied_tools.append(tc.name)
        return {
            "rca": rca.to_dict(),
            "diagnosis": resp.content.strip(),
            "applied_tools": applied_tools,
            "model_id": resp.model_id,
            "provider_id": resp.provider_id,
        }


class TesterAgent(BaseSpecializedAgent):
    """Module 8: Requirement-mapped test discovery, execution & regression check."""

    role: AgentRole = "testing"

    async def verify_tests(self, ctx: SharedExecutionContext) -> tuple[bool, dict[str, Any], dict[str, Any]]:
        framework = "vitest" if any(f.endswith((".ts", ".tsx")) for f in ctx.changed_files) else "pytest"
        test_plan = build_requirement_test_plan(
            requirements=ctx.understanding.requirements,
            index=ctx.index,
            changed_files=ctx.changed_files,
            framework=framework,
        )
        prioritized = test_plan.get("prioritized_test_files") or prioritize_tests(ctx.index, ctx.changed_files)
        test_args: dict[str, Any] = {}
        if prioritized and len(prioritized) == 1 and str(prioritized[0]).endswith(".py"):
            test_args["command"] = f"pytest -q {prioritized[0]}"

        test_res = await self.tools("run_tests", test_args, None)
        ctx.test_results.append(test_res)
        passed = test_res.get("exit_code") == 0 or test_res.get("passed") is True
        return passed, test_res, test_plan


class DocumentationAgent(BaseSpecializedAgent):
    role: AgentRole = "documentation"

    def summarize_changes(self, ctx: SharedExecutionContext, verification: dict[str, Any]) -> str:
        return (
            f"Verified summary for `{ctx.understanding.primary_objective[:120]}`: "
            f"changed={sorted(ctx.changed_files) or 'none'}, "
            f"verified={verification.get('verified')}, score={verification.get('score')}."
        )


class IndependentVerifierAgent(BaseSpecializedAgent):
    """Module 2 Verifier: Validates files on disk, test evidence, critic report & acceptance criteria independently."""

    role: AgentRole = "verifier"

    def verify(
        self,
        ctx: SharedExecutionContext,
        *,
        tests_passed: bool | None,
        critic_report: dict[str, Any] | None,
    ) -> dict[str, Any]:
        done = sum(1 for n in ctx.dag_nodes if n.status == "done")
        # Independent check that reported changed files actually exist inside workspace when local root exists
        root_p = Path(ctx.root_path)
        missing_files: list[str] = []
        if root_p.exists():
            for cf in ctx.changed_files:
                cand = (root_p / cf).resolve()
                if not cand.exists():
                    missing_files.append(cf)

        ev = evaluate_completion(
            ctx.understanding.acceptance_criteria,
            {
                "subtasks_done": done,
                "subtasks_total": len(ctx.dag_nodes),
                "changed_files": ctx.changed_files,
                "tests_ran": bool(ctx.test_results),
                "tests_passed": tests_passed,
                "security_findings": ctx.security_findings,
                "browser_requested": ctx.browser_results is not None,
                "browser_passed": bool(ctx.browser_results and ctx.browser_results.get("passed")) if ctx.browser_results else False,
            },
        )
        checks = list(ev.checks)
        missing = list(ev.missing)

        if missing_files:
            checks.append({"check": "modified_files_exist", "passed": False, "detail": f"missing: {missing_files}"})
            missing.append(f"Modified files missing on disk: {missing_files}")
        elif ctx.changed_files:
            checks.append({"check": "modified_files_exist", "passed": True, "detail": f"{len(ctx.changed_files)} file(s)"})

        if critic_report is not None:
            c_ok = bool(critic_report.get("approved", True))
            checks.append({"check": "critic_gate", "passed": c_ok, "detail": f"{len(critic_report.get('confirmed_issues', []))} confirmed issue(s)"})
            if not c_ok:
                missing.append("Independent Critic flagged unresolved blockers.")

        passed_cnt = sum(1 for c in checks if c["passed"])
        score = passed_cnt / max(1, len(checks))
        report = {
            "verified": len(missing) == 0,
            "score": round(score, 3),
            "checks": checks,
            "missing": missing,
            "replan_needed": len(missing) > 0,
        }
        ctx.verification_report = report
        ctx.post("verifier", "manager", "verification_completed", report)
        return report


class SecurityAgent(BaseSpecializedAgent):
    role: AgentRole = "security"

    SECRET_RE_PATTERNS = (
        ("hardcoded_secret", r'(?:api[_-]?key|secret|password)\s*=\s*["\'][A-Za-z0-9_\-]{12,}["\']'),
        ("unsafe_eval", r"\beval\s*\("),
        ("shell_injection", r"subprocess\.(?:run|Popen)\([^)]*shell\s*=\s*True"),
    )

    def audit_files(self, ctx: SharedExecutionContext, files: list[str]) -> list[dict[str, Any]]:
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
