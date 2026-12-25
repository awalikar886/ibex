from __future__ import annotations

import ast
from dataclasses import dataclass, field
from typing import Any

from hermes.intelligence.indexer import CodebaseIndex


@dataclass
class RefactoringFinding:
    finding_id: str
    category: str  # duplicate_code | high_complexity | oversized_module | oversized_class | circular_dependency | unused_import | deep_nesting
    severity: str  # info | low | medium | high
    file_path: str
    symbol: str
    line_start: int
    line_end: int
    metric_value: float
    threshold: float
    message: str
    suggested_patch: dict[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "finding_id": self.finding_id,
            "category": self.category,
            "severity": self.severity,
            "file_path": self.file_path,
            "symbol": self.symbol,
            "line_start": self.line_start,
            "line_end": self.line_end,
            "metric_value": self.metric_value,
            "threshold": self.threshold,
            "message": self.message,
            "suggested_patch": self.suggested_patch,
        }


@dataclass
class RefactoringReport:
    analyzed_files: list[str]
    findings: list[RefactoringFinding] = field(default_factory=list)
    complexity_by_symbol: dict[str, int] = field(default_factory=dict)
    duplication_pairs: list[dict[str, Any]] = field(default_factory=list)
    circular_dependencies: list[list[str]] = field(default_factory=list)
    before_metrics: dict[str, Any] = field(default_factory=dict)
    summary: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "analyzed_files": list(self.analyzed_files),
            "findings": [f.to_dict() for f in self.findings],
            "complexity_by_symbol": dict(self.complexity_by_symbol),
            "duplication_pairs": list(self.duplication_pairs),
            "circular_dependencies": list(self.circular_dependencies),
            "before_metrics": dict(self.before_metrics),
            "summary": self.summary,
        }


def compute_cyclomatic_complexity(node: ast.AST) -> int:
    """Computes McCabe-style cyclomatic complexity of a Python AST node."""
    score = 1
    for sub in ast.walk(node):
        if isinstance(sub, (ast.If, ast.For, ast.AsyncFor, ast.While, ast.IfExp, ast.ExceptHandler, ast.With, ast.AsyncWith)):
            score += 1
        elif isinstance(sub, ast.BoolOp):
            score += max(0, len(sub.values) - 1)
        elif isinstance(sub, ast.comprehension):
            score += 1 + len(sub.ifs)
        elif hasattr(ast, "Match") and isinstance(sub, ast.Match):  # Python 3.10+
            score += max(0, len(sub.cases) - 1)
    return score


def compute_max_nesting_depth(node: ast.AST) -> int:
    """Computes maximum control-flow nesting depth within a function/method AST."""
    branch_types = (ast.If, ast.For, ast.AsyncFor, ast.While, ast.Try, ast.With, ast.AsyncWith)

    def _walk(cur: ast.AST, depth: int) -> int:
        best = depth
        for child in ast.iter_child_nodes(cur):
            next_depth = depth + 1 if isinstance(child, branch_types) else depth
            best = max(best, _walk(child, next_depth))
        return best

    return _walk(node, 0)


class _AstNormalizer(ast.NodeTransformer):
    """Normalizes identifier names/constants so structurally identical code blocks produce matching signatures."""

    def visit_FunctionDef(self, node: ast.FunctionDef) -> ast.AST:
        node.name = "FN"
        node.lineno = 0
        node.decorator_list = []
        return self.generic_visit(node)

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> ast.AST:
        node.name = "FN"
        node.lineno = 0
        node.decorator_list = []
        return self.generic_visit(node)

    def visit_arg(self, node: ast.arg) -> ast.AST:
        node.arg = "ARG"
        node.annotation = None
        return node

    def visit_Name(self, node: ast.Name) -> ast.AST:
        node.id = "VAR"
        return node


def normalized_function_signature(node: ast.FunctionDef | ast.AsyncFunctionDef) -> str:
    clone = ast.fix_missing_locations(ast.parse(ast.unparse(node)).body[0])
    norm = _AstNormalizer().visit(clone)
    return ast.dump(norm, annotate_fields=False, include_attributes=False)


