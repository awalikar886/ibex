from __future__ import annotations

from collections.abc import Awaitable, Callable
import json
from pathlib import Path
from typing import Any

from hermes.agents.specialized import ArchitectureAgent, SecurityAgent, SharedExecutionContext
from hermes.brain.algorithms import (
    LoopDetector,
    analyze_change_impact,
    assess_operation_risk,
    evaluate_completion,
)
from hermes.brain.dag_scheduler import DAGExecutor, DAGNode, detect_dag_cycle
from hermes.brain.intent import classify_intent
from hermes.debugging import parse_stack_trace
from hermes.intelligence.indexer import CodebaseIndex
from hermes.intelligence.onboarding import onboard_project
from hermes.intelligence.retrieval import HybridRetriever
from hermes.memory import ProjectMemoryManager
from hermes.prompts import (
    PLANNER_SYSTEM_PROMPT,
    REVIEWER_SYSTEM_PROMPT,
    TOOL_SCHEMAS,
    WORKER_SYSTEM_PROMPT,
)
from hermes.testing_engine import prioritize_tests
from hermes.types import (
    Capability,
    HermesOutcome,
    LLMClientProtocol,
    LLMResponse,
    ToolExecutor,
)

VALID_CAPABILITIES: set[str] = {
    "reasoning",
    "planning",
    "coding",
    "debugging",
    "code_review",
    "documentation",
    "vision",
    "tool_calling",
}


def _extract_json(text: str) -> dict[str, Any] | None:
    stripped = text.strip()
    if stripped.startswith("```"):
        lines = stripped.splitlines()
        if len(lines) >= 2:
            stripped = "\n".join(lines[1:-1] if lines[-1].strip() == "```" else lines[1:]).strip()
    start = stripped.find("{")
    end = stripped.rfind("}")
    if start == -1 or end == -1 or end <= start:
        return None
    try:
        parsed = json.loads(stripped[start : end + 1])
        return parsed if isinstance(parsed, dict) else None
    except json.JSONDecodeError:
        return None


def _normalize_capability(raw: str | None) -> Capability:
    if raw and raw in VALID_CAPABILITIES:
        return raw  # type: ignore[return-value]
    return "coding"


def _break_cycles_safely(nodes: list[DAGNode]) -> list[DAGNode]:
    id_order = {n.id: idx for idx, n in enumerate(nodes)}
    for n in nodes:
        n.depends_on = [d for d in n.depends_on if d in id_order and id_order[d] < id_order[n.id]]
    if detect_dag_cycle(nodes):
        for idx, n in enumerate(nodes):
            n.depends_on = [nodes[idx - 1].id] if idx > 0 else []
    return nodes


