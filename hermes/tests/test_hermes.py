from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import pytest

HERMES_ROOT = Path(__file__).resolve().parents[1]
if str(HERMES_ROOT) not in sys.path:
    sys.path.insert(0, str(HERMES_ROOT))

from hermes.agent import HermesOrchestrator  # noqa: E402
from hermes.types import LLMResponse, ToolCallRequest  # noqa: E402


class FakeRouterLLM:
    def __init__(self) -> None:
        self.calls: list[str] = []
        self._worker_turn = 0

    async def complete(
        self,
        *,
        capability: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        temperature: float = 0.2,
    ) -> LLMResponse:
        self.calls.append(capability)
        if capability == "planning":
            return LLMResponse(
                content=json.dumps(
                    {
                        "analysis": "Found bug in math module",
                        "steps": [
                            {
                                "id": "step-1",
                                "title": "Fix subtraction bug",
                                "description": "Patch add() in calc.py",
                                "capability": "coding",
                            }
                        ],
                    }
                ),
                model_id="gemini:gemini-2.5-flash",
                provider_id="gemini",
            )
        if capability == "coding":
            self._worker_turn += 1
            if self._worker_turn == 1:
                return LLMResponse(
                    content="",
                    model_id="nvidia_nim:qwen/qwen2.5-coder-32b-instruct",
                    provider_id="nvidia_nim",
                    tool_calls=[
                        ToolCallRequest(
                            id="tc-1",
                            name="apply_patch",
                            arguments={
                                "path": "calc.py",
                                "target_text": "a - b",
                                "replacement_text": "a + b",
                            },
                        )
                    ],
                )
            return LLMResponse(
                content="Patched calc.py so add returns a + b.",
                model_id="nvidia_nim:qwen/qwen2.5-coder-32b-instruct",
                provider_id="nvidia_nim",
            )
        if capability == "debugging":
            return LLMResponse(
                content="Verified fix on retry.",
                model_id="groq:llama-3.3-70b-versatile",
                provider_id="groq",
            )
        return LLMResponse(
            content="Diff looks clean and passes tests.",
            model_id="gemini:gemini-2.5-pro",
            provider_id="gemini",
        )


@pytest.mark.asyncio
async def test_hermes_full_autonomous_loop():
    llm = FakeRouterLLM()
    executed_tools: list[str] = []
    plans_seen: list[list[dict[str, Any]]] = []
    test_runs = 0

    async def tool_exec(name: str, args: dict[str, Any], step_id: str | None) -> dict[str, Any]:
        nonlocal test_runs
        executed_tools.append(name)
        if name == "list_files":
            return {"entries": [{"type": "file", "path": "calc.py"}]}
        if name == "git_status":
            return {"is_git_repo": True, "clean": True, "files": []}
        if name == "apply_patch":
            return {"applied_edits": 1, "diff": "+a + b"}
        if name == "run_tests":
            test_runs += 1
            return {"passed": test_runs >= 2, "stdout": "FAIL" if test_runs == 1 else "OK"}
        if name == "git_diff":
            return {"diff": "+return a + b"}
        return {}

    async def on_plan(plan: list[dict[str, Any]]) -> None:
        plans_seen.append(plan)

    orch = HermesOrchestrator(
        llm_client=llm,
        tool_executor=tool_exec,
        on_plan=on_plan,
        max_fix_iterations=2,
    )
    outcome = await orch.run(prompt="Fix bugs and test everything", root_path="E:\\Demo")

    assert outcome.tests_passed is True
    assert outcome.iterations_used == 1
    assert outcome.changed_files == ["calc.py"]
    assert "planning" in llm.calls
    assert "coding" in llm.calls
    assert "debugging" in llm.calls
    assert "code_review" in llm.calls
    assert plans_seen[-1][0]["status"] == "done"
    assert "apply_patch" in executed_tools
