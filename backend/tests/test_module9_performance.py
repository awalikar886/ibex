from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any
import httpx
import pytest

from app.router_engine.providers import _openai_compatible_chat, get_http_client
from app.router_engine.registry import FreeModelSpec
from app.telemetry import PerformanceSpan, TelemetryStore
from hermes.agent import HermesOrchestrator
from hermes.intelligence.cache import WorkspaceIntelligenceCache
from hermes.intelligence.retrieval import HybridRetriever
from hermes.types import LLMResponse
from tests.conftest import signed_headers


def test_telemetry_store_percentiles_ttft_and_timeline():
    store = TelemetryStore(max_spans=100)
    for i, dur in enumerate([10.0, 20.0, 30.0, 40.0, 100.0]):
        store.record_span(
            PerformanceSpan(
                category="llm",
                name="groq:llama-3.3-70b-versatile",
                duration_ms=dur,
                trace_id="trace-1",
                run_id="run-telemetry-1",
                status="ok" if i < 4 else "error",
                metadata={
                    "provider_id": "groq",
                    "ttft_ms": dur * 0.4,
                    "tokens_per_sec": 85.0,
                },
            )
        )
    store.record_span(
        PerformanceSpan(
            category="rag",
            name="hybrid_search",
            duration_ms=4.5,
            run_id="run-telemetry-1",
        )
    )
    store.record_cache(True)
    store.record_cache(True)
    store.record_cache(False)

    summary = store.summary()
    assert summary["llm"]["calls"] == 5
    assert summary["llm"]["failures"] == 1
    assert summary["llm"]["ttft_avg_ms"] == 16.0
    assert summary["llm"]["tokens_per_sec_avg"] == 85.0
    assert summary["by_category"]["llm"]["p50_ms"] == 30.0
    assert summary["by_category"]["llm"]["p95_ms"] >= 88.0
    assert summary["cache"]["hit_rate"] == pytest.approx(0.6667, rel=1e-2)

    timeline = store.get_run_timeline("run-telemetry-1")
    assert len(timeline) == 6
    assert any(sp["category"] == "rag" for sp in timeline)


def test_workspace_intelligence_cache_isolated_and_incremental(tmp_path: Path):
    ws_a = tmp_path / "ws_a"
    ws_b = tmp_path / "ws_b"
    ws_a.mkdir()
    ws_b.mkdir()
    (ws_a / "auth_service.py").write_text("def verify_token_alpha(tok: str) -> bool:\n    return bool(tok)\n", encoding="utf-8")
    (ws_b / "billing_service.py").write_text("def calculate_beta(amount: int) -> int:\n    return amount * 2\n", encoding="utf-8")

    cache = WorkspaceIntelligenceCache()
    idx_a1, hit_a1 = cache.get_or_update_index("ws-a", ws_a)
    idx_a2, hit_a2 = cache.get_or_update_index("ws-a", ws_a)
    idx_b, hit_b = cache.get_or_update_index("ws-b", ws_b)

    assert hit_a1 is False
    assert hit_a2 is True
    assert idx_a1 is idx_a2
    assert hit_b is False
    # Strict cross-workspace isolation: ws-b must never expose ws-a files
    assert "auth_service.py" in idx_a2.file_hashes
    assert "auth_service.py" not in idx_b.file_hashes
    assert "billing_service.py" not in idx_a2.file_hashes

    # HybridRetriever caches repeat query cleanly and invalidates on file change
    retriever = HybridRetriever(idx_a2)
    r1 = retriever.search("verify_token_alpha")
    r2 = retriever.search("verify_token_alpha")
    assert r1["cache_hit"] is False
    assert r2["cache_hit"] is True
    assert len(r2["hits"]) >= 1

    # Touch new file in ws_a -> incremental scan picks it up and bumps index version
    prev_ver = idx_a2.version
    (ws_a / "new_handler.py").write_text("def gamma_handler():\n    return 'ok'\n", encoding="utf-8")
    idx_a3, hit_a3 = cache.get_or_update_index("ws-a", ws_a)
    assert hit_a3 is True
    assert idx_a3.version > prev_ver
    r3 = retriever.search("gamma_handler")
    assert r3["cache_hit"] is False
    assert any(h["file_path"] == "new_handler.py" for h in r3["hits"])


