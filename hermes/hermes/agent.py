from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
import json
from pathlib import Path
import time
from typing import Any

from hermes.agents.contracts import (
    filter_tool_schemas_for_role,
    get_agent_profile,
    is_tool_authorized_for_role,
)
from hermes.agents.specialized import (
    ArchitectureAgent,
    DebuggerAgent,
    DocumentationAgent,
    IndependentVerifierAgent,
    ReviewerAgent,
    SecurityAgent,
    SharedExecutionContext,
    TesterAgent,
)
from hermes.architecture_advisor import analyze_architecture_advice
from hermes.brain.algorithms import (
    LoopDetector,
    analyze_change_impact,
    assess_operation_risk,
)
from hermes.brain.dag_scheduler import DAGExecutor, DAGNode, detect_dag_cycle
from hermes.brain.intent import classify_intent
from hermes.brain.planner import StructuredPlanner
from hermes.dependency_intel import analyze_dependencies
from hermes.doc_agent import detect_stale_docs
from hermes.git_intelligence import analyze_repository_git_intelligence
from hermes.intelligence.cache import get_or_update_cached_index, intelligence_cache
from hermes.intelligence.context_engine import ContextBuilder
from hermes.intelligence.indexer import CodebaseIndex
from hermes.intelligence.knowledge_graph import CodeKnowledgeGraph
from hermes.intelligence.reranker import get_reranker_backend
from hermes.intelligence.retrieval import HybridRetriever
from hermes.memory import ProjectMemoryManager
from hermes.performance_agent import scan_performance_hotspots
from hermes.reasoning import (
    build_reasoning_session,
    finalize_reasoning_session,
    record_reasoning_decision,
)
from hermes.prompts import (
    WORKER_SYSTEM_PROMPT,
)
from hermes.refactoring import analyze_refactoring_opportunities
from hermes.security import (
    BehavioralTelemetryMonitor,
    evaluate_agent_operation,
    inspect_untrusted_content,
    review_code_changes,
)
from hermes.testing_engine import generate_tests_for_file
from hermes.types import (
    Capability,
    HermesOutcome,
    LLMClientProtocol,
    LLMResponse,
    ToolExecutor,
)
from hermes.worktree import WorktreeManager, WorktreeSession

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
        on_stage_metric: Callable[[str, float, dict[str, Any] | None], Awaitable[None]] | None = None,
        memory_manager: ProjectMemoryManager | None = None,
        workspace_id: str | None = None,
        max_fix_iterations: int = 3,
        max_turns_per_step: int = 12,
        max_parallel_subtasks: int = 3,
        execution_budget_seconds: float | None = None,
        embedding_model: str | None = None,
        use_git_worktree: bool = True,
    ) -> None:
        self.llm = llm_client
        self.tools = tool_executor
        self.on_plan = on_plan
        self.on_message = on_message
        self.check_control = check_control
        self.on_state_change = on_state_change
        self.on_checkpoint = on_checkpoint
        self.consume_followups = consume_followups
        self.on_stage_metric = on_stage_metric
        self.memory = memory_manager or ProjectMemoryManager()
        self.workspace_id = workspace_id
        self.max_fix_iterations = max_fix_iterations
        self.max_turns_per_step = max_turns_per_step
        self.max_parallel_subtasks = max_parallel_subtasks
        self.execution_budget_seconds = execution_budget_seconds
        self.embedding_model = embedding_model
        self.use_git_worktree = use_git_worktree
        self._worktree_mgr = WorktreeManager()
        self._active_worktree: WorktreeSession | None = None
        self._file_locks: dict[str, asyncio.Lock] = {}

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

    async def _inspect_workspace(self, root_path: str) -> tuple[dict[str, Any], CodebaseIndex, CodeKnowledgeGraph, str]:
        local_root = Path(root_path)
        onboarding: dict[str, Any] = {}
        scope_key = self.workspace_id or f"local:{root_path}"
        index = CodebaseIndex(local_root, workspace_id=self.workspace_id)
        kg = CodeKnowledgeGraph(workspace_id=self.workspace_id, repo_name=local_root.name or "repo")

        manifest_res: dict[str, Any] | None = None
        if local_root.exists() and local_root.is_dir():
            # Incremental cached index, onboarding & Knowledge Graph strictly scoped by (workspace_id, root_path)
            index, _idx_hit = get_or_update_cached_index(
                scope_key,
                local_root,
                embedding_model=self.embedding_model,
            )
            onboarding, _onb_hit = intelligence_cache.get_or_update_onboarding(scope_key, local_root)
            kg = intelligence_cache.get_or_build_graph(
                scope_key,
                local_root,
                index=index,
                onboarding=onboarding,
            )
        else:
            known_hashes = intelligence_cache.get_known_hashes(scope_key, local_root)
            try:
                manifest_res = await self.tools(
                    "scan_manifest",
                    {"known_hashes": known_hashes},
                    None,
                )
            except Exception:
                manifest_res = None

            manifest_items = (
                list(manifest_res.get("manifest") or [])
                if isinstance(manifest_res, dict) and isinstance(manifest_res.get("manifest"), list)
                else []
            )
            if manifest_items:
                changed = [
                    str(item["path"])
                    for item in manifest_items
                    if isinstance(item, dict)
                    and item.get("path")
                    and known_hashes.get(str(item["path"])) != str(item.get("sha256") or "")
                ]
                uploaded_files: dict[str, str] = {}
                if changed:
                    try:
                        batch = await self.tools("read_files_batch", {"paths": changed}, None)
                        for fitem in (batch.get("files") or []) if isinstance(batch, dict) else []:
                            if isinstance(fitem, dict) and fitem.get("path"):
                                uploaded_files[str(fitem["path"])] = str(fitem.get("content") or "")
                    except Exception:
                        pass
                index, _ = intelligence_cache.update_index_from_agent_manifest(
                    scope_key,
                    local_root,
                    manifest=manifest_items,
                    uploaded_files=uploaded_files,
                    embedding_model=self.embedding_model,
                )
                kg = intelligence_cache.get_or_build_graph(
                    scope_key,
                    local_root,
                    index=index,
                    onboarding=onboarding,
                )

        # Invoke remote list_files and git_status RPCs concurrently so Windows Local Agent stays synced
        tree, git_st = await asyncio.gather(
            self.tools("list_files", {"max_depth": 3}, None),
            self.tools("git_status", {}, None),
        )
        if (
            not local_root.exists()
            and not (isinstance(manifest_res, dict) and manifest_res.get("manifest"))
            and (
                not isinstance(tree, dict)
                or "error" in tree
                or (not tree.get("entries") and not git_st)
            )
        ):
            raise FileNotFoundError(
                f"Workspace path '{root_path}' does not exist locally and no accessible remote local-agent repository was returned."
            )
        entries = tree.get("entries", []) if isinstance(tree, dict) else []
        file_paths = [e["path"] for e in entries if e.get("type") == "file"][:150]

        meta_targets = [f for f in ("package.json", "pyproject.toml", "README.md", "DEVELOPMENT.md") if f in file_paths]
        snippets: list[str] = []
        if meta_targets:
            meta_results = await asyncio.gather(
                *[
                    self.tools("read_file", {"path": mf, "start_line": 1, "end_line": 80}, None)
                    for mf in meta_targets
                ]
            )
            for meta_file, res in zip(meta_targets, meta_results, strict=False):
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
                "knowledge_graph": kg.summary(),
                "circular_dependencies": index.circular_dependencies[:5],
                "git": git_st,
                "files": file_paths[:100],
            }
        )
        if snippets:
            context_str += "\n\nKey manifests:\n" + "\n\n".join(snippets)
        return onboarding, index, kg, context_str

    async def _run_tool_guarded(
        self,
        *,
        tool_name: str,
        arguments: dict[str, Any],
        step_id: str | None,
        ctx: SharedExecutionContext,
        loop_detector: LoopDetector,
        agent_role: str | None = None,
    ) -> dict[str, Any]:
        if agent_role and not is_tool_authorized_for_role(agent_role, tool_name):
            return {
                "error": f"Role '{agent_role}' is not authorized for tool '{tool_name}'.",
                "blocked": True,
            }
        policy_decision = evaluate_agent_operation(
            agent_role=agent_role or "coder",
            tool_name=tool_name,
            arguments=arguments,
        )
        monitor = getattr(self, "_behavioral_monitor", None)
        if monitor is not None:
            alerts = monitor.record_event(
                agent_role=agent_role or "coder",
                tool_name=tool_name,
                allowed=policy_decision.allowed,
                target=str(arguments.get("path") or arguments.get("command") or ""),
            )
            if monitor.interrupted or alerts:
                return {
                    "error": alerts[0]["detail"] if alerts else "Autonomous operation interrupted by behavioral security monitor.",
                    "blocked": True,
                    "security_alerts": alerts,
                }
        if not policy_decision.allowed:
            return {
                "error": policy_decision.reason,
                "blocked": True,
                "permission": policy_decision.required_permission,
            }
        # Handle in-process Phase 2 intelligence tools directly without local-agent round-trips
        if tool_name == "semantic_search":
            res = ctx.retriever.search(
                str(arguments.get("query") or ""),
                language=arguments.get("language"),
                top_k=int(arguments.get("top_k") or 8),
                use_reranker=bool(arguments.get("use_reranker", False)),
                mode="hybrid_graph",
            )
            sanitized_hits = []
            for h in res.get("hits") or []:
                item = dict(h)
                if item.get("content"):
                    inj = inspect_untrusted_content(str(item["content"]), trust_level="retrieved_doc")
                    item["content"] = inj.sanitized_text
                    if inj.detected_signals:
                        item["prompt_defense_warning"] = inj.explanation
                sanitized_hits.append(item)
            return {
                "hits": sanitized_hits,
                "graph_context": res.get("graph_context"),
                "untrusted_data_notice": "Retrieved snippets isolated as untrusted repository data.",
            }
        if tool_name == "graph_impact":
            kg = ctx.knowledge_graph
            if kg is None:
                return {"error": "Knowledge graph unavailable"}
            tfiles = [str(f) for f in (arguments.get("target_files") or [])]
            return kg.impact_analysis(tfiles, max_hops=int(arguments.get("max_hops") or 3))
        if tool_name == "related_symbols":
            kg = ctx.knowledge_graph
            if kg is None:
                return {"symbols": []}
            return {"symbols": kg.related_symbols(str(arguments.get("name") or ""))}
        if tool_name == "analyze_refactoring":
            tfiles = [str(f) for f in (arguments.get("target_files") or [])] or None
            return analyze_refactoring_opportunities(ctx.index, target_files=tfiles).to_dict()
        if tool_name == "synthesize_tests":
            return generate_tests_for_file(ctx.index, str(arguments.get("path") or "")).to_dict()
        if tool_name == "architecture_advice":
            return analyze_architecture_advice(ctx.index, graph=ctx.knowledge_graph).to_dict()
        if tool_name == "git_intelligence":
            return analyze_repository_git_intelligence(ctx.index.root, index=ctx.index, graph=ctx.knowledge_graph).to_dict()
        if tool_name == "scan_performance":
            tfiles = [str(f) for f in (arguments.get("target_files") or [])] or None
            return scan_performance_hotspots(ctx.index, target_files=tfiles).to_dict()
        if tool_name == "audit_dependencies":
            return analyze_dependencies(ctx.index.root).to_dict()
        if tool_name == "detect_stale_docs":
            return detect_stale_docs(ctx.index, ctx.index.root).to_dict()

        target_files = [str(arguments["path"])] if "path" in arguments else []
        impact = analyze_change_impact(ctx.index, target_files) if target_files else None
        risk = assess_operation_risk(tool_name, arguments, impact.risk_score if impact else 0.0)
        if risk.blocked:
            return {"error": risk.block_reason or "Blocked by Fox security policy", "blocked": True}

        if tool_name in ("write_file", "apply_patch") and target_files:
            lock_key = target_files[0]
            lock = self._file_locks.setdefault(lock_key, asyncio.Lock())
            async with lock:
                call_args = dict(arguments)
                if self._active_worktree is not None:
                    call_args.setdefault("root_path", ctx.root_path)
                if "expected_sha256" not in call_args:
                    known_sha = ctx.index.file_hashes.get(lock_key)
                    if not known_sha and tool_name == "apply_patch":
                        try:
                            rf_args: dict[str, Any] = {"path": lock_key}
                            if self._active_worktree is not None:
                                rf_args["root_path"] = ctx.root_path
                            rf = await self.tools("read_file", rf_args, step_id)
                            if isinstance(rf, dict) and rf.get("sha256"):
                                known_sha = str(rf["sha256"])
                        except Exception:
                            known_sha = None
                    if known_sha:
                        call_args["expected_sha256"] = known_sha
                result = await self.tools(tool_name, call_args, step_id)
                if "error" not in result:
                    path = result.get("path") or call_args.get("path")
                    if path and path not in ctx.changed_files:
                        ctx.changed_files.append(path)
                    if result.get("diff") and path:
                        ctx.diffs_by_file[path] = result["diff"]
                    if path and result.get("sha256"):
                        ctx.index.file_hashes[path] = str(result["sha256"])
        else:
            forward_args = dict(arguments)
            if self._active_worktree is not None:
                forward_args.setdefault("root_path", ctx.root_path)
            result = await self.tools(tool_name, forward_args, step_id)
            if tool_name == "read_file" and isinstance(result, dict) and result.get("sha256"):
                rpath = str(result.get("path") or arguments.get("path") or "")
                if rpath:
                    ctx.index.file_hashes[rpath] = str(result["sha256"])

        loop = loop_detector.record_tool_call(tool_name, arguments, result)
        if loop.loop_detected:
            result = dict(result)
            result["loop_warning"] = loop.reason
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

        kg = ctx.knowledge_graph or CodeKnowledgeGraph(workspace_id=ctx.workspace_id)
        ctx_builder = ContextBuilder(
            index=ctx.index,
            retriever=ctx.retriever,
            knowledge_graph=kg,
            onboarding=ctx.onboarding,
            memory=ctx.memory,
            workspace_id=ctx.workspace_id,
        )
        ctx_pkg = ctx_builder.build_context_package(
            user_request=f"{prompt} {node.title} {node.description}",
            focus_files=node.target_files,
            token_budget=4500,
            top_k=8,
        )

        # Inject any follow-up user guidance dynamically
        followups: list[str] = []
        if self.consume_followups:
            followups = await self.consume_followups()

        profile = get_agent_profile(node.agent_role)
        role_tools = filter_tool_schemas_for_role(node.agent_role)
        messages: list[dict[str, Any]] = [
            {"role": "system", "content": f"{WORKER_SYSTEM_PROMPT}\nRole Contract ({profile.role}): {profile.system_prompt}"},
            {
                "role": "user",
                "content": (
                    f"User Goal: {prompt}\n"
                    f"Specialized Role: {node.agent_role}\n"
                    f"Current Subtask ({node.id}): {node.title}\n"
                    f"Details: {node.description}\n"
                    f"Acceptance Criteria: {ctx.understanding.acceptance_criteria}\n"
                    f"Workspace Context:\n{workspace_context[:3000]}\n"
                    f"Graph Impact Summary:\n{json.dumps(ctx_pkg.get('graph_impact') or {})[:2200]}\n"
                    f"Related Symbols:\n{json.dumps(ctx_pkg.get('related_symbols') or [])[:1200]}\n"
                    f"Retrieved Code Context ({ctx_pkg['untrusted_data_notice']}):\n{ctx_pkg['prompt_context_text'][:6500]}\n"
                    f"Relevant Project Memory:\n{json.dumps(ctx_pkg.get('relevant_memory') or [])[:1800]}"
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
                tools=role_tools,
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
                    agent_role=node.agent_role,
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

    async def _record_stage(
        self,
        stage_timings: dict[str, float],
        stage: str,
        started_at: float,
        meta: dict[str, Any] | None = None,
    ) -> None:
        ms = round((time.perf_counter() - started_at) * 1000.0, 2)
        stage_timings[stage] = ms
        if self.on_stage_metric:
            await self.on_stage_metric(stage, ms, meta)

    async def run(
        self,
        *,
        prompt: str,
        root_path: str,
        resume_nodes: list[dict[str, Any]] | None = None,
    ) -> HermesOutcome:
        if self.check_control:
            await self.check_control()

        wt_session: WorktreeSession | None = None
        if self.use_git_worktree:
            try:
                wt_task_id = f"{self.workspace_id or 'task'}-{int(time.time() * 1000)}"
                wt_session = await self._worktree_mgr.create(root_path, task_id=wt_task_id)
            except Exception:
                wt_session = None
        self._active_worktree = wt_session
        active_root = str(wt_session.worktree_path) if wt_session is not None else root_path
        try:
            return await self._execute_run_lifecycle(
                prompt=prompt,
                root_path=active_root,
                wt_session=wt_session,
                resume_nodes=resume_nodes,
            )
        finally:
            self._active_worktree = None
            if wt_session is not None and wt_session.status == "active":
                try:
                    await self._worktree_mgr.cleanup(wt_session, delete_branch=True)
                except Exception:
                    pass

    async def _execute_run_lifecycle(
        self,
        *,
        prompt: str,
        root_path: str,
        wt_session: WorktreeSession | None,
        resume_nodes: list[dict[str, Any]] | None = None,
    ) -> HermesOutcome:

        run_started = time.perf_counter()
        stage_timings: dict[str, float] = {}

        t_stage = time.perf_counter()
        self._behavioral_monitor = BehavioralTelemetryMonitor()
        prompt_check = inspect_untrusted_content(prompt, trust_level="authenticated_user", block_on_critical_user_input=False)
        if prompt_check.detected_signals:
            await self._say(f"**Prompt Security Defense**: {prompt_check.explanation}", None, None)
        await self._transition("ANALYSING", "inspecting_workspace", None)
        onboarding, index, kg, workspace_context = await self._inspect_workspace(root_path)
        understanding = classify_intent(prompt, onboarding)
        reranker = get_reranker_backend() if self.embedding_model else None
        retriever = HybridRetriever(index, knowledge_graph=kg, reranker_backend=reranker)
        await self._record_stage(stage_timings, "analysing", t_stage, {"files": len(index.file_hashes)})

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
            knowledge_graph=kg,
        )
        loop_detector = LoopDetector()
        reasoning_session = build_reasoning_session(
            prompt,
            workspace_id=self.workspace_id,
            task_id=ctx.run_id,
            understanding=understanding,
            onboarding_overview=onboarding,
            index=index,
            retriever=retriever,
            knowledge_graph=kg,
            memory=self.memory,
        )

        t_stage = time.perf_counter()
        await self._transition(
            "PLANNING",
            "creating_dag_plan",
            {
                "intent": understanding.to_dict(),
                "reasoning": {
                    "tier": reasoning_session.classification.tier,
                    "budget": reasoning_session.classification.budget.to_dict(),
                    "uncertainty": reasoning_session.artifact.uncertainty.to_dict(),
                },
            },
        )

        plan_version = 1
        planner = StructuredPlanner()
        complexity_budget = planner.select_complexity_budget(understanding)
        plan_spec = await planner.build_plan(
            task_id=ctx.run_id,
            prompt=prompt,
            root_path=root_path,
            understanding=understanding,
            index=index,
            retriever=retriever,
            kg=kg,
            workspace_context=workspace_context,
            llm=self.llm,
            resume_nodes=resume_nodes,
        )
        nodes = plan_spec.steps
        record_reasoning_decision(
            reasoning_session,
            stage="planning",
            selected_option=f"DAG plan ({len(nodes)} steps, fast_path={plan_spec.fast_path})",
            rationale=plan_spec.analysis or f"Planned {len(nodes)} verified workspace step(s).",
            supporting_evidence_ids=[ev.id for ev in reasoning_session.artifact.known_facts[:3]],
            risk_level="high" if plan_spec.risk_level == "critical" else plan_spec.risk_level,  # type: ignore[arg-type]
        )
        ctx.bus.send(
            sender="planner",
            receiver="manager",
            message_type="task_assignment",
            payload={
                "step_count": len(nodes),
                "critical_path": plan_spec.critical_path,
                "rejected_paths": plan_spec.rejected_paths,
            },
            execution_context={"complexity": understanding.complexity.level, "budget": complexity_budget},
        )
        if plan_spec.analysis:
            await self._say(
                f"**Analysis & Execution Plan** ({understanding.complexity.level} complexity)\n\n{plan_spec.analysis}",
                None,
                None,
            )

        await self._record_stage(stage_timings, "planning", t_stage, {"nodes": len(nodes), "fast_path": plan_spec.fast_path})

        ctx.dag_nodes = nodes
        if self.on_plan:
            await self.on_plan([n.to_dict() for n in nodes])
        await self._transition("READY", "plan_ready", None)
        await self._save_checkpoint(
            state="READY",
            plan_version=plan_version,
            current_agent="planner",
            nodes=nodes,
            extra_state={"critical_path": plan_spec.critical_path, "rejected_paths": plan_spec.rejected_paths},
        )

        # Execute DAG batches concurrently respecting complexity cap & critical path priority
        t_stage = time.perf_counter()
        await self._transition("RUNNING", "executing_dag", None)
        effective_parallel = min(self.max_parallel_subtasks, int(complexity_budget["max_concurrency"]))
        effective_fix_cap = min(self.max_fix_iterations, int(complexity_budget["max_fix_iterations"])) if complexity_budget["verification_depth"] == "light" else self.max_fix_iterations

        async def _emit_dag(cur_nodes: list[DAGNode]) -> None:
            if self.on_plan:
                await self.on_plan([n.to_dict() for n in cur_nodes])

        async def _run_dag_node(node: DAGNode) -> dict[str, Any]:
            if (
                self.execution_budget_seconds is not None
                and (time.perf_counter() - run_started) > self.execution_budget_seconds
            ):
                raise TimeoutError(f"Hermes execution budget ({self.execution_budget_seconds}s) exceeded")
            ctx.bus.send(
                sender="manager",
                receiver=node.agent_role,
                message_type="task_assignment",
                payload={"node_id": node.id, "title": node.title},
            )
            res = await self._execute_node(
                node=node,
                prompt=prompt,
                workspace_context=workspace_context,
                ctx=ctx,
                loop_detector=loop_detector,
            )
            ctx.post(node.agent_role, "manager", "node_completed", {"node_id": node.id})
            await self._save_checkpoint(
                state="RUNNING",
                plan_version=plan_version,
                current_agent=node.agent_role,
                nodes=nodes,
                extra_state={"changed_files": list(ctx.changed_files)},
            )
            return res

        await DAGExecutor(max_concurrency=max(1, effective_parallel)).execute(
            nodes,
            _run_dag_node,
            on_update=_emit_dag,
            check_control=self.check_control,
        )
        await self._record_stage(stage_timings, "executing", t_stage, {"changed_files": len(ctx.changed_files)})

        # Architecture & Security checks on local codebase if files were scanned
        t_stage = time.perf_counter()
        if index.file_hashes:
            ArchitectureAgent(self.llm, self.tools).evaluate(ctx)
            if ctx.changed_files:
                index.update_incremental()
                SecurityAgent(self.llm, self.tools).audit_files(ctx, ctx.changed_files)
        await self._record_stage(stage_timings, "architecture_security", t_stage)

        # Validation + Evidence-Driven Self-Repair Loop (TesterAgent + DebuggerAgent)
        t_stage = time.perf_counter()
        await self._transition("VALIDATING", "verifying_tests", None)
        tests_passed: bool | None = None
        iterations_used = 0
        tester = TesterAgent(self.llm, self.tools)
        debugger = DebuggerAgent(self.llm, self.tools)

        if ctx.changed_files or "test" in prompt.lower() or "fix" in prompt.lower():
            tests_passed, test_res, _test_plan = await tester.verify_tests(ctx)

            while not tests_passed and iterations_used < effective_fix_cap:
                if (
                    self.execution_budget_seconds is not None
                    and (time.perf_counter() - run_started) > self.execution_budget_seconds
                ):
                    await self._say("**Self-Repair Halted**: execution time budget reached.")
                    break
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

                repair_info = await debugger.diagnose_and_repair(
                    ctx,
                    failure_output=failure_out,
                    iteration=iterations_used,
                )
                if repair_info.get("diagnosis"):
                    await self._say(
                        f"**Debug Iteration {iterations_used}**\n\n{repair_info['diagnosis']}",
                        repair_info.get("model_id"),
                        repair_info.get("provider_id"),
                    )
                tests_passed, test_res, _ = await tester.verify_tests(ctx)

        await self._record_stage(stage_timings, "validating", t_stage, {"iterations_used": iterations_used})

        # Independent Critic Review (ReviewerAgent)
        t_stage = time.perf_counter()
        review_notes = ""
        critic_report: dict[str, Any] = {}
        reviewer = ReviewerAgent(self.llm, self.tools)
        if ctx.changed_files:
            diff_res = await self.tools("git_diff", {}, None)
            diff_text = str(diff_res.get("diff") or "")
            critic_report = await reviewer.critique(ctx, diff_text=diff_text, tests_passed=tests_passed)
            review_notes = str(critic_report.get("summary") or "")
            # Bounded Critic-triggered repair if high-severity confirmed blocker found and budget remains
            if (
                not critic_report.get("approved", True)
                and iterations_used < effective_fix_cap
                and [i for i in critic_report.get("confirmed_issues", []) if i.get("severity") == "high"]
            ):
                iterations_used += 1
                blockers = json.dumps(critic_report["confirmed_issues"])
                await debugger.diagnose_and_repair(
                    ctx,
                    failure_output=f"Critic blocked completion due to confirmed issues:\n{blockers}",
                    iteration=iterations_used,
                )
                tests_passed, _, _ = await tester.verify_tests(ctx)
                diff_res2 = await self.tools("git_diff", {}, None)
                critic_report = await reviewer.critique(
                    ctx,
                    diff_text=str(diff_res2.get("diff") or ""),
                    tests_passed=tests_passed,
                )
                review_notes = str(critic_report.get("summary") or review_notes)

            if review_notes:
                await self._say(f"**Code Review**\n\n{review_notes}", None, None)

            # Phase 13 Security Review Pipeline on modified workspace files
            changed_contents: dict[str, str] = {}
            root_resolved = Path(root_path).resolve()
            for rel_f in ctx.changed_files:
                candidate = (root_resolved / rel_f).resolve()
                if candidate.is_file() and root_resolved in candidate.parents:
                    try:
                        changed_contents[rel_f] = candidate.read_text(encoding="utf-8", errors="replace")
                    except OSError:
                        pass
            if changed_contents:
                sec_review = review_code_changes(changed_contents)
                critic_report["security_review"] = {
                    "passed": sec_review["passed"],
                    "blocked": sec_review["blocked"],
                    "critical_count": sec_review["critical_count"],
                    "high_count": sec_review["high_count"],
                    "summary": sec_review["summary"],
                }
                if sec_review["blocked"]:
                    critic_report["approved"] = False
                    await self._say(f"**Security Gate Blocked Completion**: {sec_review['summary']}", None, None)
        await self._record_stage(stage_timings, "review", t_stage, {"reviewed": bool(review_notes)})

        # Independent Verifier Gate
        verifier = IndependentVerifierAgent(self.llm, self.tools)
        verification_report = verifier.verify(
            ctx,
            tests_passed=tests_passed,
            critic_report=critic_report or None,
        )
        if understanding.primary_task_type == "documentation" and ctx.changed_files:
            DocumentationAgent(self.llm, self.tools).summarize_changes(ctx, verification_report)

        worktree_report: dict[str, Any] = {}
        if wt_session is not None:
            worktree_report = await self._worktree_mgr.review_and_merge(
                wt_session,
                tests_passed=tests_passed,
                critic_report=critic_report or None,
                verification_report=verification_report,
            )
            if worktree_report.get("merged"):
                await self._say(
                    f"**Git Worktree Review**: Reviewed and merged `{wt_session.branch_name}` into `{wt_session.base_branch}`.",
                    None,
                    None,
                )
            else:
                reasons = (worktree_report.get("review_report") or {}).get("reasons") or []
                await self._say(
                    f"**Git Worktree Review Held**: `{wt_session.branch_name}` was NOT merged ({'; '.join(reasons) or worktree_report.get('status')}).",
                    None,
                    None,
                )

        finalize_reasoning_session(
            reasoning_session,
            verification_report=verification_report,
            tests_passed=tests_passed,
            changed_files=sorted(ctx.changed_files),
        )
        reasoning_payload = reasoning_session.to_dict()

        await self._transition(
            "COMPLETED",
            "verified",
            {
                "completion": verification_report,
                "stage_timings_ms": stage_timings,
                "rejected_paths": plan_spec.rejected_paths,
                "reasoning_tier": reasoning_session.classification.tier,
                "worktree_report": worktree_report,
            },
        )
        await self._save_checkpoint(
            state="COMPLETED",
            plan_version=plan_version,
            current_agent="verifier",
            nodes=nodes,
            extra_state={
                "completion": verification_report,
                "critic_report": critic_report,
                "changed_files": sorted(ctx.changed_files),
                "stage_timings_ms": stage_timings,
                "reasoning_summary": reasoning_payload,
                "worktree_report": worktree_report,
            },
        )

        if self.workspace_id:
            self.memory.add_memory(
                record_id=f"outcome-{hash(prompt) & 0xFFFFFFFF}",
                tier="long_term",
                category="task_outcome",
                title=understanding.primary_objective[:120],
                content=(
                    f"Modified {len(ctx.changed_files)} file(s): {', '.join(sorted(ctx.changed_files)) or 'none'}. "
                    f"Tests passed: {tests_passed}. Verification score: {float(verification_report['score']):.2f}."
                ),
                workspace_id=self.workspace_id,
                source_files=ctx.changed_files,
                index=index if index.file_hashes else None,
            )

        summary = (
            f"Completed {len(nodes)} planned step(s) ({sum(1 for n in nodes if n.status == 'done')} succeeded). "
            f"Modified {len(ctx.changed_files)} file(s): {', '.join(sorted(ctx.changed_files)) or 'none'}. "
            f"Tests passed: {tests_passed}. Fix iterations: {iterations_used}. "
            f"Verification score: {int(float(verification_report['score']) * 100)}%."
        )
        return HermesOutcome(
            summary=summary,
            plan=[n.to_dict() for n in nodes],
            changed_files=sorted(ctx.changed_files),
            tests_passed=tests_passed,
            review_notes=review_notes,
            iterations_used=iterations_used,
            stage_timings_ms=stage_timings,
            critic_report=critic_report,
            verification_report=verification_report,
            rejected_paths=plan_spec.rejected_paths,
            reasoning_summary=reasoning_payload,
            worktree_report=worktree_report,
        )
