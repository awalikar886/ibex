from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from typing import Any
from sqlalchemy import select

from app.db import get_session_factory
from app.models import AgentRun, IdeWorkspace, RunMessage, ToolExecution
from app.services.agent_gateway import agent_gateway
from app.services.approval_service import approval_coordinator, classify_tool_risk
from app.services.event_bus import event_bus

_active_tasks: dict[str, asyncio.Task[None]] = {}


def schedule_hermes_run(run_id: str) -> None:
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return
    if run_id in _active_tasks and not _active_tasks[run_id].done():
        return
    _active_tasks[run_id] = loop.create_task(_execute_run(run_id))


async def _execute_run(run_id: str) -> None:
    """Bridges AgentRun persistence, Windows Local Agent tools, Model Router, and Hermes."""
    from app.routers.runs import get_run_control

    factory = get_session_factory()
    ctrl = get_run_control(run_id)

    try:
        # Lazy import so Hermes stays decoupled from FastAPI HTTP layers
        from hermes.agent import HermesOrchestrator
        from app.router_engine.model_router import BackendRouterClient

        async with factory() as db:
            run = await db.get(AgentRun, run_id)
            if not run:
                return
            ws = await db.get(IdeWorkspace, run.workspace_id)
            if not ws:
                run.status = "failed"
                run.error_message = "Workspace not found"
                await db.commit()
                return
            user_id = run.user_id
            workspace_id = ws.id
            root_path = ws.root_path
            agent_id = ws.agent_id
            prompt = run.prompt
            routing_mode = run.routing_mode
            approval_policy = getattr(run, "approval_policy", "default") or "default"
            selected_model_id = run.selected_model_id
            max_iterations = run.max_iterations

            run.status = "planning"
            await db.commit()

        await event_bus.publish(f"ide:run:{run_id}", {"type": "run_status", "status": "planning"})

        async def check_control() -> None:
            if ctrl["stopped"]:
                raise RuntimeError("RUN_STOPPED")
            if ctrl["paused"]:
                await ctrl["resume_event"].wait()
                if ctrl["stopped"]:
                    raise RuntimeError("RUN_STOPPED")

        async def execute_tool(tool_name: str, arguments: dict[str, Any], step_id: str | None = None) -> dict[str, Any]:
            await check_control()
            resolved_agent = agent_id
            if not resolved_agent or not agent_gateway.is_online(resolved_agent):
                live = agent_gateway.find_user_agent(user_id)
                resolved_agent = live.agent_id if live else None
            if not resolved_agent:
                raise RuntimeError("Windows Local Agent is offline")

            call_args = {"root_path": root_path, **arguments}
            if tool_name == "run_command":
                call_args.setdefault("workspace_id", workspace_id)
                call_args.setdefault("run_id", run_id)

            async with factory() as db:
                tool_row = ToolExecution(
                    run_id=run_id,
                    step_id=step_id,
                    tool_name=tool_name,
                    arguments_json=arguments,
                    status="pending",
                )
                db.add(tool_row)
                await db.commit()
                await db.refresh(tool_row)
                tool_exec_id = tool_row.id

            needs_approval, risk_level, title = classify_tool_risk(
                tool_name,
                arguments,
                confirm_all=(approval_policy == "confirm_all"),
            )
            if needs_approval:
                async with factory() as db:
                    tr = await db.get(ToolExecution, tool_exec_id)
                    if tr:
                        tr.status = "waiting_approval"
                        await db.commit()
                decision, note = await approval_coordinator.request_and_wait(
                    run_id=run_id,
                    user_id=user_id,
                    tool_execution_id=tool_exec_id,
                    action_type=tool_name,
                    title=title,
                    description=f"Hermes requested `{tool_name}` in workspace `{root_path}`.",
                    risk_level=risk_level,
                    payload_json=arguments,
                )
                if decision != "approved":
                    async with factory() as db:
                        tr = await db.get(ToolExecution, tool_exec_id)
                        if tr:
                            tr.status = "rejected"
                            tr.error_message = note or f"Action {decision} by user"
                            tr.completed_at = datetime.now(timezone.utc)
                            await db.commit()
                    await event_bus.publish(
                        f"ide:run:{run_id}",
                        {
                            "type": "tool_updated",
                            "tool": {
                                "id": tool_exec_id,
                                "tool_name": tool_name,
                                "status": "rejected",
                                "error_message": note or f"Action {decision}",
                            },
                        },
                    )
                    return {"rejected": True, "reason": note or decision}

            await check_control()
            async with factory() as db:
                tr = await db.get(ToolExecution, tool_exec_id)
                if tr:
                    tr.status = "running"
                    await db.commit()

            await event_bus.publish(
                f"ide:run:{run_id}",
                {
                    "type": "tool_started",
                    "tool": {
                        "id": tool_exec_id,
                        "step_id": step_id,
                        "tool_name": tool_name,
                        "arguments_json": arguments,
                        "status": "running",
                    },
                },
            )

            started = asyncio.get_running_loop().time()
            try:
                result = await agent_gateway.call_tool(resolved_agent, tool_name, call_args)
                elapsed_ms = int((asyncio.get_running_loop().time() - started) * 1000)
                async with factory() as db:
                    tr = await db.get(ToolExecution, tool_exec_id)
                    if tr:
                        tr.status = "completed"
                        tr.output_json = result
                        tr.duration_ms = elapsed_ms
                        tr.completed_at = datetime.now(timezone.utc)
                        await db.commit()
                await event_bus.publish(
                    f"ide:run:{run_id}",
                    {
                        "type": "tool_completed",
                        "tool": {
                            "id": tool_exec_id,
                            "step_id": step_id,
                            "tool_name": tool_name,
                            "status": "completed",
                            "duration_ms": elapsed_ms,
                            "output_json": result,
                        },
                    },
                )
                return result
            except Exception as exc:
                elapsed_ms = int((asyncio.get_running_loop().time() - started) * 1000)
                async with factory() as db:
                    tr = await db.get(ToolExecution, tool_exec_id)
                    if tr:
                        tr.status = "failed"
                        tr.error_message = str(exc)
                        tr.duration_ms = elapsed_ms
                        tr.completed_at = datetime.now(timezone.utc)
                        await db.commit()
                await event_bus.publish(
                    f"ide:run:{run_id}",
                    {
                        "type": "tool_failed",
                        "tool": {
                            "id": tool_exec_id,
                            "step_id": step_id,
                            "tool_name": tool_name,
                            "status": "failed",
                            "error_message": str(exc),
                        },
                    },
                )
                raise

        async def emit_plan(plan: list[dict[str, Any]]) -> None:
            async with factory() as db:
                r = await db.get(AgentRun, run_id)
                if r:
                    r.plan_json = plan
                    if r.status == "planning":
                        r.status = "running"
                    await db.commit()
            await event_bus.publish(f"ide:run:{run_id}", {"type": "plan_updated", "plan": plan})

        async def emit_message(content: str, model_used: str | None = None, provider_used: str | None = None) -> None:
            async with factory() as db:
                msg = RunMessage(
                    run_id=run_id,
                    role="hermes",
                    content=content,
                    model_used=model_used,
                    provider_used=provider_used,
                )
                db.add(msg)
                r = await db.get(AgentRun, run_id)
                if r and model_used:
                    r.active_model_id = model_used
                    r.active_provider_id = provider_used
                await db.commit()
                await db.refresh(msg)
                msg_id = msg.id
                created_at = msg.created_at.isoformat()
            await event_bus.publish(
                f"ide:run:{run_id}",
                {
                    "type": "message",
                    "message": {
                        "id": msg_id,
                        "role": "hermes",
                        "content": content,
                        "model_used": model_used,
                        "provider_used": provider_used,
                        "created_at": created_at,
                    },
                },
            )

        _followup_queues: dict[str, list[str]] = getattr(schedule_hermes_run, "_followups", {})
        if not hasattr(schedule_hermes_run, "_followups"):
            setattr(schedule_hermes_run, "_followups", _followup_queues)

        async def consume_followups() -> list[str]:
            items = _followup_queues.pop(run_id, [])
            return list(items)

        async def emit_state_change(
            sm_state: str,
            phase: str | None = None,
            extra: dict | None = None,
        ) -> None:
            from app.models import AgentRun as _AgentRun

            async with factory() as db:
                row = await db.get(_AgentRun, run_id)
                if row:
                    row.state_machine_state = sm_state
                    if phase is not None:
                        row.current_phase = phase
                    if extra and "intent" in extra:
                        row.intent_json = extra["intent"]
                    await db.commit()
            await event_bus.publish(
                f"ide:run:{run_id}",
                {
                    "type": "state_machine",
                    "state_machine_state": sm_state,
                    "current_phase": phase,
                    "extra": extra or {},
                },
            )

        async def save_checkpoint(snap_data: dict) -> None:
            from app.models import AgentRun as _AgentRun, TaskCheckpoint

            async with factory() as db:
                row = await db.get(_AgentRun, run_id)
                next_ver = ((row.checkpoint_version if row else 0) or 0) + 1
                if row:
                    row.checkpoint_version = next_ver
                cp = TaskCheckpoint(
                    run_id=run_id,
                    version=next_ver,
                    state_machine_state=str(snap_data.get("state_machine_state") or "RUNNING"),
                    plan_version=int(snap_data.get("plan_version") or 1),
                    current_agent=snap_data.get("current_agent"),
                    subtask_states_json=snap_data.get("subtask_states") or [],
                    execution_state_json=snap_data.get("execution_state") or {},
                    patch_refs_json=[],
                    validation_results_json={},
                )
                db.add(cp)
                await db.commit()
            await event_bus.publish(
                f"ide:run:{run_id}",
                {"type": "checkpoint_saved", "version": next_ver, "state_machine_state": cp.state_machine_state},
            )

        from app.models import MemoryEntry, TaskCheckpoint
        from sqlalchemy import select as _select

        resume_nodes_arg = None
        async with factory() as db:
            run_row = await db.get(AgentRun, run_id)
            ws_id = run_row.workspace_id if run_row else None
            # Check for latest incomplete checkpoint when resuming
            if run_row and (run_row.checkpoint_version or 0) > 0:
                latest_cp = await db.scalar(
                    _select(TaskCheckpoint)
                    .where(TaskCheckpoint.run_id == run_id)
                    .order_by(TaskCheckpoint.version.desc())
                )
                if latest_cp and latest_cp.state_machine_state not in ("COMPLETED", "CANCELLED"):
                    resume_nodes_arg = latest_cp.subtask_states_json or None

        llm_client = BackendRouterClient(
            user_id=user_id,
            routing_mode=routing_mode,
            manual_model_id=selected_model_id,
        )
        orchestrator = HermesOrchestrator(
            llm_client=llm_client,
            tool_executor=execute_tool,
            on_plan=emit_plan,
            on_message=emit_message,
            check_control=check_control,
            on_state_change=emit_state_change,
            on_checkpoint=save_checkpoint,
            consume_followups=consume_followups,
            workspace_id=ws_id,
            max_fix_iterations=max_iterations,
        )
        outcome = await orchestrator.run(prompt=prompt, root_path=root_path, resume_nodes=resume_nodes_arg)

        if ws_id:
            from hermes.memory import content_digest, redact_secrets

            async with factory() as db:
                title = redact_secrets(prompt[:160])
                summary_txt = redact_secrets(outcome.summary)
                digest = content_digest(title, summary_txt)
                existing_mem = await db.scalar(
                    _select(MemoryEntry).where(
                        MemoryEntry.user_id == user_id,
                        MemoryEntry.workspace_id == ws_id,
                        MemoryEntry.content_hash == digest,
                    )
                )
                if not existing_mem:
                    db.add(
                        MemoryEntry(
                            user_id=user_id,
                            workspace_id=ws_id,
                            run_id=run_id,
                            tier="long_term",
                            category="task_outcome",
                            title=title,
                            content=summary_txt,
                            source_files_json=outcome.changed_files,
                            content_hash=digest,
                        )
                    )
                    await db.commit()

        async with factory() as db:
            r = await db.get(AgentRun, run_id)
            if r:
                r.status = "completed"
                r.state_machine_state = "COMPLETED"
                r.current_phase = "verified"
                r.summary = outcome.summary
                r.iterations_used = outcome.iterations_used
                r.completed_at = datetime.now(timezone.utc)
                await db.commit()
        await event_bus.publish(
            f"ide:run:{run_id}",
            {
                "type": "run_status",
                "status": "completed",
                "state_machine_state": "COMPLETED",
                "summary": outcome.summary,
            },
        )
    except Exception as exc:
        stopped = str(exc) == "RUN_STOPPED"
        async with factory() as db:
            r = await db.get(AgentRun, run_id)
            if r:
                r.status = "stopped" if stopped else "failed"
                if not stopped:
                    r.error_message = str(exc)
                r.completed_at = datetime.now(timezone.utc)
                await db.commit()
        await event_bus.publish(
            f"ide:run:{run_id}",
            {
                "type": "run_status",
                "status": "stopped" if stopped else "failed",
                "error_message": None if stopped else str(exc),
            },
        )
    finally:
        _active_tasks.pop(run_id, None)
