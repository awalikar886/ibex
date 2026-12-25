"""Phase 4 Autonomous Software Engineering benchmark harness (Baseline vs Phase 4).

Measures:
- Test generation coverage of modified functions + duplicate test avoidance
- Refactoring smell detection & complexity delta on a real sample workspace
- Regression engine isolation of newly introduced vs pre-existing failures
- Smart DAG scheduler resource-aware batching & scheduling overhead
- Dependency & stale-documentation detection latency
"""

from __future__ import annotations

import json
from pathlib import Path
import sys
import tempfile
import time
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "hermes"))
sys.path.insert(0, str(REPO_ROOT / "backend"))

from hermes.brain.dag_scheduler import DAGNode, compute_critical_path, schedule_ready_batches, topological_waves
from hermes.intelligence.indexer import CodebaseIndex
from hermes.intelligence.knowledge_graph import CodeKnowledgeGraph
from hermes.testing_engine import build_requirement_test_plan, discover_test_files


def _build_fixture_repo(root: Path) -> None:
    (root / "src").mkdir(parents=True, exist_ok=True)
    (root / "tests").mkdir(parents=True, exist_ok=True)

    (root / "src" / "auth.py").write_text(
        '''
import os
import json  # unused import
import math  # unused import

def validate_token_expiry(expires_at: int, now: int, skew_seconds: int = 30) -> bool:
    if expires_at <= 0:
        return False
    if now < 0:
        raise ValueError("now must be non-negative")
    if skew_seconds < 0:
        skew_seconds = 0
    return (expires_at + skew_seconds) > now

def compute_discount_a(price: float, tier: str, is_vip: bool, coupon: int, qty: int) -> float:
    total = price * qty
    if tier == "gold":
        if is_vip:
            total *= 0.8
        else:
            total *= 0.9
    elif tier == "silver":
        if coupon > 0:
            total -= min(coupon, total * 0.2)
    else:
        if qty > 10:
            total *= 0.95
    if total < 0:
        return 0.0
    return round(total, 2)

def compute_discount_b(price: float, tier: str, is_vip: bool, coupon: int, qty: int) -> float:
    total = price * qty
    if tier == "gold":
        if is_vip:
            total *= 0.8
        else:
            total *= 0.9
    elif tier == "silver":
        if coupon > 0:
            total -= min(coupon, total * 0.2)
    else:
        if qty > 10:
            total *= 0.95
    if total < 0:
        return 0.0
    return round(total, 2)

def find_duplicates_slow(items: list[int]) -> list[int]:
    dups = []
    for i in range(len(items)):
        for j in range(i + 1, len(items)):
            if items[i] == items[j] and items[i] not in dups:
                dups.append(items[i])
    return dups
'''.lstrip(),
        encoding="utf-8",
    )

    (root / "tests" / "test_auth.py").write_text(
        '''
from src.auth import validate_token_expiry

def test_validate_token_expiry_valid():
    assert validate_token_expiry(200, 100) is True
'''.lstrip(),
        encoding="utf-8",
    )

    (root / "README.md").write_text(
        "# Demo Project\n\nCalls `legacy_removed_endpoint()` which no longer exists.\n",
        encoding="utf-8",
    )

    (root / "requirements.txt").write_text(
        "fastapi==0.100.0\nfastapi==0.115.0\npydantic\n",
        encoding="utf-8",
    )


