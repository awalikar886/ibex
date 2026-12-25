from __future__ import annotations

from typing import Any

from hermes.brain.algorithms import analyze_change_impact
from hermes.intelligence.indexer import CodebaseIndex


def discover_test_files(index: CodebaseIndex) -> list[str]:
    return sorted(
        fp
        for fp in index.file_hashes.keys()
        if "/tests/" in fp
        or fp.startswith("tests/")
        or fp.endswith((".test.ts", ".test.tsx", ".spec.ts", ".spec.tsx"))
        or ("test_" in fp and fp.endswith(".py"))
    )


def prioritize_tests(index: CodebaseIndex, changed_files: list[str]) -> list[str]:
    """Ranks existing test files by direct/transitive impact from recently changed files."""
    all_tests = discover_test_files(index)
    if not all_tests:
        return []
    impact = analyze_change_impact(index, changed_files)
    affected = set(impact.affected_tests)
    direct = set(impact.direct_dependents)

    def _rank(test_path: str) -> tuple[int, str]:
        if test_path in affected:
            return (0, test_path)
        if test_path in direct:
            return (1, test_path)
        stem = test_path.rsplit("/", 1)[-1].replace("test_", "").replace(".test", "").replace(".spec", "")
        base = stem.split(".")[0]
        if any(base and base in cf for cf in changed_files):
            return (2, test_path)
        return (3, test_path)

    return sorted(all_tests, key=_rank)


def build_requirement_test_plan(
    *,
    requirements: list[str],
    index: CodebaseIndex,
    changed_files: list[str],
    framework: str = "pytest",
) -> dict[str, Any]:
    """Maps requirements & changed symbols into concrete boundary/regression test scenarios."""
    prioritized = prioritize_tests(index, changed_files)
    scenarios: list[dict[str, Any]] = []
    for idx, req in enumerate(requirements[:6], start=1):
        scenarios.append(
            {
                "id": f"tc-{idx}",
                "requirement": req,
                "cases": [
                    f"Happy path: {req[:100]}",
                    "Boundary empty/null input validation",
                    "Error / unauthorized rejection path",
                ],
            }
        )

    target_symbols = [
        sym.to_dict()
        for fp in changed_files
        for sym in index.symbols_by_file.get(fp, ())[:6]
    ]

    return {
        "framework": framework,
        "prioritized_test_files": prioritized[:20],
        "target_symbols": target_symbols[:20],
        "scenarios": scenarios,
    }
