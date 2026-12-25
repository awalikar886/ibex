from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any
import pytest

from app.router_engine.model_router import explain_model_selection, score_model_suitability
from app.router_engine.registry import DEFAULT_FREE_MODELS
from hermes.agent import HermesOrchestrator
from hermes.agents.communication import AgentMessageBus
from hermes.agents.contracts import filter_tool_schemas_for_role, is_tool_authorized_for_role
from hermes.agents.specialized import (
    DebuggerAgent,
    IndependentVerifierAgent,
    ReviewerAgent,
    SharedExecutionContext,
)
from hermes.brain.dag_scheduler import DAGExecutor, DAGNode, compute_critical_path
from hermes.brain.intent import classify_intent
from hermes.brain.planner import StructuredPlanner, validate_workspace_paths
from hermes.intelligence.indexer import CodebaseIndex
from hermes.intelligence.knowledge_graph import CodeKnowledgeGraph
from hermes.intelligence.retrieval import HybridRetriever
from hermes.memory import ProjectMemoryManager
from hermes.types import LLMResponse, ToolCallRequest


def test_module1_4_planner_path_validation_and_critical_path(tmp_path: Path):
    valid, rejected = validate_workspace_paths(
        ["backend/auth.py", "../../etc/passwd", "C:\\Windows\\system.ini", ".env", "src/rbac.ts"],
        tmp_path,
    )
    assert valid == ["backend/auth.py", "src/rbac.ts"]
    assert "../../etc/passwd" in rejected
    assert ".env" in rejected

    understanding = classify_intent(
        "Add authentication, role-based access control and password reset functionality",
        {"frameworks": ["FastAPI", "Next.js"]},
    )
    assert understanding.complexity.level in ("high", "critical")
    nodes = StructuredPlanner._hierarchical_fallback_dag(
        "Add authentication, role-based access control and password reset functionality",
        understanding,
        ["backend/auth.py"],
    )
    assert len(nodes) >= 3
    crit = compute_critical_path(nodes)
    assert crit[0] == "step-1"
    assert crit[-1] == "step-test"


@pytest.mark.asyncio
async def test_module3_10_13_role_least_privilege_and_typed_bus(tmp_path: Path):
    # Read-only reviewer / architect / security must never receive destructive or write tools
    for role in ("reviewer", "architect", "security", "research", "planner"):
        assert not is_tool_authorized_for_role(role, "write_file")
        assert not is_tool_authorized_for_role(role, "apply_patch")
        assert not is_tool_authorized_for_role(role, "run_command")
        assert not is_tool_authorized_for_role(role, "git_commit")
        tool_names = {s["function"]["name"] for s in filter_tool_schemas_for_role(role)}
        assert "write_file" not in tool_names

    assert is_tool_authorized_for_role("coder", "apply_patch")
    assert is_tool_authorized_for_role("tester", "run_tests")

    bus = AgentMessageBus(task_id="task-99")
    m1 = bus.send(
        sender="planner",
        receiver="coder",
        message_type="task_assignment",
        payload={"step": "s1"},
        execution_context={"stack": ["FastAPI"], "version": 1},
    )
    m2 = bus.send(
        sender="planner",
        receiver="coder",
        message_type="context_update",
        payload={"note": "ping"},
        execution_context={"stack": ["FastAPI"], "version": 1},
    )
    assert m1.execution_context["stack"] == ["FastAPI"]
    assert m2.execution_context.get("unchanged") is True
    assert bus.acknowledge(m1.message_id, "completed")
    assert m1.status == "completed"


@pytest.mark.asyncio
async def test_module4_dag_failure_propagation_and_retries():
    calls = 0

    async def run_node(node: DAGNode) -> dict[str, Any]:
        nonlocal calls
        calls += 1
        if node.id == "root":
            raise RuntimeError("boom")
        return {"ok": True}

    nodes = [
        DAGNode(id="root", title="Root", description="fails", max_retries=1),
        DAGNode(id="child", title="Child", description="depends on root", depends_on=["root"]),
        DAGNode(id="grandchild", title="Grandchild", description="transitive dep", depends_on=["child"]),
        DAGNode(id="parallel", title="Independent", description="runs cleanly", depends_on=[]),
    ]
    await DAGExecutor(max_concurrency=2).execute(nodes, run_node)
    by_id = {n.id: n for n in nodes}
    assert by_id["root"].status == "failed"
    assert by_id["root"].retries == 1
    assert by_id["child"].status == "skipped"
    assert by_id["grandchild"].status == "skipped"
    assert by_id["parallel"].status == "done"


