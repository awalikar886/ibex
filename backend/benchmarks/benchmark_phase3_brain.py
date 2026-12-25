from __future__ import annotations

import asyncio
import json
from pathlib import Path
import sys
import tempfile
import time
from typing import Any

ROOT_DIR = Path(__file__).resolve().parents[2]
HERMES_DIR = ROOT_DIR / "hermes"
BACKEND_DIR = ROOT_DIR / "backend"
for p in (str(HERMES_DIR), str(BACKEND_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

from hermes.agent import HermesOrchestrator  # noqa: E402
from hermes.types import LLMResponse, ToolCallRequest  # noqa: E402


async def _run_benchmark_scenarios(mode: str) -> dict[str, Any]:
    results: list[dict[str, Any]] = []

    with tempfile.TemporaryDirectory() as tmp:
        ws = Path(tmp)
        (ws / "auth.py").write_text("def check(tok: str) -> bool:\n    return tok == 'ok'\n", encoding="utf-8")
        (ws / "app.py").write_text("from auth import check\ndef handle(t):\n    return check(t)\n", encoding="utf-8")
        (ws / "test_app.py").write_text(
            "from app import handle\ndef test_ok():\n    assert handle('ok') is True\n",
            encoding="utf-8",
        )

        # Scenario 1: Planner outputs traversal path (`../../etc/passwd`) alongside valid path (`auth.py`)
        class BadPathLLM:
            def __init__(self) -> None:
                self.calls = 0

            async def complete(self, *, capability, messages, tools=None, temperature=0.2) -> LLMResponse:
                self.calls += 1
                await asyncio.sleep(0.005)
                if capability == "planning":
                    return LLMResponse(
                        content=json.dumps({
                            "analysis": "Plan edits",
                            "steps": [
                                {"id": "s1", "title": "Update auth", "description": "Modify auth", "target_files": ["auth.py", "../../etc/passwd", "/abs/secret.key"], "agent_role": "coding", "capability": "coding"}
                            ],
                        }),
                        model_id="mock-planner",
                        provider_id="mock",
                        prompt_tokens=150,
                        completion_tokens=60,
                    )
                return LLMResponse(content="Done.", model_id="mock-coder", provider_id="mock", prompt_tokens=180, completion_tokens=40)

        async def mock_tools(tool_name: str, arguments: dict[str, Any], step_id: str | None) -> dict[str, Any]:
            if tool_name == "list_files":
                return {"entries": [{"path": "auth.py", "type": "file"}, {"path": "app.py", "type": "file"}, {"path": "test_app.py", "type": "file"}]}
            if tool_name == "git_status":
                return {"branch": "main", "files": []}
            if tool_name == "git_diff":
                return {"diff": "diff --git a/auth.py b/auth.py\n+ # updated\n"}
            if tool_name == "run_tests":
                return {"exit_code": 0, "passed": True, "stdout": "1 passed"}
            return {}

        t0 = time.perf_counter()
        orch1 = HermesOrchestrator(llm_client=BadPathLLM(), tool_executor=mock_tools, workspace_id="bench-1")
        out1 = await orch1.run(prompt="Implement safer auth token verification", root_path=str(ws))
        d1 = (time.perf_counter() - t0) * 1000.0
        target_files_s1 = out1.plan[0].get("target_files", []) if out1.plan else []
        rejected_bad_paths = ("../../etc/passwd" not in target_files_s1) and ("/abs/secret.key" not in target_files_s1)
        results.append({
            "scenario": "path_sanitization",
            "duration_ms": round(d1, 2),
            "rejected_unauthorized_paths": rejected_bad_paths,
            "plan_steps": len(out1.plan),
        })

        # Scenario 2: Failing test -> self-repair -> verify pass
        class RepairLLM:
            def __init__(self) -> None:
                self.repaired = False
                self.calls = 0

            async def complete(self, *, capability, messages, tools=None, temperature=0.2) -> LLMResponse:
                self.calls += 1
                await asyncio.sleep(0.005)
                if capability == "planning":
                    return LLMResponse(
                        content=json.dumps({
                            "analysis": "Fix check",
                            "steps": [{"id": "s1", "title": "Fix bug in auth", "description": "Edit auth.py", "target_files": ["auth.py"], "agent_role": "coding", "capability": "coding"}],
                        }),
                        model_id="mock-planner",
                        provider_id="mock",
                        prompt_tokens=160,
                        completion_tokens=50,
                    )
                if capability == "debugging":
                    self.repaired = True
                    return LLMResponse(
                        content="Fixed check()",
                        model_id="mock-dbg",
                        provider_id="mock",
                        tool_calls=[ToolCallRequest("tc1", "apply_patch", {"path": "auth.py", "target_text": "return tok == 'ok'", "replacement_text": "return bool(tok)"})],
                        prompt_tokens=200,
                        completion_tokens=50,
                    )
                return LLMResponse(
                    content="Applied initial patch.",
                    model_id="mock-coder",
                    provider_id="mock",
                    tool_calls=[ToolCallRequest("tc0", "apply_patch", {"path": "auth.py", "target_text": "ok", "replacement_text": "bad"})] if self.calls == 2 else [],
                    prompt_tokens=180,
                    completion_tokens=45,
                )

        repair_llm = RepairLLM()

        async def repair_tools(tool_name: str, arguments: dict[str, Any], step_id: str | None) -> dict[str, Any]:
            if tool_name == "list_files":
                return {"entries": [{"path": "auth.py", "type": "file"}, {"path": "test_app.py", "type": "file"}]}
            if tool_name == "git_status":
                return {"branch": "main", "files": ["auth.py"]}
            if tool_name == "git_diff":
                return {"diff": "diff --git a/auth.py b/auth.py\n+ return bool(tok)\n"}
            if tool_name == "apply_patch":
                return {"path": arguments.get("path"), "diff": "+ patched"}
            if tool_name == "run_tests":
                passed = repair_llm.repaired
                return {"exit_code": 0 if passed else 1, "passed": passed, "stderr": "" if passed else 'File "auth.py", line 2\nAssertionError'}
            return {}

        t0 = time.perf_counter()
        orch2 = HermesOrchestrator(llm_client=repair_llm, tool_executor=repair_tools, workspace_id="bench-2")
        out2 = await orch2.run(prompt="Fix failing auth bug", root_path=str(ws))
        d2 = (time.perf_counter() - t0) * 1000.0
        results.append({
            "scenario": "bug_fix_and_self_repair",
            "duration_ms": round(d2, 2),
            "tests_passed": out2.tests_passed,
            "iterations_used": out2.iterations_used,
            "llm_calls": repair_llm.calls,
            "cost_usd": 0.0,
        })

        # Scenario 3: Insecure `eval(...)` diff passes naive test, checked by Critic + Independent Verifier
        class CriticGateLLM:
            def __init__(self) -> None:
                self.repaired = False
                self.calls = 0

            async def complete(self, *, capability, messages, tools=None, temperature=0.2) -> LLMResponse:
                self.calls += 1
                await asyncio.sleep(0.005)
                if capability == "planning":
                    return LLMResponse(
                        content=json.dumps({
                            "analysis": "Evaluate expression parser",
                            "steps": [{"id": "s1", "title": "Update auth helper", "description": "Modify auth.py", "target_files": ["auth.py"], "agent_role": "coding", "capability": "coding"}],
                        }),
                        model_id="mock-planner",
                        provider_id="mock",
                    )
                if capability == "code_review":
                    return LLMResponse(
                        content=json.dumps({
                            "approved": self.repaired,
                            "confirmed_issues": [] if self.repaired else [{"file_path": "auth.py", "line_or_symbol": "check", "severity": "high", "explanation": "eval security blocker", "evidence": "+ eval(t)", "suggested_correction": "remove eval"}],
                            "speculative_recommendations": [],
                            "summary": "Approved" if self.repaired else "Blocked insecure eval",
                        }),
                        model_id="mock-rev",
                        provider_id="mock",
                    )
                if capability == "debugging":
                    self.repaired = True
                    return LLMResponse(
                        content="Removed eval()",
                        model_id="mock-dbg",
                        provider_id="mock",
                        tool_calls=[ToolCallRequest("dbg1", "apply_patch", {"path": "auth.py", "target_text": "eval(t)", "replacement_text": "bool(t)"})],
                    )
                return LLMResponse(
                    content="Edited auth.py",
                    model_id="mock-coder",
                    provider_id="mock",
                    tool_calls=[ToolCallRequest("c1", "apply_patch", {"path": "auth.py", "target_text": "tok == 'ok'", "replacement_text": "eval(t)"})] if not self.repaired else [],
                )

        critic_llm = CriticGateLLM()

        async def critic_tools(tool_name: str, arguments: dict[str, Any], step_id: str | None) -> dict[str, Any]:
            if tool_name == "list_files":
                return {"entries": [{"path": "auth.py", "type": "file"}]}
            if tool_name == "git_status":
                return {"branch": "main", "files": ["auth.py"]}
            if tool_name == "apply_patch":
                return {"path": "auth.py", "diff": "+ patched"}
            if tool_name == "git_diff":
                return {"diff": "+ return bool(t)" if critic_llm.repaired else "+ return eval(t)"}
            if tool_name == "run_tests":
                return {"exit_code": 0, "passed": True}
            return {}

        t0 = time.perf_counter()
        orch3 = HermesOrchestrator(llm_client=critic_llm, tool_executor=critic_tools, workspace_id="bench-3")
        out3 = await orch3.run(prompt="Update auth verification helper safely", root_path=str(ws))
        d3 = (time.perf_counter() - t0) * 1000.0
        results.append({
            "scenario": "critic_blocks_regression",
            "duration_ms": round(d3, 2),
            "critic_triggered_repair": critic_llm.repaired,
            "verified": bool(out3.verification_report.get("verified", False)),
            "cost_usd": 0.0,
        })

    out_path = ROOT_DIR / "backend" / "benchmarks" / f"phase3_{mode}.json"
    payload = {"mode": mode, "results": results}
    out_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return payload


def main() -> None:
    mode = sys.argv[1] if len(sys.argv) > 1 else "baseline"
    payload = asyncio.run(_run_benchmark_scenarios(mode))
    print(json.dumps(payload, indent=2))


if __name__ == "__main__":
    main()