def _find_unused_imports(file_path: str, tree: ast.Module, source: str) -> list[RefactoringFinding]:
    """Detects safely removable unused imports via AST Load references + __all__ + type annotation strings."""
    lines = source.splitlines()
    # Skip __future__ and typing.TYPE_CHECKING blocks or __init__.py re-exports
    if file_path.endswith("__init__.py"):
        return []

    used_names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Name) and not isinstance(node.ctx, ast.Store):
            used_names.add(node.id)
        elif isinstance(node, ast.Attribute):
            root: ast.AST = node.value
            while isinstance(root, ast.Attribute):
                root = root.value
            if isinstance(root, ast.Name):
                used_names.add(root.id)
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            # Quoted forward type annotations (e.g., "CodebaseIndex")
            for tok in node.value.replace("[", " ").replace("]", " ").replace("|", " ").split():
                used_names.add(tok.strip(",:()"))

    # Also treat names in __all__ as used
    for stmt in tree.body:
        if isinstance(stmt, ast.Assign):
            for tgt in stmt.targets:
                if isinstance(tgt, ast.Name) and tgt.id == "__all__" and isinstance(stmt.value, (ast.List, ast.Tuple, ast.Set)):
                    for elt in stmt.value.elts:
                        if isinstance(elt, ast.Constant) and isinstance(elt.value, str):
                            used_names.add(elt.value)

    findings: list[RefactoringFinding] = []
    for stmt in tree.body:
        if isinstance(stmt, ast.ImportFrom) and stmt.module == "__future__":
            continue
        if not isinstance(stmt, (ast.Import, ast.ImportFrom)):
            continue
        # Single-line whole import statement unused check
        if len(stmt.names) == 1:
            alias = stmt.names[0]
            if alias.name == "*":
                continue
            bound = (alias.asname or alias.name).split(".")[0]
            if bound not in used_names:
                line_idx = stmt.lineno - 1
                raw_line = lines[line_idx] if 0 <= line_idx < len(lines) else ""
                patch = (
                    {
                        "path": file_path,
                        "target_text": raw_line + ("\n" if line_idx + 1 < len(lines) else ""),
                        "replacement_text": "",
                    }
                    if raw_line and stmt.lineno == getattr(stmt, "end_lineno", stmt.lineno)
                    else None
                )
                findings.append(
                    RefactoringFinding(
                        finding_id=f"unused_import:{file_path}:{stmt.lineno}:{bound}",
                        category="unused_import",
                        severity="low",
                        file_path=file_path,
                        symbol=bound,
                        line_start=stmt.lineno,
                        line_end=getattr(stmt, "end_lineno", stmt.lineno),
                        metric_value=1,
                        threshold=0,
                        message=f"Unused import `{bound}` in `{file_path}:{stmt.lineno}`.",
                        suggested_patch=patch,
                    )
                )
        else:
            for alias in stmt.names:
                if alias.name == "*":
                    continue
                bound = (alias.asname or alias.name).split(".")[0]
                if bound not in used_names:
                    findings.append(
                        RefactoringFinding(
                            finding_id=f"unused_import:{file_path}:{stmt.lineno}:{bound}",
                            category="unused_import",
                            severity="low",
                            file_path=file_path,
                            symbol=bound,
                            line_start=stmt.lineno,
                            line_end=getattr(stmt, "end_lineno", stmt.lineno),
                            metric_value=1,
                            threshold=0,
                            message=f"Unused imported symbol `{bound}` in `{file_path}:{stmt.lineno}`.",
                            suggested_patch=None,
                        )
                    )
    return findings