def test_module5_9_router_strategies_explanations_and_memory_versioning(tmp_path: Path):
    spec = DEFAULT_FREE_MODELS[0]
    s_code = score_model_suitability(spec, capability="coding", needs_tools=True, strategy="code_generation")
    s_sum = score_model_suitability(spec, capability="documentation", needs_tools=False, strategy="summarization")
    reason = explain_model_selection(
        spec,
        capability="coding",
        needs_tools=True,
        strategy="code_generation",
        score=s_code,
    )
    assert "strategy=code_generation" in reason
    assert "$0 free-tier" in reason
    assert s_code > 0 and s_sum > 0

    mgr = ProjectMemoryManager()
    m1 = mgr.add_memory(
        record_id="m1",
        tier="project",
        category="decision",
        title="Auth uses v1 HMAC",
        content="Initial design",
        workspace_id="ws-mem",
        source_files=["auth.py"],
    )
    m2 = mgr.add_memory(
        record_id="m2",
        tier="project",
        category="decision",
        title="Auth upgraded to HS256 JWT + HMAC",
        content="Updated token verification flow",
        workspace_id="ws-mem",
        source_files=["auth.py"],
    )
    assert m1 is not None and m2 is not None
    assert m1.stale is True
    assert m1.superseded_by == "m2"
    assert m2.version == 2


@pytest.mark.asyncio
async def test_module2_6_7_8_pecv_critic_blocks_regression_and_verifier_gates(tmp_path: Path):
    (tmp_path / "calc.py").write_text("def parse_expr(s: str) -> int:\n    return int(s)\n", encoding="utf-8")

    class CriticRepairLLM:
        def __init__(self) -> None:
            self.repaired = False
            self.critic_calls = 0

        async def complete(self, *, capability, messages, tools=None, temperature=0.2) -> LLMResponse:
            if capability == "planning":
                return LLMResponse(
                    content=json.dumps({
                        "analysis": "Modify calc safely",
                        "steps": [
                            {
                                "id": "s1",
                                "title": "Update calc",
                                "description": "Modify calc.py",
                                "target_files": ["calc.py", "../../etc/shadow"],
                                "agent_role": "coding",
                                "capability": "coding",
                            }
                        ],
                    }),
                    model_id="mock-plan",
                    provider_id="mock",
                )
            if capability == "code_review":
                self.critic_calls += 1
                if not self.repaired:
                    return LLMResponse(
                        content=json.dumps({
                            "approved": False,
                            "confirmed_issues": [
                                {
                                    "file_path": "calc.py",
                                    "line_or_symbol": "parse_expr",
                                    "severity": "high",
                                    "explanation": "eval() allows arbitrary code execution",
                                    "evidence": "+ return eval(s)",
                                    "suggested_correction": "Use ast.literal_eval or int(s)",
                                }
                            ],
                            "speculative_recommendations": [],
                            "summary": "Blocked due to eval() injection risk.",
                        }),
                        model_id="mock-rev",
                        provider_id="mock",
                    )
                return LLMResponse(
                    content=json.dumps({
                        "approved": True,
                        "confirmed_issues": [],
                        "speculative_recommendations": [{"explanation": "Consider adding type hints"}],
                        "summary": "Safe implementation verified.",
                    }),
                    model_id="mock-rev",
                    provider_id="mock",
                )
            if capability == "debugging":
                self.repaired = True
                return LLMResponse(
                    content="Replaced eval with safe int parsing.",
                    model_id="mock-dbg",
                    provider_id="mock",
                    tool_calls=[
                        ToolCallRequest(
                            "d1",
                            "apply_patch",
                            {"path": "calc.py", "target_text": "eval(s)", "replacement_text": "int(s)"},
                        )
                    ],
                )
            # Coding step
            if not self.repaired:
                return LLMResponse(
                    content="Updated calc.py",
                    model_id="mock-code",
                    provider_id="mock",
                    tool_calls=[
                        ToolCallRequest(
                            "c1",
                            "apply_patch",
                            {"path": "calc.py", "target_text": "int(s)", "replacement_text": "eval(s)"},
                        )
                    ],
                )
            return LLMResponse(content="Done.", model_id="mock-code", provider_id="mock")

    llm = CriticRepairLLM()

    async def mock_tools(tool_name: str, arguments: dict[str, Any], step_id: str | None) -> dict[str, Any]:
        if tool_name == "list_files":
            return {"entries": [{"path": "calc.py", "type": "file"}]}
        if tool_name == "git_status":
            return {"branch": "main", "files": ["calc.py"]}
        if tool_name == "apply_patch":
            cur = (tmp_path / "calc.py").read_text(encoding="utf-8")
            (tmp_path / "calc.py").write_text(
                cur.replace(arguments["target_text"], arguments["replacement_text"]),
                encoding="utf-8",
            )
            return {"path": "calc.py", "diff": "patched"}
        if tool_name == "git_diff":
            cur = (tmp_path / "calc.py").read_text(encoding="utf-8")
            return {"diff": f"+ {cur}"}
        if tool_name == "run_tests":
            return {"exit_code": 0, "passed": True}
        return {}

    orch = HermesOrchestrator(llm_client=llm, tool_executor=mock_tools, workspace_id="ws-pecv")
    outcome = await orch.run(prompt="Update parse_expr safely in calc.py", root_path=str(tmp_path))

    assert "../../etc/shadow" in outcome.rejected_paths
    assert llm.repaired is True
    assert outcome.critic_report.get("approved") is True
    assert outcome.verification_report.get("verified") is True
    assert "int(s)" in (tmp_path / "calc.py").read_text(encoding="utf-8")
