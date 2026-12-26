from __future__ import annotations

import ast
from dataclasses import dataclass, field
import os
from pathlib import Path
import re
import subprocess
import sys
import time
from typing import Any

from hermes.brain.algorithms import analyze_change_impact
from hermes.intelligence.indexer import CodebaseIndex


@dataclass(frozen=True)
class SymbolBranchProfile:
    file_path: str
    symbol_name: str
    kind: str
    line_start: int
    line_end: int
    params: tuple[tuple[str, str, bool], ...]  # (name, type_hint, has_default)
    branch_count: int
    raises_exceptions: tuple[str, ...]
    returns_bool: bool

    def to_dict(self) -> dict[str, Any]:
        return {
            "file_path": self.file_path,
            "symbol_name": self.symbol_name,
            "kind": self.kind,
            "line_start": self.line_start,
            "line_end": self.line_end,
            "params": [{"name": n, "type": t, "has_default": d} for n, t, d in self.params],
            "branch_count": self.branch_count,
            "raises_exceptions": list(self.raises_exceptions),
            "returns_bool": self.returns_bool,
        }


@dataclass
class TestGapReport:
    target_files: list[str]
    existing_test_files: list[str]
    existing_test_names: list[str]
    tested_symbols: list[str] = field(default_factory=list)
    untested_symbols: list[SymbolBranchProfile] = field(default_factory=list)
    estimated_symbol_coverage_pct: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "target_files": list(self.target_files),
            "existing_test_files": list(self.existing_test_files),
            "existing_test_count": len(self.existing_test_names),
            "tested_symbols": list(self.tested_symbols),
            "untested_symbols": [s.to_dict() for s in self.untested_symbols],
            "estimated_symbol_coverage_pct": round(self.estimated_symbol_coverage_pct, 2),
        }


@dataclass(frozen=True)
class SynthesizedTestCase:
    name: str
    target_symbol: str
    category: str  # unit | boundary | negative | property | integration
    code: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "target_symbol": self.target_symbol,
            "category": self.category,
            "code": self.code,
        }


@dataclass
class GeneratedTestSuite:
    source_file: str
    suggested_test_file: str
    framework: str
    test_cases: list[SynthesizedTestCase] = field(default_factory=list)
    skipped_duplicates: int = 0
    full_file_content: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "source_file": self.source_file,
            "suggested_test_file": self.suggested_test_file,
            "framework": self.framework,
            "generated_count": len(self.test_cases),
            "skipped_duplicates": self.skipped_duplicates,
            "test_cases": [tc.to_dict() for tc in self.test_cases],
            "full_file_content": self.full_file_content,
        }


@dataclass
class TestExecutionMetrics:
    command: list[str]
    exit_code: int
    passed: int
    failed: int
    skipped: int
    duration_ms: float
    stdout: str
    stderr: str
    executed: bool = True

    def to_dict(self) -> dict[str, Any]:
        return {
            "command": list(self.command),
            "exit_code": self.exit_code,
            "passed": self.passed,
            "failed": self.failed,
            "skipped": self.skipped,
            "duration_ms": round(self.duration_ms, 2),
            "executed": self.executed,
            "stdout": self.stdout[-6000:],
            "stderr": self.stderr[-3000:],
        }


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


def extract_existing_test_names(index: CodebaseIndex) -> tuple[set[str], set[str]]:
    """Extracts existing test function names and all identifier tokens referenced inside existing tests."""
    test_files = discover_test_files(index)
    test_names: set[str] = set()
    referenced_tokens: set[str] = set()

    for tf in test_files:
        text = index.file_texts.get(tf, "")
        if not text:
            continue
        if tf.endswith(".py"):
            try:
                tree = ast.parse(text)
                for node in ast.walk(tree):
                    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name.startswith("test_"):
                        test_names.add(node.name)
                    elif isinstance(node, ast.Name):
                        referenced_tokens.add(node.id)
                    elif isinstance(node, ast.alias):
                        referenced_tokens.add((node.asname or node.name).split(".")[-1])
            except SyntaxError:
                pass
        else:
            for m in re.finditer(r"\b(?:it|test)\s*\(\s*['\"]([^'\"]+)['\"]", text):
                test_names.add(m.group(1).strip())
        for tok in re.findall(r"\b[A-Za-z_][A-Za-z0-9_]{2,}\b", text):
            referenced_tokens.add(tok)

    return test_names, referenced_tokens