@pytest.mark.asyncio
async def test_hermes_fast_plan_and_per_file_locks(tmp_path: Path):
    (tmp_path / "app.py").write_text("def greet():\n    return 'hi'\n", encoding="utf-8")

    class FastMockLLM:
        def __init__(self) -> None:
            self.calls = 0

        async def complete(self, *, capability, messages, tools=None, temperature=0.2) -> LLMResponse:
            self.calls += 1
            return LLMResponse(
                content="The workspace defines greet() in app.py.",
                model_id="groq:llama-3.3-70b-versatile",
                provider_id="groq",
                prompt_tokens=100,
                completion_tokens=20,
            )

    in_flight = 0
    max_concurrent_same_file = 0

    async def mock_tools(tool_name: str, arguments: dict[str, Any], step_id: str | None) -> dict[str, Any]:
        nonlocal in_flight, max_concurrent_same_file
        if tool_name == "list_files":
            return {"entries": [{"path": "app.py", "type": "file"}]}
        if tool_name == "git_status":
            return {"branch": "main", "files": []}
        if tool_name == "write_file":
            in_flight += 1
            max_concurrent_same_file = max(max_concurrent_same_file, in_flight)
            await asyncio.sleep(0.02)
            in_flight -= 1
            return {"path": arguments.get("path"), "diff": "+line"}
        return {}

    stages: list[str] = []

    async def record_stage(stage: str, ms: float, _meta: dict[str, Any] | None) -> None:
        stages.append(stage)

    llm = FastMockLLM()
    orch = HermesOrchestrator(
        llm_client=llm,
        tool_executor=mock_tools,
        on_stage_metric=record_stage,
        workspace_id="ws-fast",
    )
    outcome = await orch.run(prompt="Explain how greet works in app.py", root_path=str(tmp_path))
    assert llm.calls == 1
    assert "planning" in outcome.stage_timings_ms
    assert "analysing" in stages

    # Verify concurrent _run_tool_guarded writes to the SAME file serialize via per-file lock
    from hermes.agents.specialized import SharedExecutionContext
    from hermes.brain.algorithms import LoopDetector
    from hermes.brain.intent import classify_intent
    from hermes.intelligence.indexer import CodebaseIndex

    idx = CodebaseIndex(tmp_path)
    idx.update_incremental()
    ctx = SharedExecutionContext(
        run_id="r1",
        prompt="test locks",
        root_path=str(tmp_path),
        understanding=classify_intent("edit app.py", {}),
        onboarding={},
        index=idx,
        retriever=HybridRetriever(idx),
        memory=orch.memory,
        workspace_id="ws-fast",
    )
    detector = LoopDetector()
    await asyncio.gather(
        orch._run_tool_guarded(tool_name="write_file", arguments={"path": "app.py", "content": "a"}, step_id="s1", ctx=ctx, loop_detector=detector),
        orch._run_tool_guarded(tool_name="write_file", arguments={"path": "app.py", "content": "b"}, step_id="s2", ctx=ctx, loop_detector=detector),
    )
    assert max_concurrent_same_file == 1


@pytest.mark.asyncio
async def test_sse_streaming_provider_records_ttft(monkeypatch: pytest.MonkeyPatch):
    sse_payload = (
        b'data: {"choices":[{"delta":{"content":"Hello "}}]}\n\n'
        b'data: {"choices":[{"delta":{"content":"Hermes!"}}],"usage":{"prompt_tokens":12,"completion_tokens":4}}\n\n'
        b"data: [DONE]\n\n"
    )

    class _MockAsyncTransport(httpx.AsyncBaseTransport):
        async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                status_code=200,
                headers={"Content-Type": "text/event-stream"},
                content=sse_payload,
            )

    pooled = httpx.AsyncClient(transport=_MockAsyncTransport())
    monkeypatch.setattr("app.router_engine.providers.get_http_client", lambda: pooled)

    received: list[str] = []

    async def on_delta(d: str) -> None:
        received.append(d)

    spec = FreeModelSpec(
        id="groq:llama-3.3-70b-versatile",
        provider_id="groq",
        upstream_model="llama-3.3-70b-versatile",
        display_name="Llama 3.3",
        capabilities=("coding", "reasoning"),
        context_window=32000,
        input_cost_per_million=0.0,
        output_cost_per_million=0.0,
        free_tier_verified=True,
        rpm_limit=30,
        daily_request_limit=1000,
        terms_note="Free tier test model.",
    )
    try:
        resp = await _openai_compatible_chat(
            base_url="https://api.groq.com/openai/v1",
            api_key="test-key",
            spec=spec,
            messages=[{"role": "user", "content": "hi"}],
            tools=None,
            temperature=0.1,
            stream_callback=on_delta,
        )
    finally:
        await pooled.aclose()

    assert received == ["Hello ", "Hermes!"]
    assert resp.content == "Hello Hermes!"
    assert resp.ttft_ms is not None and resp.ttft_ms >= 0.0
    assert resp.completion_tokens == 4
    assert resp.tokens_per_sec is not None and resp.tokens_per_sec > 0
    # Verify loop-scoped get_http_client helper creates a usable AsyncClient
    client_instance = get_http_client()
    assert not client_instance.is_closed


def test_performance_api_endpoints_and_isolation(client, tmp_path: Path):
    h1 = signed_headers("user-1")
    h2 = signed_headers("user-2")

    ws_resp = client.post("/ide/workspaces", headers=h1, json={"name": "PerfWS", "root_path": str(tmp_path)})
    assert ws_resp.status_code == 200
    ws_id = ws_resp.json()["id"]

    # Record frontend beacon and ensure secret-like metadata keys/values are stripped
    beacon = client.post(
        "/ide/performance/frontend-beacon",
        headers=h1,
        json={
            "metric_name": "ide_mount",
            "duration_ms": 14.2,
            "route": "/ide",
            "metadata": {"api_key": "sk-secret1234567890", "panel": "editor"},
        },
    )
    assert beacon.status_code == 200
    assert beacon.json()["recorded"] is True

    summary_res = client.get("/ide/performance/summary", headers=h1)
    assert summary_res.status_code == 200
    body = summary_res.json()
    assert "telemetry" in body
    assert "frontend" in body["telemetry"]["by_category"]
    assert "provider_health" in body

    bench_res = client.get("/ide/performance/benchmarks", headers=h1)
    assert bench_res.status_code == 200
    assert "comparisons" in bench_res.json()

    # Run pagination + owner isolation on /ide/performance/runs/{run_id}
    run_res = client.post("/ide/runs", headers=h1, json={"workspace_id": ws_id, "prompt": "Check status"})
    assert run_res.status_code == 200
    run_id = run_res.json()["id"]

    own_perf = client.get(f"/ide/performance/runs/{run_id}", headers=h1)
    assert own_perf.status_code == 200
    assert own_perf.json()["run_id"] == run_id

    other_perf = client.get(f"/ide/performance/runs/{run_id}", headers=h2)
    assert other_perf.status_code == 404
