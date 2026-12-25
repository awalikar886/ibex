from __future__ import annotations

import ast
from collections.abc import Callable
from dataclasses import dataclass, field
import statistics
import time
from typing import Any

from hermes.intelligence.indexer import CodebaseIndex


@dataclass
class PerformanceBottleneck:
    bottleneck_id: str
    category: str  # quadratic_loop | blocking_in_async | n_plus_one_query | sequential_await | repeated_compile
    severity: str  # low | medium | high
    file_path: str
    symbol: str
    line_start: int
    estimated_impact: str
    recommendation: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "bottleneck_id": self.bottleneck_id,
            "category": self.category,
            "severity": self.severity,
            "file_path": self.file_path,
            "symbol": self.symbol,
            "line_start": self.line_start,
            "estimated_impact": self.estimated_impact,
            "recommendation": self.recommendation,
        }


@dataclass
class PerformanceReport:
    analyzed_files: list[str]
    bottlenecks: list[PerformanceBottleneck] = field(default_factory=list)
    summary: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "analyzed_files": list(self.analyzed_files),
            "bottleneck_count": len(self.bottlenecks),
            "bottlenecks": [b.to_dict() for b in self.bottlenecks],
            "summary": self.summary,
        }


def scan_performance_hotspots(
    index: CodebaseIndex,
    *,
    target_files: list[str] | None = None,
) -> PerformanceReport:
    """Static AST profiler detecting nested loops, blocking calls inside async functions, and N+1 patterns."""
    files = sorted(target_files) if target_files else sorted(fp for fp in index.file_hashes.keys() if fp.endswith(".py"))
    bottlenecks: list[PerformanceBottleneck] = []

    blocking_calls = {"sleep", "run", "get", "post", "request", "urlopen"}

    for fp in files:
        if not fp.endswith(".py"):
            continue
        text = index.file_texts.get(fp, "")
        if not text:
            continue
        try:
            tree = ast.parse(text)
        except SyntaxError:
            continue

        for node in ast.walk(tree):
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            is_async = isinstance(node, ast.AsyncFunctionDef)

            # Walk statements tracking loop nesting depth
            def _walk_body(
                cur: ast.AST,
                loop_depth: int,
                *,
                _fp: str = fp,
                _fn: str = node.name,
                _async: bool = is_async,
            ) -> None:
                for child in ast.iter_child_nodes(cur):
                    if isinstance(child, (ast.For, ast.AsyncFor, ast.While)):
                        new_depth = loop_depth + 1
                        if new_depth == 2:
                            bottlenecks.append(
                                PerformanceBottleneck(
                                    bottleneck_id=f"quad:{_fp}:{_fn}:{child.lineno}",
                                    category="quadratic_loop",
                                    severity="medium",
                                    file_path=_fp,
                                    symbol=_fn,
                                    line_start=child.lineno,
                                    estimated_impact="Potential O(N^2) runtime growth on larger inputs",
                                    recommendation="Replace inner membership/search loop with a dict/set lookup if order permits.",
                                )
                            )
                        _walk_body(child, new_depth)
                    else:
                        if _async and isinstance(child, ast.Call):
                            call_name = ""
                            if isinstance(child.func, ast.Attribute):
                                mod_part = child.func.value.id if isinstance(child.func.value, ast.Name) else ""
                                call_name = f"{mod_part}.{child.func.attr}" if mod_part else child.func.attr
                                if (mod_part == "time" and child.func.attr == "sleep") or (
                                    mod_part in ("requests", "subprocess") and child.func.attr in blocking_calls
                                ):
                                    bottlenecks.append(
                                        PerformanceBottleneck(
                                            bottleneck_id=f"blocking:{_fp}:{_fn}:{child.lineno}",
                                            category="blocking_in_async",
                                            severity="high",
                                            file_path=_fp,
                                            symbol=_fn,
                                            line_start=child.lineno,
                                            estimated_impact="Blocks asyncio event loop across concurrent requests",
                                            recommendation=f"Replace blocking `{call_name}()` with async equivalent (`asyncio.sleep` / `httpx.AsyncClient` / `to_thread`).",
                                        )
                                    )
                        if loop_depth >= 1 and _async and isinstance(child, ast.Await):
                            # Check N+1 DB/HTTP awaits inside loops
                            inner_txt = ast.unparse(child)
                            if any(tok in inner_txt for tok in (".execute(", ".scalar(", ".fetch", "session.")):
                                bottlenecks.append(
                                    PerformanceBottleneck(
                                        bottleneck_id=f"n_plus_one:{_fp}:{_fn}:{child.lineno}",
                                        category="n_plus_one_query",
                                        severity="high",
                                        file_path=_fp,
                                        symbol=_fn,
                                        line_start=child.lineno,
                                        estimated_impact="Per-iteration async DB/network round-trip scales latency linearly with N",
                                        recommendation="Batch queries before the loop (`WHERE id IN ...`) or gather bounded concurrent awaits.",
                                    )
                                )
                        _walk_body(child, loop_depth)

            _walk_body(node, 0)

    summary = f"Scanned {len(files)} file(s): identified {len(bottlenecks)} candidate performance bottleneck(s)."
    return PerformanceReport(analyzed_files=files, bottlenecks=bottlenecks[:40], summary=summary)


def benchmark_before_after(
    before_fn: Callable[[], Any],
    after_fn: Callable[[], Any],
    *,
    iterations: int = 30,
    warmup: int = 3,
) -> dict[str, Any]:
    """Runs repeatable before/after timing measurements and refuses unverified speedup claims."""
    def _measure(fn: Callable[[], Any]) -> dict[str, float]:
        for _ in range(warmup):
            fn()
        samples_ms: list[float] = []
        for _ in range(max(5, iterations)):
            t0 = time.perf_counter()
            fn()
            samples_ms.append((time.perf_counter() - t0) * 1000.0)
        samples_ms.sort()
        p95_idx = min(len(samples_ms) - 1, int(len(samples_ms) * 0.95))
        return {
            "mean_ms": round(statistics.mean(samples_ms), 4),
            "p50_ms": round(statistics.median(samples_ms), 4),
            "p95_ms": round(samples_ms[p95_idx], 4),
        }

    b = _measure(before_fn)
    a = _measure(after_fn)
    speedup = round(b["mean_ms"] / a["mean_ms"], 3) if a["mean_ms"] > 0 else 1.0
    verified_faster = a["mean_ms"] < b["mean_ms"]
    return {
        "iterations": max(5, iterations),
        "before": b,
        "after": a,
        "speedup_factor": speedup,
        "verified_faster": verified_faster,
        "verdict": (
            f"Measured speedup: {speedup}x faster ({b['mean_ms']}ms -> {a['mean_ms']}ms)"
            if verified_faster
            else f"No improvement verified ({b['mean_ms']}ms -> {a['mean_ms']}ms)"
        ),
    }