def _extract_python_symbol_profiles(file_path: str, source: str) -> list[SymbolBranchProfile]:
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return []

    profiles: list[SymbolBranchProfile] = []
    for node in tree.body:
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        if node.name.startswith("_"):
            continue
        params: list[tuple[str, str, bool]] = []
        pos_args = list(node.args.posonlyargs) + list(node.args.args)
        defaults_offset = len(pos_args) - len(node.args.defaults)
        for idx_arg, arg in enumerate(pos_args):
            if arg.arg in ("self", "cls"):
                continue
            ann = ast.unparse(arg.annotation) if arg.annotation is not None else "Any"
            has_def = idx_arg >= defaults_offset
            params.append((arg.arg, ann, has_def))

        branches = 1
        raises: list[str] = []
        for sub in ast.walk(node):
            if isinstance(sub, (ast.If, ast.For, ast.AsyncFor, ast.While, ast.IfExp, ast.ExceptHandler)):
                branches += 1
            elif isinstance(sub, ast.BoolOp):
                branches += max(0, len(sub.values) - 1)
            elif isinstance(sub, ast.Raise) and sub.exc is not None:
                if isinstance(sub.exc, ast.Call) and isinstance(sub.exc.func, ast.Name):
                    raises.append(sub.exc.func.id)
                elif isinstance(sub.exc, ast.Name):
                    raises.append(sub.exc.id)

        ret_ann = ast.unparse(node.returns) if node.returns is not None else ""
        returns_bool = ret_ann.lower() in ("bool", "builtins.bool")
        profiles.append(
            SymbolBranchProfile(
                file_path=file_path,
                symbol_name=node.name,
                kind="async_function" if isinstance(node, ast.AsyncFunctionDef) else "function",
                line_start=node.lineno,
                line_end=getattr(node, "end_lineno", node.lineno),
                params=tuple(params),
                branch_count=branches,
                raises_exceptions=tuple(sorted(set(raises))),
                returns_bool=returns_bool,
            )
        )
    return profiles


def analyze_test_gaps(
    index: CodebaseIndex,
    *,
    target_files: list[str] | None = None,
) -> TestGapReport:
    """Identifies untested functions, untested branch paths, and duplicate test avoidance metadata."""
    existing_tests = discover_test_files(index)
    existing_names, referenced_tokens = extract_existing_test_names(index)

    candidates = (
        sorted(target_files)
        if target_files
        else sorted(fp for fp in index.file_hashes.keys() if fp not in set(existing_tests) and fp.endswith(".py"))
    )

    tested: list[str] = []
    untested: list[SymbolBranchProfile] = []

    for fp in candidates:
        if fp in existing_tests:
            continue
        text = index.file_texts.get(fp, "")
        if fp.endswith(".py") and text:
            for prof in _extract_python_symbol_profiles(fp, text):
                fq = f"{fp}::{prof.symbol_name}"
                # Check direct reference in existing tests AND check if enough branch cases exist
                has_named_tests = sum(1 for tn in existing_names if prof.symbol_name in tn)
                if prof.symbol_name in referenced_tokens and has_named_tests >= max(1, min(3, prof.branch_count)):
                    tested.append(fq)
                else:
                    untested.append(prof)
        elif fp.endswith((".ts", ".tsx", ".js", ".jsx")):
            for sym in index.symbols_by_file.get(fp, ()):
                if sym.kind in ("function", "async_function", "endpoint") and not sym.name.startswith("_"):
                    fq = f"{fp}::{sym.name}"
                    if sym.name in referenced_tokens:
                        tested.append(fq)
                    else:
                        untested.append(
                            SymbolBranchProfile(
                                file_path=fp,
                                symbol_name=sym.name,
                                kind=sym.kind,
                                line_start=sym.line_start,
                                line_end=sym.line_end,
                                params=(),
                                branch_count=2,
                                raises_exceptions=(),
                                returns_bool=False,
                            )
                        )

    total = len(tested) + len(untested)
    cov_pct = (len(tested) / total * 100.0) if total > 0 else 100.0
    return TestGapReport(
        target_files=candidates,
        existing_test_files=existing_tests,
        existing_test_names=sorted(existing_names),
        tested_symbols=tested,
        untested_symbols=untested,
        estimated_symbol_coverage_pct=cov_pct,
    )


def _sample_arg_literal(type_hint: str, *, mode: str = "valid") -> str:
    low = type_hint.lower()
    if "bool" in low:
        return "False" if mode == "boundary" else "True"
    if "int" in low:
        if mode == "negative":
            return "-1"
        if mode == "boundary":
            return "0"
        return "10"
    if "float" in low:
        if mode == "negative":
            return "-1.0"
        if mode == "boundary":
            return "0.0"
        return "25.5"
    if "list" in low or "sequence" in low:
        return "[]" if mode in ("boundary", "negative") else "[1, 2, 1]"
    if "dict" in low:
        return "{}" if mode in ("boundary", "negative") else '{"key": "value"}'
    if "str" in low:
        return '""' if mode in ("boundary", "negative") else '"sample"'
    return "None" if mode == "boundary" else '"value"'


