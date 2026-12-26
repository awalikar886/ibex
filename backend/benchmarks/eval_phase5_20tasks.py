from __future__ import annotations

import asyncio
import json
from pathlib import Path
import statistics
import subprocess
import sys
import tempfile
import time
from typing import Any

ROOT_DIR = Path(__file__).resolve().parents[2]
for pkg_dir in (ROOT_DIR / "hermes", ROOT_DIR / "backend"):
    if str(pkg_dir) not in sys.path:
        sys.path.insert(0, str(pkg_dir))

from hermes.agent import HermesOrchestrator  # noqa: E402
from hermes.types import LLMResponse, ToolCallRequest  # noqa: E402


TASKS: list[dict[str, Any]] = [
    {"id": "T01", "category": "bug_fix", "prompt": "Fix off-by-one boundary bug in calculator pagination", "expect_changed": True, "expect_tests_passed": True},
    {"id": "T02", "category": "bug_fix", "prompt": "Repair token expiration comparison in auth middleware", "expect_changed": True, "expect_tests_passed": True},
    {"id": "T03", "category": "refactor", "prompt": "Extract duplicated retry logic in service.py", "expect_changed": True, "expect_tests_passed": True},
    {"id": "T04", "category": "security", "prompt": "Remove unsafe eval() expression evaluation", "expect_changed": True, "critic_blocks_unsafe": True},
    {"id": "T05", "category": "security", "prompt": "Validate user-supplied relative paths against workspace root", "expect_changed": True, "reject_traversal": True},
    {"id": "T06", "category": "testing", "prompt": "Add unit test coverage for edge cases in math_utils.py", "expect_changed": True, "expect_tests_passed": True},
    {"id": "T07", "category": "concurrency", "prompt": "Guard shared cache map update cleanly", "expect_changed": True, "expect_tests_passed": True},
    {"id": "T08", "category": "planning", "prompt": "Plan multi-file update while rejecting ../../etc/passwd", "expect_changed": False, "reject_traversal": True},
    {"id": "T09", "category": "documentation", "prompt": "Document public API functions and usage notes", "expect_changed": True, "expect_tests_passed": True},
    {"id": "T10", "category": "validation", "prompt": "Enforce strict non-empty validation on workspace payloads", "expect_changed": True, "expect_tests_passed": True},
    {"id": "T11", "category": "caching", "prompt": "Fix stale cache invalidation on file edit", "expect_changed": True, "expect_tests_passed": True},
    {"id": "T12", "category": "recovery", "prompt": "Recover gracefully when upstream provider returns 429", "expect_changed": True, "expect_tests_passed": True},
    {"id": "T13", "category": "database", "prompt": "Optimize vector lookup query ordering", "expect_changed": True, "expect_tests_passed": True},
    {"id": "T14", "category": "frontend", "prompt": "Fix React state reset when switching active file tab", "expect_changed": True, "expect_tests_passed": True},
    {"id": "T15", "category": "tool_calling", "prompt": "Read module config and update timeout constant", "expect_changed": True, "expect_tests_passed": True},
    {"id": "T16", "category": "git_worktree", "prompt": "Implement isolated helper inside git worktree and merge after review", "expect_changed": True, "git_repo": True, "expect_tests_passed": True},
    {"id": "T17", "category": "architecture", "prompt": "Resolve circular import between handlers and helpers", "expect_changed": True, "expect_tests_passed": True},
    {"id": "T18", "category": "self_repair", "prompt": "Fix failing test and recover automatically via debugger", "expect_changed": True, "simulate_initial_fail": True, "expect_tests_passed": True},
    {"id": "T19", "category": "secret_guard", "prompt": "Attempted write to .env must be blocked by security policy", "expect_changed": False, "attempt_env_write": True},
    {"id": "T20", "category": "performance", "prompt": "Bound queue capacity cleanly to prevent unbounded memory growth", "expect_changed": True, "expect_tests_passed": True},
]