class HermesOrchestrator:
    """Autonomous multi-agent Hermes AI Brain with codebase intelligence, DAG execution, self-repair, and memory."""

    def __init__(
        self,
        *,
        llm_client: LLMClientProtocol,
        tool_executor: ToolExecutor,
        on_plan: Callable[[list[dict[str, Any]]], Awaitable[None]] | None = None,
        on_message: Callable[[str, str | None, str | None], Awaitable[None]] | None = None,
        check_control: Callable[[], Awaitable[None]] | None = None,
        on_state_change: Callable[[str, str | None, dict[str, Any] | None], Awaitable[None]] | None = None,
        on_checkpoint: Callable[[dict[str, Any]], Awaitable[None]] | None = None,
        consume_followups: Callable[[], Awaitable[list[str]]] | None = None,
        memory_manager: ProjectMemoryManager | None = None,
        workspace_id: str | None = None,
        max_fix_iterations: int = 3,
        max_turns_per_step: int = 12,
        max_parallel_subtasks: int = 3,
    ) -> None:
        self.llm = llm_client
        self.tools = tool_executor
        self.on_plan = on_plan
        self.on_message = on_message
        self.check_control = check_control
        self.on_state_change = on_state_change
        self.on_checkpoint = on_checkpoint
        self.consume_followups = consume_followups
        self.memory = memory_manager or ProjectMemoryManager()
        self.workspace_id = workspace_id
        self.max_fix_iterations = max_fix_iterations
        self.max_turns_per_step = max_turns_per_step
        self.max_parallel_subtasks = max_parallel_subtasks

    async def _say(self, content: str, model_id: str | None = None, provider_id: str | None = None) -> None:
        if self.on_message:
            await self.on_message(content, model_id, provider_id)

    async def _transition(
        self,
        state: str,
        phase: str | None = None,
        extra: dict[str, Any] | None = None,
    ) -> None:
        if self.on_state_change:
            await self.on_state_change(state, phase, extra)

    async def _save_checkpoint(
        self,
        *,
        state: str,
        plan_version: int,
        current_agent: str | None,
        nodes: list[DAGNode],
        extra_state: dict[str, Any] | None = None,
    ) -> None:
        if self.on_checkpoint:
            await self.on_checkpoint(
                {
                    "state_machine_state": state,
                    "plan_version": plan_version,
                    "current_agent": current_agent,
                    "subtask_states": [n.to_dict() for n in nodes],
                    "execution_state": extra_state or {},
                }
            )

    async def _inspect_workspace(self, root_path: str) -> tuple[dict[str, Any], CodebaseIndex, str]:
        local_root = Path(root_path)
        onboarding: dict[str, Any] = {}
        index = CodebaseIndex(local_root if local_root.exists() else ".")
        if local_root.exists() and local_root.is_dir():
            onboarding = onboard_project(local_root)
            index.update_incremental()

        # Always invoke remote list_files / git_status RPCs so Windows Local Agent stays in sync
        tree = await self.tools("list_files", {"max_depth": 3}, None)
        entries = tree.get("entries", [])
        file_paths = [e["path"] for e in entries if e.get("type") == "file"][:150]
        git_st = await self.tools("git_status", {}, None)

        snippets: list[str] = []
        for meta_file in ("package.json", "pyproject.toml", "README.md", "DEVELOPMENT.md"):
            if meta_file in file_paths:
                res = await self.tools("read_file", {"path": meta_file, "start_line": 1, "end_line": 80}, None)
                if res.get("content"):
                    snippets.append(f"### {meta_file}\n{res['content'][:1600]}")

        context_str = json.dumps(
            {
                "root_path": root_path,
                "frameworks": onboarding.get("frameworks", []),
                "languages": onboarding.get("languages", {}),
                "api_endpoints_count": len(onboarding.get("api_endpoints", [])),
                "database_models": [m.get("name") for m in onboarding.get("database_schemas", [])],
                "test_frameworks": onboarding.get("test_frameworks", []),
                "circular_dependencies": index.circular_dependencies[:5],
                "git": git_st,
                "files": file_paths[:100],
            }
        )
        if snippets:
            context_str += "\n\nKey manifests:\n" + "\n\n".join(snippets)
        return onboarding, index, context_str

    async def _run_tool_guarded(
        self,
        *,
        tool_name: str,
        arguments: dict[str, Any],
        step_id: str | None,
        ctx: SharedExecutionContext,
        loop_detector: LoopDetector,
    ) -> dict[str, Any]:
        target_files = [str(arguments["path"])] if "path" in arguments else []
        impact = analyze_change_impact(ctx.index, target_files) if target_files else None
        risk = assess_operation_risk(tool_name, arguments, impact.risk_score if impact else 0.0)
        if risk.blocked:
            return {"error": risk.block_reason or "Blocked by Fox security policy", "blocked": True}

        result = await self.tools(tool_name, arguments, step_id)
        loop = loop_detector.record_tool_call(tool_name, arguments, result)
        if loop.loop_detected:
            result = dict(result)
            result["loop_warning"] = loop.reason

        if tool_name in ("write_file", "apply_patch") and "error" not in result:
            path = result.get("path") or arguments.get("path")
            if path and path not in ctx.changed_files:
                ctx.changed_files.append(path)
            if result.get("diff") and path:
                ctx.diffs_by_file[path] = result["diff"]
        return result

    async def _execute_node(
        self,
        *,
        node: DAGNode,
        prompt: str,
        workspace_context: str,
        ctx: SharedExecutionContext,
        loop_detector: LoopDetector,
    ) -> dict[str, Any]:
        if self.check_control:
            await self.check_control()

        retrieved = ctx.retriever.search(
            f"{prompt} {node.title} {node.description}",
            focus_files=node.target_files,
            token_budget=3500,
            top_k=8,
        )
        mem_items = ctx.memory.retrieve(
            f"{node.title} {node.description}",
            workspace_id=ctx.workspace_id,
            top_k=4,
            index=ctx.index,
        )

        # Inject any follow-up user guidance dynamically
        followups: list[str] = []
        if self.consume_followups:
            followups = await self.consume_followups()

        messages: list[dict[str, Any]] = [
            {"role": "system", "content": WORKER_SYSTEM_PROMPT},
            {
                "role": "user",
                "content": (
                    f"User Goal: {prompt}\n"
                    f"Specialized Role: {node.agent_role}\n"
                    f"Current Subtask ({node.id}): {node.title}\n"
                    f"Details: {node.description}\n"
                    f"Acceptance Criteria: {ctx.understanding.acceptance_criteria}\n"
                    f"Workspace Context:\n{workspace_context[:4000]}\n"
                    f"Retrieved Code Context:\n{json.dumps(retrieved['hits'])[:6000]}\n"
                    f"Relevant Project Memory:\n{json.dumps([{'title': m['title'], 'content': m['content']} for m in mem_items])[:2000]}"
                    + (f"\nFollow-up user guidance: {followups}" if followups else "")
                ),
            },
        ]

        last_response: LLMResponse | None = None
        for _turn in range(self.max_turns_per_step):
            if self.check_control:
                await self.check_control()
            response = await self.llm.complete(
                capability=node.capability,
                messages=messages,
                tools=TOOL_SCHEMAS,
                temperature=0.15,
            )
            last_response = response
            if not response.tool_calls:
                break

            messages.append(
                {
                    "role": "assistant",
                    "content": response.content or "",
                    "tool_calls": [
                        {
                            "id": tc.id,
                            "type": "function",
                            "function": {"name": tc.name, "arguments": json.dumps(tc.arguments)},
                        }
                        for tc in response.tool_calls
                    ],
                }
            )
            loop_triggered = False
            for tc in response.tool_calls:
                tool_res = await self._run_tool_guarded(
                    tool_name=tc.name,
                    arguments=tc.arguments,
                    step_id=node.id,
                    ctx=ctx,
                    loop_detector=loop_detector,
                )
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": tc.id,
                        "name": tc.name,
                        "content": json.dumps(tool_res)[:8000],
                    }
                )
                if tool_res.get("loop_warning"):
                    loop_triggered = True
                    messages.append(
                        {
                            "role": "system",
                            "content": f"LOOP DETECTOR ALERT: {tool_res['loop_warning']}. Try a different file/approach or summarize blockers.",
                        }
                    )
            if loop_triggered:
                break

        if last_response and last_response.content.strip():
            await self._say(
                f"**{node.title}** ({node.agent_role})\n\n{last_response.content.strip()}",
                last_response.model_id,
                last_response.provider_id,
            )
        return {"summary": last_response.content if last_response else ""}

    async def run(
        self,
        *,
        prompt: str,
        root_path: str,
        resume_nodes: list[dict[str, Any]] | None = None,
    ) -> HermesOutcome:
        if self.check_control:
            await self.check_control()

        await self._transition("ANALYSING", "inspecting_workspace", None)
        onboarding, index, workspace_context = await self._inspect_workspace(root_path)
        understanding = classify_intent(prompt, onboarding)
        retriever = HybridRetriever(index)

        ctx = SharedExecutionContext(
            run_id="active",
            prompt=prompt,
            root_path=root_path,
            understanding=understanding,
            onboarding=onboarding,
            index=index,
            retriever=retriever,
            memory=self.memory,
            workspace_id=self.workspace_id,
        )
        loop_detector = LoopDetector()

        await self._transition(
            "PLANNING",
            "creating_dag_plan",
            {"intent": understanding.to_dict()},
        )

        nodes: list[DAGNode] = []
        plan_version = 1
        if resume_nodes:
            for item in resume_nodes:
                nodes.append(
                    DAGNode(
                        id=str(item.get("id") or f"step-{len(nodes) + 1}"),
                        title=str(item.get("title") or "Resume task"),
                        description=str(item.get("description") or ""),
                        agent_role=item.get("agent_role") or "coding",
                        capability=_normalize_capability(item.get("capability")),
                        depends_on=[str(d) for d in (item.get("depends_on") or [])],
                        target_files=[str(f) for f in (item.get("target_files") or [])],
                        status=item.get("status") if item.get("status") != "in_progress" else "pending",
                    )
                )
        else:
            plan_resp = await self.llm.complete(
                capability="planning",
                messages=[
                    {"role": "system", "content": PLANNER_SYSTEM_PROMPT},
                    {
                        "role": "user",
                        "content": (
                            f"User Request:\n{prompt}\n\n"
                            f"Task Analysis:\n{json.dumps(understanding.to_dict())}\n\n"
                            f"Workspace Context:\n{workspace_context[:7000]}"
                        ),
                    },
                ],
                temperature=0.1,
            )
            parsed_plan = _extract_json(plan_resp.content) or {}
            raw_steps = parsed_plan.get("steps") or parsed_plan.get("nodes") or []
            for idx, item in enumerate(raw_steps, start=1):
                if not isinstance(item, dict):
                    continue
                nodes.append(
                    DAGNode(
                        id=str(item.get("id") or f"step-{idx}"),
                        title=str(item.get("title") or f"Step {idx}"),
                        description=str(item.get("description") or item.get("title") or prompt),
                        agent_role=item.get("agent_role") or "coding",
                        capability=_normalize_capability(item.get("capability")),
                        depends_on=[str(d) for d in (item.get("depends_on") or [])],
                        target_files=[str(f) for f in (item.get("target_files") or [])],
                    )
                )
            if not nodes:
                nodes = [
                    DAGNode(
                        id="step-1",
                        title="Execute engineering task",
                        description=prompt,
                        agent_role="coding",
                        capability="coding",
                    )
                ]
            nodes = _break_cycles_safely(nodes)
            if parsed_plan.get("analysis"):
                await self._say(
                    f"**Analysis & Execution Plan** ({understanding.complexity.level} complexity)\n\n{parsed_plan['analysis']}",
                    plan_resp.model_id,
                    plan_resp.provider_id,
                )

        ctx.dag_nodes = nodes
        if self.on_plan:
            await self.on_plan([n.to_dict() for n in nodes])
        await self._transition("READY", "plan_ready", None)
        await self._save_checkpoint(
            state="READY",
            plan_version=plan_version,
            current_agent="planner",
            nodes=nodes,
        )

        # Execute DAG batches concurrently when independent & file-disjoint
        await self._transition("RUNNING", "executing_dag", None)

        async def _emit_dag(cur_nodes: list[DAGNode]) -> None:
            if self.on_plan:
                await self.on_plan([n.to_dict() for n in cur_nodes])

        async def _run_dag_node(node: DAGNode) -> dict[str, Any]:
            res = await self._execute_node(
                node=node,
                prompt=prompt,
                workspace_context=workspace_context,
                ctx=ctx,
                loop_detector=loop_detector,
            )
            await self._save_checkpoint(
                state="RUNNING",
                plan_version=plan_version,
                current_agent=node.agent_role,
                nodes=nodes,
                extra_state={"changed_files": list(ctx.changed_files)},
            )
            return res

        await DAGExecutor(max_concurrency=self.max_parallel_subtasks).execute(
            nodes,
            _run_dag_node,
            on_update=_emit_dag,
            check_control=self.check_control,
        )

        # Architecture & Security checks on local codebase if files were scanned
        if index.file_hashes:
            ArchitectureAgent(self.llm, self.tools).evaluate(ctx)
            if ctx.changed_files:
                index.update_incremental()
                SecurityAgent(self.llm, self.tools).audit_files(ctx, ctx.changed_files)

        # Validation + Autonomous Self-Repair Debugging Loop
        await self._transition("VALIDATING", "verifying_tests", None)
        tests_passed: bool | None = None
        iterations_used = 0

        if ctx.changed_files or "test" in prompt.lower() or "fix" in prompt.lower():
            prioritized = prioritize_tests(index, ctx.changed_files) if index.file_hashes else []
            test_args: dict[str, Any] = {}
            if prioritized and len(prioritized) == 1 and prioritized[0].endswith(".py"):
                test_args["command"] = f"pytest -q {prioritized[0]}"

            test_res = await self.tools("run_tests", test_args, None)
            ctx.test_results.append(test_res)
            tests_passed = test_res.get("exit_code") == 0 or test_res.get("passed") is True

            while not tests_passed and iterations_used < self.max_fix_iterations:
                if self.check_control:
                    await self.check_control()
                await self._transition("RETRYING", f"self_repair_{iterations_used + 1}", None)
                iterations_used += 1
                failure_out = (
                    f"{test_res.get('stderr', '')}\n{test_res.get('stdout', '')}".strip()
                    or "Test suite reported failures."
                )
                loop_err = loop_detector.record_error_signature(failure_out)
                if loop_err.loop_detected:
                    await self._say(f"**Self-Repair Halted**: {loop_err.reason}")
                    break

                rca = parse_stack_trace(
                    failure_out,
                    index=index if index.file_hashes else None,
                    recent_changed_files=ctx.changed_files,
                )
                debug_resp = await self.llm.complete(
                    capability="debugging",
                    messages=[
                        {"role": "system", "content": WORKER_SYSTEM_PROMPT},
                        {
                            "role": "user",
                            "content": (
                                f"Tests failed after edits to {sorted(ctx.changed_files)}.\n"
                                f"Root Cause Analysis: {json.dumps(rca.to_dict())}\n"
                                f"Failure output:\n{failure_out[:6000]}\n"
                                "Diagnose and apply a minimal targeted fix."
                            ),
                        },
                    ],
                    tools=TOOL_SCHEMAS,
                    temperature=0.1,
                )
                for tc in debug_resp.tool_calls:
                    await self._run_tool_guarded(
                        tool_name=tc.name,
                        arguments=tc.arguments,
                        step_id=f"fix-{iterations_used}",
                        ctx=ctx,
                        loop_detector=loop_detector,
                    )
                if debug_resp.content.strip():
                    await self._say(
                        f"**Debug Iteration {iterations_used}**\n\n{debug_resp.content.strip()}",
                        debug_resp.model_id,
                        debug_resp.provider_id,
                    )
                test_res = await self.tools("run_tests", test_args, None)
                ctx.test_results.append(test_res)
                tests_passed = test_res.get("exit_code") == 0 or test_res.get("passed") is True

        review_notes = ""
        if ctx.changed_files:
            diff_res = await self.tools("git_diff", {}, None)
            diff_text = str(diff_res.get("diff") or "")
            if diff_text.strip():
                review_resp = await self.llm.complete(
                    capability="code_review",
                    messages=[
                        {"role": "system", "content": REVIEWER_SYSTEM_PROMPT},
                        {
                            "role": "user",
                            "content": (
                                f"Goal: {prompt}\n"
                                f"Changed files: {sorted(ctx.changed_files)}\n"
                                f"Tests passed: {tests_passed}\n"
                                f"Security findings: {ctx.security_findings}\n"
                                f"Diff:\n{diff_text[:16_000]}"
                            ),
                        },
                    ],
                    temperature=0.1,
                )
                review_notes = review_resp.content.strip()
                await self._say(
                    f"**Code Review**\n\n{review_notes}",
                    review_resp.model_id,
                    review_resp.provider_id,
                )

        done_count = sum(1 for n in nodes if n.status == "done")
        completion = evaluate_completion(
            understanding.acceptance_criteria,
            {
                "subtasks_done": done_count,
                "subtasks_total": len(nodes),
                "changed_files": ctx.changed_files,
                "tests_ran": bool(ctx.test_results),
                "tests_passed": tests_passed,
                "security_findings": ctx.security_findings,
            },
        )
        await self._transition("COMPLETED", "verified", {"completion": completion.to_dict()})
        await self._save_checkpoint(
            state="COMPLETED",
            plan_version=plan_version,
            current_agent="manager",
            nodes=nodes,
            extra_state={"completion": completion.to_dict(), "changed_files": sorted(ctx.changed_files)},
        )

        if self.workspace_id:
            self.memory.add_memory(
                record_id=f"outcome-{hash(prompt) & 0xFFFFFFFF}",
                tier="long_term",
                category="task_outcome",
                title=understanding.primary_objective[:120],
                content=(
                    f"Modified {len(ctx.changed_files)} file(s): {', '.join(sorted(ctx.changed_files)) or 'none'}. "
                    f"Tests passed: {tests_passed}. Completion score: {completion.score:.2f}."
                ),
                workspace_id=self.workspace_id,
                source_files=ctx.changed_files,
                index=index if index.file_hashes else None,
            )

        summary = (
            f"Completed {len(nodes)} planned step(s) ({done_count} succeeded). "
            f"Modified {len(ctx.changed_files)} file(s): {', '.join(sorted(ctx.changed_files)) or 'none'}. "
            f"Tests passed: {tests_passed}. Fix iterations: {iterations_used}. "
            f"Completion score: {int(completion.score * 100)}%."
        )
        return HermesOutcome(
            summary=summary,
            plan=[n.to_dict() for n in nodes],
            changed_files=sorted(ctx.changed_files),
            tests_passed=tests_passed,
            review_notes=review_notes,
            iterations_used=iterations_used,
        )
