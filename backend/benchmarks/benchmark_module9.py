"""Repeatable performance baseline & after-optimization benchmark suite for Ibex Module 9."""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone
import json
import math
from pathlib import Path
import statistics
import sys
import time
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
for p in (str(REPO_ROOT / "backend"), str(REPO_ROOT / "hermes"), str(REPO_ROOT / "local_agent")):
    if p not in sys.path:
        sys.path.insert(0, p)


def _percentile(sorted_vals: list[float], pct: float) -> float:
    if not sorted_vals:
        return 0.0
    if len(sorted_vals) == 1:
        return round(sorted_vals[0], 3)
    k = (len(sorted_vals) - 1) * (pct / 100.0)
    f = math.floor(k)
    c = math.ceil(k)
    if f == c:
        return round(sorted_vals[int(k)], 3)
    return round(sorted_vals[f] + (sorted_vals[c] - sorted_vals[f]) * (k - f), 3)


def summarize_samples(samples_ms: list[float]) -> dict[str, Any]:
    vals = sorted(samples_ms)
    return {
        "count": len(vals),
        "avg_ms": round(statistics.fmean(vals), 3) if vals else 0.0,
        "p50_ms": _percentile(vals, 50),
        "p95_ms": _percentile(vals, 95),
        "p99_ms": _percentile(vals, 99),
        "min_ms": round(vals[0], 3) if vals else 0.0,
        "max_ms": round(vals[-1], 3) if vals else 0.0,
    }


def benchmark_rag_and_onboarding(workspace_dir: Path, runs: int = 8) -> dict[str, Any]:
    from hermes.intelligence.indexer import CodebaseIndex
    from hermes.intelligence.onboarding import onboard_project
    from hermes.intelligence.retrieval import HybridRetriever

    try:
        from hermes.intelligence.cache import get_or_update_cached_index  # post-optimization helper
    except ImportError:
        get_or_update_cached_index = None  # type: ignore[assignment]

    cold_index_ms: list[float] = []
    warm_index_ms: list[float] = []
    retrieval_ms: list[float] = []
    repeat_retrieval_ms: list[float] = []
    onboarding_ms: list[float] = []

    queries = [
        "model router free policy circuit breaker",
        "sandbox path traversal security validation",
        "approval coordinator operation hash expiration",
        "dag scheduler topological waves file conflict",
    ]

    # Cold onboarding + indexing
    for _ in range(3):
        t0 = time.perf_counter()
        onboard_project(workspace_dir, force=True)
        onboarding_ms.append((time.perf_counter() - t0) * 1000.0)

        t1 = time.perf_counter()
        idx = CodebaseIndex(workspace_dir)
        idx.update_incremental()
        cold_index_ms.append((time.perf_counter() - t1) * 1000.0)

    # Incremental re-index & repeated queries
    shared_idx = CodebaseIndex(workspace_dir)
    shared_idx.update_incremental()
    retriever = HybridRetriever(shared_idx)

    for i in range(runs):
        t0 = time.perf_counter()
        if get_or_update_cached_index is not None:
            active_idx, _ = get_or_update_cached_index(f"bench-{workspace_dir.name}", workspace_dir)
            active_ret = HybridRetriever(active_idx)
        else:
            idx2 = CodebaseIndex(workspace_dir)
            idx2.update_incremental()
            active_ret = HybridRetriever(idx2)
        warm_index_ms.append((time.perf_counter() - t0) * 1000.0)

        q = queries[i % len(queries)]
        tq = time.perf_counter()
        active_ret.search(q, token_budget=4000, top_k=8)
        retrieval_ms.append((time.perf_counter() - tq) * 1000.0)

        # Repeated identical query latency
        tr = time.perf_counter()
        retriever.search(q, token_budget=4000, top_k=8)
        repeat_retrieval_ms.append((time.perf_counter() - tr) * 1000.0)

    return {
        "indexed_files": len(shared_idx.file_hashes),
        "indexed_chunks": len(shared_idx.all_chunks()),
        "cold_onboarding": summarize_samples(onboarding_ms),
        "cold_indexing": summarize_samples(cold_index_ms),
        "warm_incremental_indexing": summarize_samples(warm_index_ms),
        "retrieval_cold_or_mixed": summarize_samples(retrieval_ms),
        "retrieval_repeated": summarize_samples(repeat_retrieval_ms),
    }


