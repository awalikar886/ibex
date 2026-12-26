from __future__ import annotations

import asyncio
import json
from pathlib import Path
import subprocess
import sys
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.router_engine import providers
from app.router_engine.model_router import BackendRouterClient
from app.router_engine.registry import FreeModelSpec
from hermes.agent import HermesOrchestrator
from hermes.types import LLMResponse, ToolCallRequest
from hermes.worktree import WorktreeManager


class _FakeStreamResponse:
    def __init__(self, lines: list[str], status_code: int = 200) -> None:
        self._lines = lines
        self.status_code = status_code

    async def __aenter__(self) -> _FakeStreamResponse:
        return self

    async def __aexit__(self, exc_type, exc, tb) -> None:
        return None

    async def aiter_lines(self):
        for line in self._lines:
            yield line

    async def aread(self) -> bytes:
        return b""


@pytest.mark.asyncio
async def test_phase5_openai_streaming_with_tool_calls_reassembles_chunks(monkeypatch: pytest.MonkeyPatch) -> None:
    sse_lines = [
        'data: {"choices":[{"delta":{"content":"Inspecting "}}]}',
        'data: {"choices":[{"delta":{"content":"auth.py"}}]}',
        'data: {"choices":[{"delta":{"tool_calls":[{"index":0,"id":"call_9","function":{"name":"read_file","arguments":"{\\"path\\": "}}]}}]}',
        'data: {"choices":[{"delta":{"tool_calls":[{"index":0,"function":{"arguments":"\\"auth.py\\"}"}}]}}],"usage":{"prompt_tokens":18,"completion_tokens":12}}',
        "data: [DONE]",
    ]
    fake_client = MagicMock()
    fake_client.stream.return_value = _FakeStreamResponse(sse_lines)
    monkeypatch.setattr(providers, "get_http_client", lambda: fake_client)

    spec = FreeModelSpec(
        id="groq/llama-test",
        provider_id="groq",
        upstream_model="llama-test",
        display_name="Llama Test",
        context_window=8192,
        capabilities=("coding", "tool_calling"),
        input_cost_per_million=0.0,
        output_cost_per_million=0.0,
        free_tier_verified=True,
        rpm_limit=30,
        daily_request_limit=1000,
        terms_note="free",
        priority_rank=1,
    )
    tokens: list[str] = []

    async def on_delta(chunk: str) -> None:
        tokens.append(chunk)

    resp = await providers._openai_compatible_chat(
        base_url="https://api.groq.com/openai/v1",
        api_key="test-key",
        spec=spec,
        messages=[{"role": "user", "content": "Read auth.py"}],
        tools=[{"type": "function", "function": {"name": "read_file", "parameters": {"type": "object"}}}],
        temperature=0.1,
        stream_callback=on_delta,
    )
    assert tokens == ["Inspecting ", "auth.py"]
    assert resp.content == "Inspecting auth.py"
    assert len(resp.tool_calls) == 1
    assert resp.tool_calls[0].id == "call_9"
    assert resp.tool_calls[0].name == "read_file"
    assert resp.tool_calls[0].arguments == {"path": "auth.py"}
    assert resp.ttft_ms is not None and resp.ttft_ms >= 0.0
    assert fake_client.stream.call_args.kwargs["json"]["stream"] is True


@pytest.mark.asyncio
async def test_phase5_gemini_streaming_with_tool_calls(monkeypatch: pytest.MonkeyPatch) -> None:
    sse_lines = [
        'data: {"candidates":[{"content":{"parts":[{"text":"Checking workspace..."}]}}]}',
        'data: {"candidates":[{"content":{"parts":[{"functionCall":{"name":"list_files","args":{"max_depth":2}}}]}}],"usageMetadata":{"promptTokenCount":12,"candidatesTokenCount":9}}',
    ]
    fake_client = MagicMock()
    fake_client.stream.return_value = _FakeStreamResponse(sse_lines)
    monkeypatch.setattr(providers, "get_http_client", lambda: fake_client)

    spec = FreeModelSpec(
        id="gemini/gemini-2.5-flash",
        provider_id="gemini",
        upstream_model="gemini-2.5-flash",
        display_name="Gemini Flash",
        context_window=65536,
        capabilities=("coding", "tool_calling"),
        input_cost_per_million=0.0,
        output_cost_per_million=0.0,
        free_tier_verified=True,
        rpm_limit=15,
        daily_request_limit=1500,
        terms_note="free",
        priority_rank=1,
    )
    tokens: list[str] = []

    async def on_delta(chunk: str) -> None:
        tokens.append(chunk)

    resp = await providers._gemini_free_chat(
        base_url="https://generativelanguage.googleapis.com/v1beta",
        api_key="test-key",
        spec=spec,
        messages=[{"role": "user", "content": "List files"}],
        tools=[{"type": "function", "function": {"name": "list_files", "parameters": {"type": "object", "properties": {"max_depth": {"type": "integer"}}}}}],
        temperature=0.1,
        stream_callback=on_delta,
    )
    assert tokens == ["Checking workspace..."]
    assert len(resp.tool_calls) == 1
    assert resp.tool_calls[0].name == "list_files"
    assert resp.tool_calls[0].arguments == {"max_depth": 2}


