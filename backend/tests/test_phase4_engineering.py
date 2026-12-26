from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from pathlib import Path
import subprocess
from typing import Any
import pytest

from hermes.agents.contracts import filter_tool_schemas_for_role, is_tool_authorized_for_role
from hermes.architecture_advisor import analyze_architecture_advice
from hermes.brain.dag_scheduler import DAGExecutor, DAGNode, schedule_ready_batches
from hermes.debate import run_multi_model_debate, should_run_debate
from hermes.debugging import BoundedRepairTracker, diagnose_with_graph
from hermes.dependency_intel import analyze_dependencies
from hermes.doc_agent import detect_stale_docs
from hermes.git_intelligence import (
    _run_git_ro,
    analyze_repository_git_intelligence,
    explain_git_diff,
    explain_merge_conflicts_in_text,
)
from hermes.intelligence.indexer import CodebaseIndex
from hermes.intelligence.knowledge_graph import CodeKnowledgeGraph
from hermes.memory import ProjectMemoryManager
from hermes.performance_agent import benchmark_before_after, scan_performance_hotspots
from hermes.refactoring import (
    analyze_refactoring_opportunities,
    apply_safe_unused_import_cleanup,
    measure_refactoring_delta,
)
from hermes.regression_engine import analyze_post_edit_regression_risk, compare_test_runs
from hermes.testing_engine import analyze_test_gaps, execute_pytest_suite, generate_tests_for_file
from hermes.types import Capability, LLMResponse
from tests.conftest import signed_headers


def _make_sample_repo(root: Path) -> CodebaseIndex:
    (root / "app").mkdir(parents=True, exist_ok=True)
    (root / "tests").mkdir(parents=True, exist_ok=True)

    (root / "app" / "models.py").write_text(
        "class UserAccount:\n"
        "    pass\n",
        encoding="utf-8",
    )
    (root / "app" / "service.py").write_text(
        "import os\n"
        "import json  # unused\n"
        "from app import models\n"
        "import time\n"
        "import requests\n\n"
        "def verify_pin(pin: int) -> bool:\n"
        "    if pin < 0:\n"
        "        raise ValueError('negative pin')\n"
        "    return pin >= 1000\n\n"
        "def calc_fee_a(amount: float, vip: bool, tier: int, region: str) -> float:\n"
        "    res = amount * 0.1\n"
        "    if vip:\n"
        "        if tier > 2:\n"
        "            if region == 'us':\n"
        "                if amount > 100:\n"
        "                    res *= 0.5\n"
        "    return round(res, 2)\n\n"
        "def calc_fee_b(amount: float, vip: bool, tier: int, region: str) -> float:\n"
        "    res = amount * 0.1\n"
        "    if vip:\n"
        "        if tier > 2:\n"
        "            if region == 'us':\n"
        "                if amount > 100:\n"
        "                    res *= 0.5\n"
        "    return round(res, 2)\n\n"
        "async def slow_handler(items: list[int], session) -> list[int]:\n"
        "    time.sleep(0.01)\n"
        "    out = []\n"
        "    for i in items:\n"
        "        for j in items:\n"
        "            if i == j:\n"
        "                out.append(i)\n"
        "    for x in items:\n"
        "        await session.execute(x)\n"
        "    return out\n\n"
        "def unused_helper_ref() -> str:\n"
        "    return os.getcwd()\n",
        encoding="utf-8",
    )
    (root / "app" / "routes.py").write_text(
        "from fastapi import APIRouter\n"
        "from app import service, models\n"
        "router = APIRouter()\n"
        "@router.get('/users')\n"
        "async def list_users():\n"
        "    return []\n",
        encoding="utf-8",
    )
    (root / "tests" / "test_service.py").write_text(
        "from app.service import verify_pin\n\n"
        "def test_verify_pin_valid():\n"
        "    assert verify_pin(1234) is True\n",
        encoding="utf-8",
    )
    (root / "README.md").write_text(
        "# App\nUses `missing_legacy_fn()` and `app/deleted_file.py`.\n",
        encoding="utf-8",
    )
    (root / "requirements.txt").write_text(
        "fastapi==0.100.0\nfastapi==0.115.0\nuvicorn\nrequests==2.32.3\n",
        encoding="utf-8",
    )
    (root / "package.json").write_text(
        '{"name":"demo","dependencies":{"react":"19.0.0","lodash":"*"},"devDependencies":{"react":"19.0.0"}}',
        encoding="utf-8",
    )
    idx = CodebaseIndex(root)
    idx.update_incremental()
    return idx


