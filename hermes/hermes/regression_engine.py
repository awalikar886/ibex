from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from hermes.brain.algorithms import analyze_change_impact
from hermes.intelligence.indexer import CodebaseIndex
from hermes.intelligence.knowledge_graph import CodeKnowledgeGraph
from hermes.testing_engine import discover_test_files, prioritize_tests


@dataclass
class RegressionComparison:
    baseline_passed_count: int
    baseline_failed_count: int
    current_passed_count: int
    current_failed_count: int
    pre_existing_failures: list[str] = field(default_factory=list)
    new_regressions: list[str] = field(default_factory=list)
    fixed_tests: list[str] = field(default_factory=list)
    latency_delta_ms: float | None = None
    perf_regression_detected: bool = False
    verdict: str = "clean"  # clean | regression_detected | pre_existing_only | improved

    def to_dict(self) -> dict[str, Any]:
        return {
            "baseline_passed_count": self.baseline_passed_count,
            "baseline_failed_count": self.baseline_failed_count,
            "current_passed_count": self.current_passed_count,
            "current_failed_count": self.current_failed_count,
            "pre_existing_failures": list(self.pre_existing_failures),
            "new_regressions": list(self.new_regressions),
            "fixed_tests": list(self.fixed_tests),
            "latency_delta_ms": self.latency_delta_ms,
            "perf_regression_detected": self.perf_regression_detected,
            "verdict": self.verdict,
        }


def compare_test_runs(
    *,
    baseline_passed: set[str],
    baseline_failed: set[str],
    current_passed: set[str],
    current_failed: set[str],
    baseline_latency_ms: float | None = None,
    current_latency_ms: float | None = None,
    perf_regression_ratio: float = 1.35,
) -> RegressionComparison:
    """Strictly separates pre-existing failures from newly introduced test or latency regressions."""
    pre_existing = sorted(baseline_failed & current_failed)
    new_regs = sorted(current_failed - baseline_failed)
    fixed = sorted(baseline_failed & current_passed)

    delta_ms: float | None = None
    perf_reg = False
    if baseline_latency_ms is not None and current_latency_ms is not None and baseline_latency_ms > 0:
        delta_ms = round(current_latency_ms - baseline_latency_ms, 2)
        if current_latency_ms > baseline_latency_ms * perf_regression_ratio and delta_ms > 20.0:
            perf_reg = True

    if new_regs or perf_reg:
        verdict = "regression_detected"
    elif pre_existing and not fixed:
        verdict = "pre_existing_only"
    elif fixed:
        verdict = "improved"
    else:
        verdict = "clean"

    return RegressionComparison(
        baseline_passed_count=len(baseline_passed),
        baseline_failed_count=len(baseline_failed),
        current_passed_count=len(current_passed),
        current_failed_count=len(current_failed),
        pre_existing_failures=pre_existing,
        new_regressions=new_regs,
        fixed_tests=fixed,
        latency_delta_ms=delta_ms,
        perf_regression_detected=perf_reg,
        verdict=verdict,
    )


def analyze_post_edit_regression_risk(
    index: CodebaseIndex,
    changed_files: list[str],
    *,
    graph: CodeKnowledgeGraph | None = None,
) -> dict[str, Any]:
    """Maps changed files across the Knowledge Graph to recommend targeted + risk-scaled broader test suites."""
    kg = graph or CodeKnowledgeGraph().build_from_index(index)
    impact = analyze_change_impact(index, changed_files)
    kg_imp = kg.impact_analysis(changed_files, max_hops=2)
    prioritized = prioritize_tests(index, changed_files)
    all_tests = discover_test_files(index)
    direct_deps = sorted(set(impact.direct_dependents) | set(kg_imp.get("direct_dependents", ())))
    trans_deps = sorted(set(impact.transitive_dependents) | set(kg_imp.get("inferred_dependents", ())))
    affected_tests = sorted(set(impact.affected_tests) | set(kg_imp.get("affected_tests", ())))

    # Compute API/security risk escalation
    high_risk_paths = [
        fp
        for fp in changed_files
        if any(k in fp.lower() for k in ("auth", "security", "approval", "router", "models", "db", "agent"))
    ]
    broader_suite = all_tests if high_risk_paths else prioritized[: max(5, len(affected_tests) + 3)]

    return {
        "changed_files": list(changed_files),
        "risk_level": "high" if impact.risk_score >= 0.7 else ("medium" if impact.risk_score >= 0.35 else "low"),
        "direct_dependents": direct_deps,
        "transitive_dependents": trans_deps,
        "targeted_tests": prioritized[:10],
        "recommended_broader_suite": broader_suite[:40],
        "high_risk_surfaces": high_risk_paths,
    }