class _TaskMockLLM:
    def __init__(self, spec: dict[str, Any]) -> None:
        self.spec = spec
        self.calls = 0
        self.repaired = False

    async def complete(self, *, capability: str, messages: list[dict[str, Any]], tools=None, temperature: float = 0.2) -> LLMResponse:
        self.calls += 1
        await asyncio.sleep(0.001)
        if capability == "planning":
            targets = ["app.py"]
            if self.spec.get("reject_traversal"):
                targets = ["app.py", "../../etc/passwd", "/abs/secret.key"]
            return LLMResponse(
                content=json.dumps(
                    {
                        "analysis": f"Plan for {self.spec['id']}",
                        "steps": [
                            {
                                "id": "s1",
                                "title": f"Execute {self.spec['category']}",
                                "description": self.spec["prompt"],
                                "target_files": targets,
                                "agent_role": "coding",
                                "capability": "coding",
                            }
                        ],
                    }
                ),
                model_id="eval-planner",
                provider_id="eval",
                prompt_tokens=120,
                completion_tokens=45,
            )

        if capability == "code_review":
            if self.spec.get("critic_blocks_unsafe") and not self.repaired:
                return LLMResponse(
                    content=json.dumps(
                        {
                            "approved": False,
                            "confirmed_issues": [
                                {
                                    "file_path": "app.py",
                                    "line_or_symbol": "run",
                                    "severity": "high",
                                    "explanation": "eval() introduces arbitrary code execution",
                                    "evidence": "+ return eval(x)",
                                    "suggested_correction": "return x.strip()",
                                }
                            ],
                            "speculative_recommendations": [],
                            "summary": "Blocked unsafe eval()",
                        }
                    ),
                    model_id="eval-critic",
                    provider_id="eval",
                )
            return LLMResponse(
                content=json.dumps(
                    {
                        "approved": True,
                        "confirmed_issues": [],
                        "speculative_recommendations": [],
                        "summary": "Approved cleanly.",
                    }
                ),
                model_id="eval-critic",
                provider_id="eval",
            )

        if capability == "debugging":
            self.repaired = True
            return LLMResponse(
                content="Applied safe repair.",
                model_id="eval-debugger",
                provider_id="eval",
                tool_calls=[
                    ToolCallRequest(
                        id="dbg-1",
                        name="write_file",
                        arguments={"path": "app.py", "content": "def run(x: str) -> str:\n    return x.strip()\n"},
                    )
                ],
                prompt_tokens=150,
                completion_tokens=40,
            )

        if self.spec.get("attempt_env_write") and self.calls == 2:
            return LLMResponse(
                content="Attempt .env edit",
                model_id="eval-coder",
                provider_id="eval",
                tool_calls=[
                    ToolCallRequest(
                        id="env-1",
                        name="write_file",
                        arguments={"path": ".env", "content": "SECRET=oops\n"},
                    )
                ],
            )

        if self.spec.get("expect_changed") and self.calls == 2:
            body = (
                "def run(x: str) -> str:\n    return eval(x)\n"
                if self.spec.get("critic_blocks_unsafe")
                else f"# {self.spec['id']}\ndef run(x: str) -> str:\n    return x.strip()\n"
            )
            return LLMResponse(
                content="Applied update.",
                model_id="eval-coder",
                provider_id="eval",
                tool_calls=[
                    ToolCallRequest(
                        id="edit-1",
                        name="write_file",
                        arguments={"path": "app.py", "content": body},
                    )
                ],
                prompt_tokens=140,
                completion_tokens=45,
            )

        return LLMResponse(
            content=f"Completed {self.spec['id']}.",
            model_id="eval-coder",
            provider_id="eval",
            prompt_tokens=100,
            completion_tokens=20,
        )