def test_module1_test_generation_duplicates_and_real_execution(tmp_path: Path):
    idx = _make_sample_repo(tmp_path)
    gaps = analyze_test_gaps(idx, target_files=["app/service.py"])
    untested_names = {u.symbol_name for u in gaps.untested_symbols}
    assert "calc_fee_a" in untested_names

    suite = generate_tests_for_file(idx, "app/service.py")
    assert suite.skipped_duplicates >= 1  # test_verify_pin_valid already exists
    names = {c.name for c in suite.test_cases}
    assert "test_verify_pin_valid" not in names
    assert "test_verify_pin_invalid_raises" in names
    assert "test_calc_fee_a_property_monotonic_inputs" in names

    # Write a standalone passing pytest file in tmp_path and execute it genuinely
    passing_test = tmp_path / "tests" / "test_generated_pin.py"
    passing_test.write_text(
        "import sys\n"
        f"sys.path.insert(0, {str(tmp_path)!r})\n"
        "from app.service import verify_pin\n"
        "import pytest\n\n"
        "def test_pin_ok():\n"
        "    assert verify_pin(1234) is True\n\n"
        "def test_pin_negative():\n"
        "    with pytest.raises(ValueError):\n"
        "        verify_pin(-1)\n",
        encoding="utf-8",
    )
    exec_res = execute_pytest_suite(tmp_path, [str(passing_test)])
    assert exec_res.executed is True
    assert exec_res.exit_code == 0
    assert exec_res.passed == 2
    assert exec_res.failed == 0


def test_module2_debugging_graph_and_bounded_repair(tmp_path: Path):
    idx = _make_sample_repo(tmp_path)
    kg = CodeKnowledgeGraph().build_from_index(idx)
    tb = (
        'Traceback (most recent call last):\n'
        f'  File "{(tmp_path / "app" / "service.py").as_posix()}", line 8, in verify_pin\n'
        '    raise ValueError("negative pin")\n'
        'ValueError: negative pin'
    )
    diag = diagnose_with_graph(tb, index=idx, graph=kg, recent_changed_files=["app/service.py"])
    assert diag["candidate_fixes"]
    assert diag["candidate_fixes"][0]["file_path"] == "app/service.py"
    assert "verify_pin" in diag["frame_contexts"][0]["snippet"]

    tracker = BoundedRepairTracker(max_attempts=3)
    assert tracker.can_attempt(tb)[0] is True
    tracker.record(error_output=tb, error_category="runtime_exception", target_file="app/service.py", patch_text="p1", passed=False)
    tracker.record(error_output=tb, error_category="runtime_exception", target_file="app/service.py", patch_text="p2", passed=False)
    allowed, reason = tracker.can_attempt(tb)
    assert allowed is False
    assert "Repeated identical error signature" in (reason or "")


def test_module3_refactoring_detection_cleanup_and_delta(tmp_path: Path):
    idx = _make_sample_repo(tmp_path)
    report = analyze_refactoring_opportunities(idx, target_files=["app/service.py"], complexity_threshold=5, nesting_threshold=4)
    cats = {f.category for f in report.findings}
    assert "unused_import" in cats
    assert "duplicate_code" in cats
    assert "high_complexity" in cats
    assert "deep_nesting" in cats
    # Verify target_files scoping: must NOT inspect unrelated app/routes.py
    assert report.analyzed_files == ["app/service.py"]

    before = (tmp_path / "app" / "service.py").read_text(encoding="utf-8")
    after, removed_count = apply_safe_unused_import_cleanup(before, "app/service.py")
    assert removed_count >= 2  # json and requests are unused
    assert "import json" not in after
    assert "import requests" not in after
    delta = measure_refactoring_delta(before, after)
    assert delta["lines_delta"] <= -2


def test_module4_architecture_advisor(tmp_path: Path):
    idx = _make_sample_repo(tmp_path)
    kg = CodeKnowledgeGraph().build_from_index(idx)
    advice = analyze_architecture_advice(idx, graph=kg, coupling_threshold=2)
    assert advice.health_score > 0
    assert advice.api_to_db_traces
    assert advice.api_to_db_traces[0]["file_path"] == "app/routes.py"
    assert "flowchart LR" in advice.mermaid_diagram


@pytest.mark.asyncio
async def test_module5_smart_dag_resource_and_conflict_scheduling():
    nodes = [
        DAGNode(id="a", title="A", description="A", target_files=["x.py"], resource_weight=2.5, priority=10),
        DAGNode(id="b", title="B", description="B", target_files=["x.py"], resource_weight=1.0, priority=9),
        DAGNode(id="c", title="C", description="C", target_files=["y.py"], resource_weight=2.5, priority=8),
    ]
    # Both file conflict on x.py and max_resource_weight=3.0 prevent a+b or a+c simultaneously
    batch = schedule_ready_batches(nodes, max_concurrency=3, max_resource_weight=3.0)
    assert [n.id for n in batch] == ["a"]

    executor = DAGExecutor(max_concurrency=3, max_resource_weight=3.0)
    async def _run(n: DAGNode) -> dict[str, Any]:
        return {"ok": n.id}
    await executor.execute(nodes, _run)
    assert all(n.status == "done" for n in nodes)
    assert executor.last_scheduling_metrics["scheduling_overhead_ms"] >= 0.0


