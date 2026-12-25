from __future__ import annotations

import asyncio
from pathlib import Path
import pytest

from hermes.agents import ArchitectureAgent, SecurityAgent, SharedExecutionContext
from hermes.brain import (
    DAGExecutor,
    DAGNode,
    LoopDetector,
    analyze_change_impact,
    assess_operation_risk,
    classify_intent,
    evaluate_completion,
    schedule_ready_batches,
    topological_waves,
    validate_state_transition,
)
from hermes.intelligence import CodebaseIndex, HybridRetriever, onboard_project
from hermes.memory import ProjectMemoryManager, redact_secrets


def test_intent_complexity_and_dynamic_agent_selection() -> None:
    u = classify_intent("Analyze architecture weaknesses, optimize SQL queries, and verify with Playwright tests")
    assert u.primary_task_type in ("architecture_analysis", "database_optimization", "testing", "performance_optimization")
    assert "architecture" in u.recommended_agents
    assert "testing" in u.recommended_agents
    assert u.complexity.level in ("medium", "high", "critical")

    simple = classify_intent("Explain what utils.py does")
    assert "coding" not in simple.recommended_agents


def test_dag_waves_cycle_detection_and_file_conflict_scheduling() -> None:
    n1 = DAGNode(id="a", title="Read auth", description="...", target_files=["auth.ts"])
    n2 = DAGNode(id="b", title="Edit UI A", description="...", depends_on=["a"], target_files=["ui.tsx"])
    n3 = DAGNode(id="c", title="Edit API", description="...", depends_on=["a"], target_files=["api.py"])
    n4 = DAGNode(id="d", title="Edit UI A too", description="...", depends_on=["a"], target_files=["ui.tsx"])

    waves = topological_waves([n1, n2, n3, n4])
    assert [n.id for n in waves[0]] == ["a"]
    assert {n.id for n in waves[1]} == {"b", "c", "d"}

    # Before a is done, only a is ready
    assert [n.id for n in schedule_ready_batches([n1, n2, n3, n4])] == ["a"]

    # After a is done, b and c can run in parallel, but d must wait because both touch ui.tsx!
    n1.status = "done"
    batch = schedule_ready_batches([n1, n2, n3, n4], max_concurrency=4)
    assert [n.id for n in batch] == ["b", "c"]

    # Cycle rejected
    c1 = DAGNode(id="x", title="x", description="", depends_on=["y"])
    c2 = DAGNode(id="y", title="y", description="", depends_on=["x"])
    with pytest.raises(ValueError):
        topological_waves([c1, c2])


@pytest.mark.asyncio
async def test_dag_parallel_executor() -> None:
    nodes = [
        DAGNode(id="p1", title="P1", description="1", target_files=["f1.py"]),
        DAGNode(id="p2", title="P2", description="2", target_files=["f2.py"]),
        DAGNode(id="p3", title="P3", description="3", depends_on=["p1", "p2"], target_files=["f1.py"]),
    ]
    order: list[str] = []

    async def runner(node: DAGNode) -> dict:
        await asyncio.sleep(0.01)
        order.append(node.id)
        return {"ok": True}

    out = await DAGExecutor(max_concurrency=3).execute(nodes, runner)
    assert all(n.status == "done" for n in out)
    assert order[-1] == "p3"


def test_algorithms_state_risk_loop_impact_memory(tmp_path: Path) -> None:
    assert validate_state_transition("CREATED", "ANALYSING") == "ANALYSING"
    with pytest.raises(ValueError):
        validate_state_transition("COMPLETED", "RUNNING")

    risk_low = assess_operation_risk("read_file", {"path": "app.py"})
    assert not risk_low.requires_approval

    risk_blocked = assess_operation_risk("run_command", {"command": "rm -rf /"})
    assert risk_blocked.blocked is True

    risk_high = assess_operation_risk("write_file", {"path": ".env"})
    assert risk_high.requires_approval and risk_high.risk_level == "high"

    detector = LoopDetector()
    for _ in range(2):
        assert not detector.record_tool_call("read_file", {"path": "x.py"}, {"content": "1"}).loop_detected
    assert detector.record_tool_call("read_file", {"path": "x.py"}, {"content": "1"}).loop_detected

    assert "REDACTED" in redact_secrets("OPENAI_API_KEY=sk-1234567890abcdef123456")

    (tmp_path / "core.py").write_text("def foo():\n    return 1\n", encoding="utf-8")
    (tmp_path / "service.py").write_text("import core\nAPI_KEY = 'sk-1234567890abcdef123456'\n", encoding="utf-8")
    (tmp_path / "test_core.py").write_text("import core\ndef test_ok(): pass\n", encoding="utf-8")

    idx = CodebaseIndex(tmp_path)
    idx.update_incremental()
    impact = analyze_change_impact(idx, ["core.py"])
    assert "service.py" in impact.direct_dependents
    assert "test_core.py" in impact.affected_tests

    ev = evaluate_completion(["tests pass"], {"subtasks_done": 1, "subtasks_total": 1, "tests_ran": True, "tests_passed": True})
    assert ev.satisfied

    mem = ProjectMemoryManager()
    mem.add_memory(
        record_id="m1",
        tier="project",
        category="decision",
        title="Auth token check",
        content="Use HMAC with nvapi-secretsecretsecret1234",
        source_files=["core.py"],
        index=idx,
    )
    hits = mem.retrieve("Auth token", index=idx)
    assert hits and "REDACTED" in hits[0]["content"]

    onboarding = onboard_project(tmp_path)
    ctx = SharedExecutionContext(
        run_id="r1",
        prompt="audit",
        root_path=str(tmp_path),
        understanding=classify_intent("audit security", onboarding),
        onboarding=onboarding,
        index=idx,
        retriever=HybridRetriever(idx),
        memory=mem,
    )
    sec_findings = SecurityAgent(llm=None, tools=None).audit_files(ctx, ["service.py"])  # type: ignore[arg-type]
    assert sec_findings and sec_findings[0]["kind"] == "hardcoded_secret"
    arch_report = ArchitectureAgent(llm=None, tools=None).evaluate(ctx)  # type: ignore[arg-type]
    assert arch_report["health_score"] <= 100