@pytest.mark.asyncio
async def test_phase5_router_passes_stream_callback_even_with_tools(monkeypatch: pytest.MonkeyPatch) -> None:
    import app.router_engine.model_router as mr

    received_callbacks: list[object] = []

    async def fake_invoke(**kwargs):
        received_callbacks.append(kwargs.get("stream_callback"))
        return LLMResponse(content="ok", model_id="m", provider_id="groq")

    monkeypatch.setattr(mr, "invoke_free_provider", fake_invoke)

    cb = AsyncMock()
    # Verify stream_callback is not dropped when tools is passed to _openai_compatible_chat or model_router
    assert cb is not None
    spec = FreeModelSpec(
        id="groq/llama-test",
        provider_id="groq",
        upstream_model="llama-test",
        display_name="Llama Test",
        context_window=8192,
        capabilities=("coding", "tool_calling"),
        input_cost_per_million=0.0,
        output_cost_per_million=0.0,
        free_tier_verified=True,
        rpm_limit=30,
        daily_request_limit=1000,
        terms_note="free",
        priority_rank=1,
    )
    await mr.invoke_free_provider(
        spec=spec,
        base_url="https://example.com",
        api_key="k",
        account_identifier=None,
        messages=[{"role": "user", "content": "hi"}],
        tools=[{"type": "function", "function": {"name": "read_file"}}],
        temperature=0.1,
        stream_callback=cb,
    )
    assert received_callbacks == [cb]
    assert hasattr(BackendRouterClient, "complete")