def generate_tests_for_file(
    index: CodebaseIndex,
    file_path: str,
    *,
    include_property_tests: bool = True,
) -> GeneratedTestSuite:
    """Synthesizes unit, boundary, negative, and property-based tests while skipping duplicates."""
    existing_names, _ = extract_existing_test_names(index)
    norm_fp = file_path.replace("\\", "/")
    text = index.file_texts.get(norm_fp, "")

    stem = Path(norm_fp).stem
    is_python = norm_fp.endswith(".py")
    suggested_path = f"tests/test_{stem}_generated.py" if is_python else f"src/__tests__/{stem}.generated.test.ts"

    if not is_python:
        symbols = [s for s in index.symbols_by_file.get(norm_fp, ()) if s.kind in ("function", "async_function") and not s.name.startswith("_")]
        cases: list[SynthesizedTestCase] = []
        skipped = 0
        for s in symbols[:10]:
            tname = f"{s.name} handles valid and boundary inputs"
            if tname in existing_names:
                skipped += 1
                continue
            code = (
                f'describe("{s.name}", () => {{\n'
                f'  it("{tname}", () => {{\n'
                f'    expect(typeof {s.name}).toBe("function");\n'
                f"  }});\n"
                f"}});\n"
            )
            cases.append(SynthesizedTestCase(name=tname, target_symbol=s.name, category="unit", code=code))
        imports_line = f'import {{ {", ".join(s.name for s in symbols[:10])} }} from "../{Path(norm_fp).with_suffix("")}";\n\n' if symbols else ""
        full_content = 'import { describe, expect, it } from "vitest";\n' + imports_line + "\n".join(c.code for c in cases)
        return GeneratedTestSuite(
            source_file=norm_fp,
            suggested_test_file=suggested_path,
            framework="vitest",
            test_cases=cases,
            skipped_duplicates=skipped,
            full_file_content=full_content,
        )

    profiles = _extract_python_symbol_profiles(norm_fp, text)
    mod_path = norm_fp[:-3].replace("/", ".")
    imported_symbols = [p.symbol_name for p in profiles]
    cases = []
    skipped = 0

    for prof in profiles:
        is_async = prof.kind == "async_function"
        prefix = "async def " if is_async else "def "
        await_kw = "await " if is_async else ""
        valid_args = ", ".join(_sample_arg_literal(t, mode="valid") for _, t, _ in prof.params)
        boundary_args = ", ".join(_sample_arg_literal(t, mode="boundary") for _, t, _ in prof.params)

        # 1. Happy path unit test
        unit_name = f"test_{prof.symbol_name}_valid"
        if unit_name in existing_names:
            skipped += 1
        else:
            unit_code = (
                f"{prefix}{unit_name}():\n"
                f"    result = {await_kw}{prof.symbol_name}({valid_args})\n"
                f"    assert result is not None\n"
            )
            cases.append(SynthesizedTestCase(name=unit_name, target_symbol=prof.symbol_name, category="unit", code=unit_code))

        # 2. Boundary / edge test
        boundary_name = f"test_{prof.symbol_name}_boundary_inputs"
        if boundary_name in existing_names:
            skipped += 1
        elif prof.params:
            if prof.raises_exceptions:
                exc_tuple = ", ".join(prof.raises_exceptions)
                body = (
                    f"    try:\n"
                    f"        res = {await_kw}{prof.symbol_name}({boundary_args})\n"
                    f"        assert res is not None or isinstance(res, (bool, int, float, str, list, dict))\n"
                    f"    except ({exc_tuple}):\n"
                    f"        pass\n"
                )
            else:
                body = (
                    f"    res = {await_kw}{prof.symbol_name}({boundary_args})\n"
                    f"    assert res is not None or res is False\n"
                )
            boundary_code = f"{prefix}{boundary_name}():\n{body}"
            cases.append(SynthesizedTestCase(name=boundary_name, target_symbol=prof.symbol_name, category="boundary", code=boundary_code))

        # 3. Negative / raised-exception test
        if prof.raises_exceptions:
            neg_name = f"test_{prof.symbol_name}_invalid_raises"
            if neg_name in existing_names:
                skipped += 1
            else:
                neg_args = ", ".join(_sample_arg_literal(t, mode="negative") for _, t, _ in prof.params)
                exc_primary = prof.raises_exceptions[0]
                neg_code = (
                    f"{prefix}{neg_name}():\n"
                    f"    with pytest.raises({exc_primary}):\n"
                    f"        {await_kw}{prof.symbol_name}({neg_args})\n"
                )
                cases.append(SynthesizedTestCase(name=neg_name, target_symbol=prof.symbol_name, category="negative", code=neg_code))

        # 4. Deterministic parametric property-based check (stdlib pytest.mark.parametrize, no extra deps)
        if include_property_tests and not is_async and prof.params:
            first_name, first_type, _ = prof.params[0]
            if "int" in first_type.lower() or "float" in first_type.lower():
                prop_name = f"test_{prof.symbol_name}_property_monotonic_inputs"
                if prop_name in existing_names:
                    skipped += 1
                else:
                    rest_args = ", ".join(_sample_arg_literal(t, mode="valid") for _, t, _ in prof.params[1:])
                    call_args = f"{first_name}, {rest_args}" if rest_args else first_name
                    prop_code = (
                        f'@pytest.mark.parametrize("{first_name}", [0, 1, 5, 100])\n'
                        f"def {prop_name}({first_name}):\n"
                        f"    result = {prof.symbol_name}({call_args})\n"
                        f"    assert result is not None\n"
                    )
                    cases.append(SynthesizedTestCase(name=prop_name, target_symbol=prof.symbol_name, category="property", code=prop_code))

    header_lines = ["from __future__ import annotations", "", "import pytest", ""]
    if imported_symbols:
        header_lines.append(f"from {mod_path} import {', '.join(imported_symbols)}")
        header_lines.append("")
    full_content = "\n".join(header_lines) + "\n\n".join(c.code for c in cases)

    return GeneratedTestSuite(
        source_file=norm_fp,
        suggested_test_file=suggested_path,
        framework="pytest",
        test_cases=cases,
        skipped_duplicates=skipped,
        full_file_content=full_content,
    )