def analyze_refactoring_opportunities(
    index: CodebaseIndex,
    *,
    target_files: list[str] | None = None,
    complexity_threshold: int = 10,
    nesting_threshold: int = 4,
    max_function_lines: int = 60,
    max_class_lines: int = 220,
    max_module_lines: int = 450,
    min_duplicate_lines: int = 6,
) -> RefactoringReport:
    """Inspects ONLY target_files (or all indexed files if None) for structural smells & safe refactorings."""
    files = sorted(target_files) if target_files else sorted(index.file_hashes.keys())
    findings: list[RefactoringFinding] = []
    complexity_map: dict[str, int] = {}
    sig_buckets: dict[str, list[tuple[str, str, int, int]]] = {}
    total_lines = 0
    complexities: list[int] = []

    for fp in files:
        text = index.file_texts.get(fp, "")
        if not text:
            continue
        lines = text.splitlines()
        line_count = len(lines)
        total_lines += line_count

        if line_count > max_module_lines:
            findings.append(
                RefactoringFinding(
                    finding_id=f"oversized_module:{fp}",
                    category="oversized_module",
                    severity="medium",
                    file_path=fp,
                    symbol=fp,
                    line_start=1,
                    line_end=line_count,
                    metric_value=line_count,
                    threshold=max_module_lines,
                    message=f"Module `{fp}` has {line_count} lines (>{max_module_lines}); split cohesive responsibilities.",
                )
            )

        if not fp.endswith(".py"):
            continue
        try:
            tree = ast.parse(text)
        except SyntaxError:
            continue

        findings.extend(_find_unused_imports(fp, tree, text))

        for node in ast.walk(tree):
            if isinstance(node, ast.ClassDef):
                c_end = getattr(node, "end_lineno", node.lineno)
                c_len = c_end - node.lineno + 1
                if c_len > max_class_lines:
                    findings.append(
                        RefactoringFinding(
                            finding_id=f"oversized_class:{fp}:{node.name}",
                            category="oversized_class",
                            severity="medium",
                            file_path=fp,
                            symbol=node.name,
                            line_start=node.lineno,
                            line_end=c_end,
                            metric_value=c_len,
                            threshold=max_class_lines,
                            message=f"Class `{node.name}` spans {c_len} lines (>{max_class_lines}); consider extracting collaborator classes.",
                        )
                    )
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                f_end = getattr(node, "end_lineno", node.lineno)
                f_len = f_end - node.lineno + 1
                cc = compute_cyclomatic_complexity(node)
                depth = compute_max_nesting_depth(node)
                fq = f"{fp}::{node.name}"
                complexity_map[fq] = cc
                complexities.append(cc)

                if cc >= complexity_threshold:
                    findings.append(
                        RefactoringFinding(
                            finding_id=f"high_complexity:{fp}:{node.name}:{node.lineno}",
                            category="high_complexity",
                            severity="high" if cc >= complexity_threshold * 1.5 else "medium",
                            file_path=fp,
                            symbol=node.name,
                            line_start=node.lineno,
                            line_end=f_end,
                            metric_value=cc,
                            threshold=complexity_threshold,
                            message=f"Function `{node.name}` has cyclomatic complexity {cc} (threshold {complexity_threshold}); extract helpers or use early returns.",
                        )
                    )
                if depth >= nesting_threshold:
                    findings.append(
                        RefactoringFinding(
                            finding_id=f"deep_nesting:{fp}:{node.name}:{node.lineno}",
                            category="deep_nesting",
                            severity="medium",
                            file_path=fp,
                            symbol=node.name,
                            line_start=node.lineno,
                            line_end=f_end,
                            metric_value=depth,
                            threshold=nesting_threshold,
                            message=f"Function `{node.name}` reaches nesting depth {depth} (threshold {nesting_threshold}); simplify guards.",
                        )
                    )
                if f_len > max_function_lines:
                    findings.append(
                        RefactoringFinding(
                            finding_id=f"oversized_function:{fp}:{node.name}:{node.lineno}",
                            category="oversized_module",
                            severity="low",
                            file_path=fp,
                            symbol=node.name,
                            line_start=node.lineno,
                            line_end=f_end,
                            metric_value=f_len,
                            threshold=max_function_lines,
                            message=f"Function `{node.name}` spans {f_len} lines (>{max_function_lines}).",
                        )
                    )
                if f_len >= min_duplicate_lines:
                    try:
                        sig = normalized_function_signature(node)
                        sig_buckets.setdefault(sig, []).append((fp, node.name, node.lineno, f_end))
                    except Exception:
                        pass

    duplication_pairs: list[dict[str, Any]] = []
    for _sig, occs in sig_buckets.items():
        if len(occs) >= 2:
            primary = occs[0]
            for dup in occs[1:]:
                duplication_pairs.append(
                    {
                        "original": {"file_path": primary[0], "symbol": primary[1], "line_start": primary[2], "line_end": primary[3]},
                        "duplicate": {"file_path": dup[0], "symbol": dup[1], "line_start": dup[2], "line_end": dup[3]},
                    }
                )
                findings.append(
                    RefactoringFinding(
                        finding_id=f"duplicate_code:{dup[0]}:{dup[1]}:{dup[2]}",
                        category="duplicate_code",
                        severity="medium",
                        file_path=dup[0],
                        symbol=dup[1],
                        line_start=dup[2],
                        line_end=dup[3],
                        metric_value=dup[3] - dup[2] + 1,
                        threshold=min_duplicate_lines,
                        message=f"Function `{dup[1]}` structurally duplicates `{primary[0]}::{primary[1]}`; extract a shared parameterized helper.",
                    )
                )

    circular: list[list[str]] = [
        list(cyc)
        for cyc in index.circular_dependencies
        if any(fp in files for fp in cyc)
    ]
    for cyc in circular:
        findings.append(
            RefactoringFinding(
                finding_id=f"circular_dep:{'->'.join(cyc[:3])}",
                category="circular_dependency",
                severity="high",
                file_path=cyc[0],
                symbol="import_cycle",
                line_start=1,
                line_end=1,
                metric_value=len(cyc),
                threshold=1,
                message=f"Circular dependency cycle detected: {' -> '.join(cyc)}",
            )
        )

    avg_cc = round(sum(complexities) / len(complexities), 2) if complexities else 0.0
    max_cc = max(complexities) if complexities else 0
    before_metrics = {
        "files_analyzed": len(files),
        "total_lines": total_lines,
        "functions_measured": len(complexities),
        "avg_cyclomatic_complexity": avg_cc,
        "max_cyclomatic_complexity": max_cc,
        "unused_import_count": sum(1 for f in findings if f.category == "unused_import"),
        "duplicate_count": len(duplication_pairs),
        "circular_dependency_count": len(circular),
    }

    summary = (
        f"Analyzed {len(files)} file(s): found {len(findings)} refactoring opportunity(ies) "
        f"({before_metrics['unused_import_count']} unused imports, {len(duplication_pairs)} duplicates, "
        f"max complexity={max_cc})."
    )
    return RefactoringReport(
        analyzed_files=files,
        findings=findings,
        complexity_by_symbol=complexity_map,
        duplication_pairs=duplication_pairs,
        circular_dependencies=circular,
        before_metrics=before_metrics,
        summary=summary,
    )