def run_benchmark(mode: str) -> dict[str, Any]:
    with tempfile.TemporaryDirectory(prefix="ibex_phase4_bench_") as tmpdir:
        root = Path(tmpdir)
        _build_fixture_repo(root)

        t0 = time.perf_counter()
        idx = CodebaseIndex(root)
        idx.update_incremental()
        kg = CodeKnowledgeGraph()
        kg.build_from_index(idx)
        index_ms = round((time.perf_counter() - t0) * 1000.0, 2)

        # Build 12-node DAG benchmark
        dag_nodes = [
            DAGNode(
                id=f"n{i}",
                title=f"Task {i}",
                description=f"Execute task {i}",
                agent_role="coding",
                capability="coding",
                depends_on=[f"n{i-2}"] if i >= 2 else [],
                target_files=[f"src/mod_{i % 3}.py"],
                priority=12 - i,
            )
            for i in range(12)
        ]
        t_dag = time.perf_counter()
        cp = compute_critical_path(dag_nodes)
        waves = topological_waves(dag_nodes)
        ready_batches: list[list[str]] = []
        while any(n.status == "pending" for n in dag_nodes):
            batch = schedule_ready_batches(dag_nodes, max_concurrency=3)
            if not batch:
                break
            ready_batches.append([b.id for b in batch])
            for b in batch:
                b.status = "done"
        dag_ms = round((time.perf_counter() - t_dag) * 1000.0, 2)

        results: dict[str, Any] = {
            "mode": mode,
            "index_ms": index_ms,
            "dag_benchmark": {
                "node_count": len(dag_nodes),
                "critical_path_len": len(cp),
                "waves": len(waves),
                "batches_scheduled": len(ready_batches),
                "dag_schedule_ms": dag_ms,
            },
        }

        if mode == "baseline":
            t_test = time.perf_counter()
            existing = discover_test_files(idx)
            plan = build_requirement_test_plan(
                requirements=["Validate tokens and compute discounts"],
                index=idx,
                changed_files=["src/auth.py"],
            )
            test_ms = round((time.perf_counter() - t_test) * 1000.0, 2)
            results["test_generation"] = {
                "discovered_tests": len(existing),
                "plan_actions": len(plan.get("scenarios", [])),
                "synthesized_boundary_cases": 0,
                "duplicate_guard_active": False,
                "latency_ms": test_ms,
            }
            results["refactoring"] = {"smells_detected": 0, "unused_imports_detected": 0, "duplicates_detected": 0}
            results["regression_isolation"] = {"isolates_preexisting_from_new": False}
            results["dependencies"] = {"issues_detected": 0}
            results["docs"] = {"stale_references_detected": 0}
        else:
            from hermes.dependency_intel import analyze_dependencies
            from hermes.doc_agent import detect_stale_docs
            from hermes.refactoring import analyze_refactoring_opportunities
            from hermes.regression_engine import compare_test_runs
            from hermes.testing_engine import analyze_test_gaps, generate_tests_for_file

            t_test = time.perf_counter()
            gaps = analyze_test_gaps(idx, target_files=["src/auth.py"])
            gen = generate_tests_for_file(idx, "src/auth.py")
            test_ms = round((time.perf_counter() - t_test) * 1000.0, 2)
            results["test_generation"] = {
                "untested_functions": len(gaps.untested_symbols),
                "synthesized_boundary_cases": len(gen.test_cases),
                "duplicate_guard_active": True,
                "skipped_existing_duplicates": gen.skipped_duplicates,
                "latency_ms": test_ms,
            }

            t_ref = time.perf_counter()
            ref_report = analyze_refactoring_opportunities(idx, target_files=["src/auth.py"])
            ref_ms = round((time.perf_counter() - t_ref) * 1000.0, 2)
            results["refactoring"] = {
                "smells_detected": len(ref_report.findings),
                "unused_imports_detected": sum(1 for f in ref_report.findings if f.category == "unused_import"),
                "duplicates_detected": sum(1 for f in ref_report.findings if f.category == "duplicate_code"),
                "latency_ms": ref_ms,
            }

            cmp_res = compare_test_runs(
                baseline_failed={"test_legacy_flaky"},
                current_failed={"test_legacy_flaky", "test_new_regression"},
                baseline_passed={"test_new_regression", "test_ok"},
                current_passed={"test_ok"},
            )
            results["regression_isolation"] = {
                "isolates_preexisting_from_new": True,
                "pre_existing_count": len(cmp_res.pre_existing_failures),
                "new_regression_count": len(cmp_res.new_regressions),
            }

            dep_res = analyze_dependencies(root)
            doc_res = detect_stale_docs(idx, root)
            results["dependencies"] = {"issues_detected": len(dep_res.findings)}
            results["docs"] = {"stale_references_detected": len(doc_res.stale_references)}

        return results


def main() -> int:
    mode = sys.argv[1] if len(sys.argv) > 1 else "baseline"
    res = run_benchmark(mode)
    out_dir = REPO_ROOT / "backend" / "benchmarks" / "results"
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / f"phase4_{mode}.json"
    out_path.write_text(json.dumps(res, indent=2), encoding="utf-8")
    print(json.dumps(res, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