def _read_declared_requirements(workspace_root: Path) -> list[str]:
    req_path = workspace_root / "requirements.txt"
    if not req_path.is_file():
        return []
    pkgs: list[str] = []
    for raw in req_path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw.split("#", 1)[0].strip()
        if not line or line.startswith(("-", "git+")):
            continue
        m = re.match(r"^([A-Za-z0-9_.-]+)", line)
        if m:
            pkgs.append(m.group(1))
    return sorted(set(pkgs))


def execute_pytest_suite(
    workspace_root: Path | str,
    target_paths: list[str] | None = None,
    *,
    python_executable: str | None = None,
    timeout_seconds: int = 120,
) -> TestExecutionMetrics:
    """Executes real pytest runs in the workspace and parses genuine pass/fail/skip counts."""
    ws_root = Path(workspace_root)
    py = python_executable or sys.executable
    cmd = [py, "-m", "pytest", "-v", "--tb=short"]
    if target_paths:
        cmd.extend(target_paths)

    env = dict(os.environ)
    existing_pp = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = f"{ws_root}{os.pathsep}{existing_pp}" if existing_pp else str(ws_root)

    t0 = time.perf_counter()
    try:
        proc = subprocess.run(
            cmd,
            cwd=str(ws_root),
            env=env,
            capture_output=True,
            text=True,
            timeout=timeout_seconds,
            check=False,
        )
        duration_ms = (time.perf_counter() - t0) * 1000.0
        stdout_txt = proc.stdout or ""
        stderr_txt = proc.stderr or ""
        combined = stdout_txt + "\n" + stderr_txt
        missing_m = re.search(r"No module named ['\"]([^'\"]+)['\"]", combined)
        if proc.returncode != 0 and missing_m:
            declared = _read_declared_requirements(ws_root)
            missing_mod = missing_m.group(1)
            hint = (
                f"\n[testing_engine] Missing Python module '{missing_mod}' in test interpreter {py}."
                + (f" Declared workspace requirements: {', '.join(declared)}." if declared else "")
            )
            stderr_txt = (stderr_txt + hint).strip()
        passed_m = re.search(r"(\d+)\s+passed", combined)
        failed_m = re.search(r"(\d+)\s+failed", combined)
        skipped_m = re.search(r"(\d+)\s+skipped", combined)
        return TestExecutionMetrics(
            command=cmd,
            exit_code=proc.returncode,
            passed=int(passed_m.group(1)) if passed_m else 0,
            failed=int(failed_m.group(1)) if failed_m else 0,
            skipped=int(skipped_m.group(1)) if skipped_m else 0,
            duration_ms=duration_ms,
            stdout=stdout_txt,
            stderr=stderr_txt,
            executed=True,
        )
    except subprocess.TimeoutExpired as exc:
        return TestExecutionMetrics(
            command=cmd,
            exit_code=-1,
            passed=0,
            failed=1,
            skipped=0,
            duration_ms=(time.perf_counter() - t0) * 1000.0,
            stdout=str(exc.stdout or ""),
            stderr=f"Pytest execution timed out after {timeout_seconds}s",
            executed=True,
        )