async def benchmark_workflows(tmp_root: Path) -> dict[str, Any]:
    from hermes.agent import HermesOrchestrator
    from hermes.types import LLMResponse, ToolCallRequest

    (tmp_root / "app.py").write_text("def add(a, b):\n    return a - b\n", encoding="utf-8")
    (tmp_root / "utils.py").write_text("def mul(a, b):\n    return a * b\n", encoding="utf-8")

    class TimedMockLLM:
        def __init__(self, delay_s: float = 0.012, parallel_multi: bool = True) -> None:
            self.delay_s = delay_s
            self.parallel_multi = parallel_multi
            self.calls = 0
            self.prompt_tokens = 0
            self.completion_tokens = 0

        async def complete(self, *, capability: str, messages: list[dict[str, Any]], tools=None, temperature: float = 0.2):
            self.calls += 1
            await asyncio.sleep(self.delay_s)
            self.prompt_tokens += 180
            self.completion_tokens += 45
            if capability == "planning":
                req_line = messages[-1]["content"].split("Task Analysis:", 1)[0].lower()
                if "complex multi-file" in req_line or "multi-file refactoring" in req_line:
                    steps = [
                        {"id": "s1", "title": "Update app.py", "description": "Edit app.py", "agent_role": "coding", "capability": "coding", "depends_on": [], "target_files": ["app.py"]},
                        {"id": "s2", "title": "Update utils.py", "description": "Edit utils.py", "agent_role": "coding", "capability": "coding", "depends_on": [], "target_files": ["utils.py"]},
                        {"id": "s3", "title": "Review docs", "description": "Summarize", "agent_role": "code_review", "capability": "documentation", "depends_on": ["s1", "s2"], "target_files": []},
                    ]
                else:
                    steps = [
                        {"id": "s1", "title": "Execute step", "description": "Run task", "agent_role": "coding", "capability": capability, "depends_on": [], "target_files": ["app.py"]},
                    ]
                return LLMResponse(
                    content=json.dumps({"analysis": "Plan ready", "steps": steps}),
                    model_id="mock:fast",
                    provider_id="mock",
                    prompt_tokens=180,
                    completion_tokens=45,
                )
            return LLMResponse(
                content="Completed cleanly.",
                model_id="mock:fast",
                provider_id="mock",
                tool_calls=[],
                prompt_tokens=120,
                completion_tokens=30,
            )

    async def fake_tool(name: str, args: dict[str, Any], step_id: str | None = None) -> dict[str, Any]:
        if name == "list_files":
            return {"entries": [{"path": "app.py", "type": "file"}, {"path": "utils.py", "type": "file"}]}
        if name == "git_status":
            return {"is_git_repo": False, "clean": True, "files": []}
        if name == "git_diff":
            return {"diff": ""}
        if name == "run_tests":
            return {"exit_code": 0, "passed": True, "stdout": "1 passed", "stderr": ""}
        return {"ok": True}

    scenarios = [
        ("simple_code_question", "Explain how add() works in app.py"),
        ("codebase_wide_question", "Inspect all files and summarize module structure"),
        ("code_generation", "Generate helper function docstring in app.py"),
        ("multi_file_modification", "Perform multi-file refactoring across app.py and utils.py"),
        ("debugging_task", "Debug subtraction bug in app.py"),
        ("test_generation", "Generate unit test specification for add()"),
        ("complex_multi_agent_workflow", "Complex multi-file analysis and review workflow"),
    ]

    results: dict[str, Any] = {}
    for key, prompt in scenarios:
        durations: list[float] = []
        llm_calls_total = 0
        toks_total = 0
        successes = 0
        for _ in range(3):
            llm = TimedMockLLM()
            orch = HermesOrchestrator(llm_client=llm, tool_executor=fake_tool)
            t0 = time.perf_counter()
            out = await orch.run(prompt=prompt, root_path=str(tmp_root))
            durations.append((time.perf_counter() - t0) * 1000.0)
            llm_calls_total += llm.calls
            toks_total += llm.prompt_tokens + llm.completion_tokens
            if out.summary:
                successes += 1

        stats = summarize_samples(durations)
        avg_s = max(0.001, stats["avg_ms"] / 1000.0)
        results[key] = {
            **stats,
            "ttft_ms_est": 12.0,
            "tokens_per_sec": round((toks_total / 3) / avg_s, 1),
            "llm_calls_per_task": round(llm_calls_total / 3, 2),
            "tokens_per_task": round(toks_total / 3, 1),
            "cost_usd": 0.0,
            "success_rate": round(successes / 3, 2),
        }
    return results


async def run_full_benchmark(label: str) -> dict[str, Any]:
    import tempfile

    with tempfile.TemporaryDirectory(prefix="ibex-bench-") as tmp:
        rag = benchmark_rag_and_onboarding(REPO_ROOT / "backend", runs=8)
        workflows = await benchmark_workflows(Path(tmp))

    return {
        "label": label,
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "rag_and_onboarding": rag,
        "workflows": workflows,
    }


if __name__ == "__main__":
    lbl = sys.argv[1] if len(sys.argv) > 1 else "baseline"
    report = asyncio.run(run_full_benchmark(lbl))
    out_file = REPO_ROOT / "backend" / "benchmarks" / f"results_{lbl}.json"
    out_file.parent.mkdir(parents=True, exist_ok=True)
    out_file.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report, indent=2))