def apply_safe_unused_import_cleanup(source: str, file_path: str = "module.py") -> tuple[str, int]:
    """Removes verified unused single-line imports from Python source cleanly while preserving behavior."""
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return source, 0
    findings = _find_unused_imports(file_path, tree, source)
    removable_lines = {
        f.line_start
        for f in findings
        if f.suggested_patch is not None
    }
    if not removable_lines:
        return source, 0
    new_lines = [
        line
        for idx, line in enumerate(source.splitlines(keepends=True), start=1)
        if idx not in removable_lines
    ]
    return "".join(new_lines), len(removable_lines)


def measure_refactoring_delta(before_source: str, after_source: str) -> dict[str, Any]:
    """Compares before/after AST complexity and line count to quantify refactoring impact."""
    def _stats(src: str) -> dict[str, Any]:
        lines = len(src.splitlines())
        try:
            tree = ast.parse(src)
        except SyntaxError:
            return {"lines": lines, "functions": 0, "avg_complexity": 0.0, "max_complexity": 0}
        ccs = [
            compute_cyclomatic_complexity(n)
            for n in ast.walk(tree)
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
        ]
        return {
            "lines": lines,
            "functions": len(ccs),
            "avg_complexity": round(sum(ccs) / len(ccs), 2) if ccs else 0.0,
            "max_complexity": max(ccs) if ccs else 0,
        }

    b = _stats(before_source)
    a = _stats(after_source)
    return {
        "before": b,
        "after": a,
        "lines_delta": a["lines"] - b["lines"],
        "avg_complexity_delta": round(a["avg_complexity"] - b["avg_complexity"], 2),
        "max_complexity_delta": a["max_complexity"] - b["max_complexity"],
    }