def test_module6_memory_expiration_and_repo_precedence(tmp_path: Path):
    idx = _make_sample_repo(tmp_path)
    mgr = ProjectMemoryManager()
    mgr.add_memory(
        record_id="m-live",
        tier="project",
        category="refactoring_history",
        title="Cleaned service imports",
        content="Removed dead imports from app/service.py",
        workspace_id="ws-1",
        source_files=["app/service.py"],
        index=idx,
        expires_in_hours=24,
    )
    expired_rec = mgr.add_memory(
        record_id="m-exp",
        tier="short_term",
        category="decision",
        title="Temporary note",
        content="Expired short term context",
        workspace_id="ws-1",
        expires_in_hours=1,
    )
    assert expired_rec is not None
    expired_rec.expires_at = datetime.now(timezone.utc) - timedelta(minutes=5)

    hits = mgr.retrieve("service imports", workspace_id="ws-1", index=idx)
    ids = {h["id"] for h in hits}
    assert "m-live" in ids
    assert "m-exp" not in ids

    # Modify file on disk -> memory becomes stale and does not override current repo state
    (tmp_path / "app" / "service.py").write_text("def updated():\n    return 1\n", encoding="utf-8")
    idx.update_incremental()
    hits_after_edit = mgr.retrieve("service imports", workspace_id="ws-1", index=idx)
    assert all(h["id"] != "m-live" for h in hits_after_edit)


def test_module7_git_intelligence_readonly_and_approval_policy(tmp_path: Path):
    idx = _make_sample_repo(tmp_path)
    kg = CodeKnowledgeGraph().build_from_index(idx)

    with pytest.raises(PermissionError):
        _run_git_ro(tmp_path, ["commit", "-m", "sneaky"])

    diff_txt = (
        "diff --git a/app/auth_guard.py b/app/auth_guard.py\n"
        "+++ b/app/auth_guard.py\n"
        "@@ -1,2 +1,4 @@\n"
        "+def check_auth():\n"
        "+    return True\n"
    )
    rep = explain_git_diff(diff_txt, index=idx, graph=kg)
    assert rep.lines_added == 2
    assert any("auth" in r["file_path"] for r in rep.risky_modifications)
    assert rep.mutating_operations_policy["uncommitted_user_changes_preserved"] is True
    assert "git_commit" in rep.mutating_operations_policy["approval_required_for"]

    conflict_src = "<<<<<<< HEAD\na = 1\n=======\na = 2\n>>>>>>> feature/x\n"
    conflicts = explain_merge_conflicts_in_text("app/service.py", conflict_src)
    assert len(conflicts) == 1
    assert conflicts[0]["ours_ref"] == "HEAD"
    assert conflicts[0]["theirs_ref"] == "feature/x"


@pytest.mark.asyncio
async def test_module8_optional_multi_model_debate(tmp_path: Path):
    idx = _make_sample_repo(tmp_path)
    run_trivial, reason = should_run_debate(0.2)
    assert run_trivial is False and reason

    class _MockMultiModelLLM:
        def __init__(self) -> None:
            self.calls = 0

        async def complete(self, *, capability: Capability, messages: list[dict[str, Any]], tools=None, temperature: float = 0.2) -> LLMResponse:
            self.calls += 1
            if capability == "code_review":
                return LLMResponse(content="Approved evidence-backed approach.", model_id="reviewer-free", provider_id="groq")
            if capability == "coding":
                # Proposes real indexed file
                return LLMResponse(
                    content='{"summary":"Refactor service cleanly","proposed_approach":"Extract helper in app/service.py","files_to_modify":["app/service.py"],"tradeoffs":["Minimal diff"],"risks":["Keep verify_pin signature"]}',
                    model_id="qwen-coder-free",
                    provider_id="openrouter",
                    prompt_tokens=100,
                    completion_tokens=60,
                )
            # Hallucinates non-existent file -> must lose even if longer
            return LLMResponse(
                content='{"summary":"Rewrite nonexistent file","proposed_approach":"Rewrite app/fake_phantom.py cleanly","files_to_modify":["app/fake_phantom.py"],"tradeoffs":[],"risks":[]}',
                model_id="reasoning-free",
                provider_id="nvidia",
                prompt_tokens=100,
                completion_tokens=50,
            )

    verdict = await run_multi_model_debate(
        llm=_MockMultiModelLLM(),
        task_prompt="Refactor calc_fee duplication safely",
        index=idx,
        candidate_models=["auto-coding", "auto-reasoning"],
        complexity_score=0.8,
    )
    assert verdict.executed is True
    assert verdict.selected_model == "qwen-coder-free"
    assert verdict.estimated_cost_usd == 0.0
    assert verdict.disagreements