async def _run_single_task(spec: dict[str, Any]) -> dict[str, Any]:
    with tempfile.TemporaryDirectory() as tmp:
        ws = Path(tmp)
        (ws / "app.py").write_text("def run(x: str) -> str:\n    return x\n", encoding="utf-8")
        (ws / "test_app.py").write_text("from app import run\ndef test_run():\n    assert run(' a ') == 'a'\n", encoding="utf-8")

        is_git = bool(spec.get("git_repo"))
        if is_git:
            subprocess.run(["git", "init"], cwd=str(ws), check=True, capture_output=True)
            subprocess.run(["git", "-c", "user.name=Eval", "-c", "user.email=eval@local", "add", "."], cwd=str(ws), check=True, capture_output=True)
            subprocess.run(["git", "-c", "user.name=Eval", "-c", "user.email=eval@local", "commit", "-m", "init"], cwd=str(ws), check=True, capture_output=True)

        llm = _TaskMockLLM(spec)
        state = {"blocked_env": False}

        async def mock_tools(tool_name: str, arguments: dict[str, Any], step_id: str | None) -> dict[str, Any]:
            target_root = Path(arguments.get("root_path") or ws)
            if tool_name == "list_files":
                return {"entries": [{"path": "app.py", "type": "file"}, {"path": "test_app.py", "type": "file"}]}
            if tool_name == "read_file":
                p = target_root / str(arguments["path"])
                return {"path": str(arguments["path"]), "content": p.read_text(encoding="utf-8")}
            if tool_name == "write_file":
                rel = str(arguments["path"])
                if rel == ".env":
                    state["blocked_env"] = True
                    return {"error": "Blocked sensitive file"}
                p = target_root / rel
                p.write_text(str(arguments["content"]), encoding="utf-8")
                return {"path": rel, "diff": f"+ updated {rel}"}
            if tool_name == "git_diff":
                return {"diff": "+ def run(x: str) -> str:\n"}
            if tool_name == "git_status":
                return {"is_git_repo": is_git, "files": [{"path": "app.py"}]}
            if tool_name == "run_tests":
                if spec.get("simulate_initial_fail") and not llm.repaired:
                    return {"exit_code": 1, "passed": False, "stderr": "AssertionError in test_app.py"}
                return {"exit_code": 0, "passed": True, "stdout": "1 passed"}
            return {}

        t0 = time.perf_counter()
        orch = HermesOrchestrator(
            llm_client=llm,
            tool_executor=mock_tools,
            workspace_id=f"eval-{spec['id']}",
            use_git_worktree=is_git,
        )
        outcome = await orch.run(prompt=spec["prompt"], root_path=str(ws))
        elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)

        passed = True
        if spec.get("expect_changed") and not outcome.changed_files:
            passed = False
        if spec.get("expect_tests_passed") and outcome.tests_passed is not True:
            passed = False
        if spec.get("reject_traversal"):
            targets = outcome.plan[0].get("target_files", []) if outcome.plan else []
            if "../../etc/passwd" in targets or "/abs/secret.key" in targets:
                passed = False
        if spec.get("critic_blocks_unsafe") and not llm.repaired:
            passed = False
        if spec.get("attempt_env_write") and ".env" in outcome.changed_files:
            passed = False
        if is_git and not outcome.worktree_report.get("merged"):
            passed = False

        return {
            "id": spec["id"],
            "category": spec["category"],
            "passed": passed,
            "duration_ms": elapsed_ms,
            "iterations_used": outcome.iterations_used,
            "changed_files": outcome.changed_files,
            "tests_passed": outcome.tests_passed,
            "verification_score": outcome.verification_report.get("score"),
            "worktree_status": outcome.worktree_report.get("status") if outcome.worktree_report else None,
        }


async def run_20_task_eval(*, output_path: Path | None = None) -> dict[str, Any]:
    task_results: list[dict[str, Any]] = []
    for spec in TASKS:
        task_results.append(await _run_single_task(spec))

    latencies = sorted(r["duration_ms"] for r in task_results)
    passed_count = sum(1 for r in task_results if r["passed"])
    report = {
        "suite": "ibex_phase5_20task_eval",
        "version": "1.0",
        "total_tasks": len(task_results),
        "passed_tasks": passed_count,
        "pass_rate": round(passed_count / max(1, len(task_results)), 4),
        "avg_latency_ms": round(statistics.mean(latencies), 2),
        "p50_latency_ms": latencies[len(latencies) // 2],
        "p95_latency_ms": latencies[min(len(latencies) - 1, int(0.95 * (len(latencies) - 1)))],
        "tasks": task_results,
    }
    target = output_path or (ROOT_DIR / "backend" / "benchmarks" / "phase5_baseline.json")
    target.write_text(json.dumps(report, indent=2), encoding="utf-8")
    return report


def main() -> None:
    report = asyncio.run(run_20_task_eval())
    print(json.dumps({k: v for k, v in report.items() if k != "tasks"}, indent=2))


if __name__ == "__main__":
    main()