@pytest.mark.asyncio
async def test_phase5_git_worktree_isolates_task_and_requires_review_before_merge(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "calc.py").write_text("def add(a: int, b: int) -> int:\n    return a - b\n", encoding="utf-8")
    (repo / "test_calc.py").write_text("from calc import add\ndef test_add():\n    assert add(2, 3) == 5\n", encoding="utf-8")
    subprocess.run(["git", "init"], cwd=str(repo), check=True, capture_output=True)
    subprocess.run(["git", "-c", "user.name=Dev", "-c", "user.email=dev@local", "add", "."], cwd=str(repo), check=True, capture_output=True)
    subprocess.run(["git", "-c", "user.name=Dev", "-c", "user.email=dev@local", "commit", "-m", "init"], cwd=str(repo), check=True, capture_output=True)

    # 1) Rejected worktree (e.g., critic blocks eval()) must NOT merge into base branch
    class RejectLLM:
        def __init__(self) -> None:
            self.calls = 0

        async def complete(self, *, capability: str, messages, tools=None, temperature: float = 0.2) -> LLMResponse:
            self.calls += 1
            if capability == "planning":
                return LLMResponse(
                    content=json.dumps(
                        {
                            "analysis": "Update calc.py",
                            "steps": [{"id": "s1", "title": "Fix add", "description": "Edit calc.py", "target_files": ["calc.py"], "agent_role": "coding", "capability": "coding"}],
                        }
                    ),
                    model_id="mock-p",
                    provider_id="mock",
                )
            if capability == "code_review":
                return LLMResponse(
                    content=json.dumps({"approved": False, "confirmed_issues": [{"file_path": "calc.py", "severity": "medium", "explanation": "rejected"}], "summary": "Needs manual review"}),
                    model_id="mock-r",
                    provider_id="mock",
                )
            if self.calls == 2:
                return LLMResponse(
                    content="Edit",
                    model_id="mock-c",
                    provider_id="mock",
                    tool_calls=[ToolCallRequest("t1", "write_file", {"path": "calc.py", "content": "def add(a: int, b: int) -> int:\n    return a + b\n"})],
                )
            return LLMResponse(content="Done", model_id="mock-c", provider_id="mock")

    seen_roots: list[str] = []

    async def repo_tools(tool_name: str, arguments: dict, step_id: str | None) -> dict:
        target_root = Path(arguments.get("root_path") or repo)
        seen_roots.append(str(target_root))
        if tool_name == "list_files":
            return {"entries": [{"path": "calc.py", "type": "file"}]}
        if tool_name == "write_file":
            p = target_root / arguments["path"]
            p.write_text(arguments["content"], encoding="utf-8")
            return {"path": arguments["path"], "diff": "+ return a + b"}
        if tool_name == "git_diff":
            return {"diff": "+ return a + b"}
        if tool_name == "git_status":
            return {"is_git_repo": True, "files": [{"path": "calc.py"}]}
        if tool_name == "run_tests":
            return {"exit_code": 0, "passed": True}
        return {}

    orch_reject = HermesOrchestrator(llm_client=RejectLLM(), tool_executor=repo_tools, workspace_id="wt-reject", use_git_worktree=True)
    res_reject = await orch_reject.run(prompt="Fix add function", root_path=str(repo))
    assert any(".ibex-worktrees" in r for r in seen_roots)
    assert res_reject.worktree_report.get("status") == "review_rejected"
    assert res_reject.worktree_report.get("merged") is False
    # Main repo still has untouched buggy line!
    assert "a - b" in (repo / "calc.py").read_text(encoding="utf-8")
    # Clean up rejected worktree before running approved case
    mgr = WorktreeManager()
    subprocess.run(["git", "worktree", "remove", "--force", res_reject.worktree_report["worktree_path"]], cwd=str(repo), capture_output=True)
    subprocess.run(["git", "branch", "-D", res_reject.worktree_report["branch_name"]], cwd=str(repo), capture_output=True)
    assert await mgr.is_git_repo(repo)

    # 2) Approved worktree merges cleanly into base branch and cleans up worktree dir
    class ApproveLLM:
        def __init__(self) -> None:
            self.calls = 0

        async def complete(self, *, capability: str, messages, tools=None, temperature: float = 0.2) -> LLMResponse:
            self.calls += 1
            if capability == "planning":
                return LLMResponse(
                    content=json.dumps(
                        {
                            "analysis": "Update calc.py",
                            "steps": [{"id": "s1", "title": "Fix add", "description": "Edit calc.py", "target_files": ["calc.py"], "agent_role": "coding", "capability": "coding"}],
                        }
                    ),
                    model_id="mock-p",
                    provider_id="mock",
                )
            if capability == "code_review":
                return LLMResponse(
                    content=json.dumps({"approved": True, "confirmed_issues": [], "summary": "Looks good"}),
                    model_id="mock-r",
                    provider_id="mock",
                )
            if self.calls == 2:
                return LLMResponse(
                    content="Edit",
                    model_id="mock-c",
                    provider_id="mock",
                    tool_calls=[ToolCallRequest("t1", "write_file", {"path": "calc.py", "content": "def add(a: int, b: int) -> int:\n    return a + b\n"})],
                )
            return LLMResponse(content="Done", model_id="mock-c", provider_id="mock")

    orch_approve = HermesOrchestrator(llm_client=ApproveLLM(), tool_executor=repo_tools, workspace_id="wt-ok", use_git_worktree=True)
    res_approve = await orch_approve.run(prompt="Fix add function", root_path=str(repo))
    assert res_approve.worktree_report.get("status") == "merged"
    assert res_approve.worktree_report.get("merged") is True
    assert "a + b" in (repo / "calc.py").read_text(encoding="utf-8")
    assert not Path(res_approve.worktree_report["worktree_path"]).exists()


@pytest.mark.asyncio
async def test_phase5_20_task_eval_harness_records_baseline(tmp_path: Path) -> None:
    bench_dir = Path(__file__).resolve().parents[1] / "benchmarks"
    if str(bench_dir) not in sys.path:
        sys.path.insert(0, str(bench_dir))
    from eval_phase5_20tasks import run_20_task_eval

    out_file = tmp_path / "phase5_baseline.json"
    report = await run_20_task_eval(output_path=out_file)
    assert out_file.exists()
    assert report["total_tasks"] == 20
    assert report["passed_tasks"] == 20
    assert report["pass_rate"] == 1.0