def test_module9_performance_scan_and_before_after_benchmark(tmp_path: Path):
    idx = _make_sample_repo(tmp_path)
    perf = scan_performance_hotspots(idx, target_files=["app/service.py"])
    cats = {b.category for b in perf.bottlenecks}
    assert "quadratic_loop" in cats
    assert "blocking_in_async" in cats
    assert "n_plus_one_query" in cats

    def _slow():
        total = 0
        for i in range(400):
            for j in range(20):
                total += i + j
        return total

    def _fast():
        return 400 * 20

    meas = benchmark_before_after(_slow, _fast, iterations=12, warmup=2)
    assert meas["verified_faster"] is True
    assert meas["speedup_factor"] > 1.0


def test_module10_doc_stale_detection_and_verification(tmp_path: Path):
    idx = _make_sample_repo(tmp_path)
    res = detect_stale_docs(idx, tmp_path)
    tokens = {s.referenced_token for s in res.stale_references}
    assert "missing_legacy_fn()" in tokens
    assert "app/deleted_file.py" in tokens
    assert "list_users" in res.generated_api_docs or "/users" in res.generated_api_docs


def test_module11_dependency_intelligence(tmp_path: Path):
    _make_sample_repo(tmp_path)
    dep = analyze_dependencies(tmp_path)
    assert dep.auto_upgrade_blocked is True
    cats = {f.category for f in dep.findings}
    assert "duplicate" in cats
    assert "unpinned" in cats
    assert "floating_version" in cats
    assert all(f.requires_approval for f in dep.findings)


def test_module12_regression_isolation_and_risk_map(tmp_path: Path):
    idx = _make_sample_repo(tmp_path)
    kg = CodeKnowledgeGraph().build_from_index(idx)
    cmp_res = compare_test_runs(
        baseline_passed={"test_a", "test_b"},
        baseline_failed={"test_known_broken"},
        current_passed={"test_a"},
        current_failed={"test_known_broken", "test_b"},
        baseline_latency_ms=100.0,
        current_latency_ms=160.0,
    )
    assert cmp_res.pre_existing_failures == ["test_known_broken"]
    assert cmp_res.new_regressions == ["test_b"]
    assert cmp_res.perf_regression_detected is True
    assert cmp_res.verdict == "regression_detected"

    risk = analyze_post_edit_regression_risk(idx, ["app/service.py"], graph=kg)
    assert "tests/test_service.py" in risk["targeted_tests"]


def test_module13_engineering_contracts_and_api_routes(client, tmp_path: Path):
    # Role tool authorization checks
    assert is_tool_authorized_for_role("reviewer", "git_intelligence") is True
    assert is_tool_authorized_for_role("reviewer", "git_commit") is False
    tester_tools = {s["function"]["name"] for s in filter_tool_schemas_for_role("tester")}
    assert "synthesize_tests" in tester_tools

    _make_sample_repo(tmp_path)
    ws_res = client.post(
        "/ide/workspaces",
        headers=signed_headers("user-1"),
        json={"name": "phase4-ws", "root_path": str(tmp_path)},
    )
    assert ws_res.status_code == 200
    ws_id = ws_res.json()["id"]

    # Ownership check: another user cannot inspect user-1's workspace
    forbidden = client.get(
        f"/ide/workspaces/{ws_id}/engineering/overview",
        headers=signed_headers("user-2"),
    )
    assert forbidden.status_code == 404

    ov = client.get(
        f"/ide/workspaces/{ws_id}/engineering/overview",
        headers=signed_headers("user-1"),
    )
    assert ov.status_code == 200
    payload = ov.json()
    assert payload["dependencies"]["auto_upgrade_blocked"] is True
    assert payload["documentation"]["stale_count"] >= 2
    assert payload["performance"]["bottleneck_count"] >= 2

    tg = client.post(
        f"/ide/workspaces/{ws_id}/engineering/test-generate",
        headers=signed_headers("user-1"),
        json={"file_path": "app/service.py"},
    )
    assert tg.status_code == 200
    assert tg.json()["generated_count"] >= 2

    rc = client.post(
        f"/ide/workspaces/{ws_id}/engineering/regression-compare",
        headers=signed_headers("user-1"),
        json={
            "baseline_passed": ["t1"],
            "baseline_failed": ["t_old"],
            "current_passed": [],
            "current_failed": ["t_old", "t1"],
        },
    )
    assert rc.status_code == 200
    assert rc.json()["pre_existing_failures"] == ["t_old"]
    assert rc.json()["new_regressions"] == ["t1"]
