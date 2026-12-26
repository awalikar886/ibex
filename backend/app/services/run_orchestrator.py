from __future__ import annotations

import asyncio
from collections import deque
from datetime import datetime, timedelta, timezone
import json
from typing import Any
from sqlalchemy import select

from app.config import get_settings
from app.db import get_session_factory
from app.models import (
    AgentRun,
    ApprovalRequest,
    IdeWorkspace,
    MemoryEntry,
    RunMessage,
    TaskCheckpoint,
    ToolExecution,
)
from app.observability import log_event, metrics
from app.redis_client import get_redis
from app.services.agent_gateway import agent_gateway
from app.services.approval_service import approval_coordinator, classify_tool_risk
from app.services.event_bus import event_bus
from app.telemetry import PerformanceSpan, telemetry_store

_active_tasks: dict[str, asyncio.Task[None]] = {}

_PHASE_PROGRESS: dict[str, int] = {
    "CREATED": 5,
    "ANALYSING": 15,
    "PLANNING": 30,
    "READY": 40,
    "RUNNING": 55,
    "WAITING_FOR_APPROVAL": 60,
    "RETRYING": 70,
    "VALIDATING": 88,
    "COMPLETED": 100,
    "FAILED": 100,
    "CANCELLED": 100,
}


def _as_utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt


async def _acquire_run_lock(run_id: str, worker_id: str, ttl_seconds: int) -> bool:
    try:
        redis = get_redis()
        acquired = await redis.set(f"ibex:lock:run:{run_id}", worker_id, ex=ttl_seconds, nx=True)
        if not acquired:
            current = await redis.get(f"ibex:lock:run:{run_id}")
            if current != worker_id:
                return False
    except Exception:
        pass

    factory = get_session_factory()
    now = datetime.now(timezone.utc)
    async with factory() as db:
        run = await db.get(AgentRun, run_id)
        if not run:
            return False
        lease_exp = _as_utc(run.lease_expires_at)
        if run.worker_id and run.worker_id != worker_id and lease_exp and lease_exp > now:
            return False
        run.worker_id = worker_id
        run.lease_expires_at = now + timedelta(seconds=ttl_seconds)
        if run.started_at is None:
            run.started_at = now
        await db.commit()
    return True


async def _renew_run_lease(run_id: str, worker_id: str, ttl_seconds: int) -> None:
    try:
        redis = get_redis()
        current = await redis.get(f"ibex:lock:run:{run_id}")
        if current == worker_id:
            await redis.expire(f"ibex:lock:run:{run_id}", ttl_seconds)
    except Exception:
        pass

    factory = get_session_factory()
    async with factory() as db:
        run = await db.get(AgentRun, run_id)
        if run and run.worker_id == worker_id:
            run.lease_expires_at = datetime.now(timezone.utc) + timedelta(seconds=ttl_seconds)
            await db.commit()


async def _release_run_lock(run_id: str, worker_id: str) -> None:
    try:
        redis = get_redis()
        current = await redis.get(f"ibex:lock:run:{run_id}")
        if current == worker_id:
            await redis.delete(f"ibex:lock:run:{run_id}")
    except Exception:
        pass

    factory = get_session_factory()
    async with factory() as db:
        run = await db.get(AgentRun, run_id)
        if run and run.worker_id == worker_id:
            run.lease_expires_at = None
            await db.commit()


async def publish_control_signal(
    run_id: str,
    *,
    paused: bool | None = None,
    stopped: bool | None = None,
) -> None:
    try:
        redis = get_redis()
        key = f"ibex:run:{run_id}:control"
        raw = await redis.get(key)
        state = json.loads(raw) if raw else {"paused": False, "stopped": False}
        if paused is not None:
            state["paused"] = paused
        if stopped is not None:
            state["stopped"] = stopped
        await redis.set(key, json.dumps(state), ex=86_400)
    except Exception:
        pass


MAX_FOLLOWUP_QUEUE_SIZE = 100
MAX_FOLLOWUP_RUNS = 500


async def enqueue_followup_message(run_id: str, content: str) -> None:
    try:
        redis = get_redis()
        key = f"ibex:run:{run_id}:followups"
        await redis.rpush(key, content)
        await redis.ltrim(key, -MAX_FOLLOWUP_QUEUE_SIZE, -1)
        await redis.expire(key, 86_400)
        return
    except Exception:
        pass
    followups: dict[str, deque[str]] = getattr(schedule_hermes_run, "_followups", {})
    if not hasattr(schedule_hermes_run, "_followups"):
        schedule_hermes_run._followups = followups
    if run_id not in followups and len(followups) >= MAX_FOLLOWUP_RUNS:
        oldest_key = next(iter(followups))
        followups.pop(oldest_key, None)
    q = followups.get(run_id)
    if q is None:
        q = deque(maxlen=MAX_FOLLOWUP_QUEUE_SIZE)
        followups[run_id] = q
    q.append(content)


async def _pop_followups(run_id: str) -> list[str]:
    out: list[str] = []
    try:
        redis = get_redis()
        key = f"ibex:run:{run_id}:followups"
        while len(out) < MAX_FOLLOWUP_QUEUE_SIZE:
            item = await redis.lpop(key)
            if item is None:
                break
            out.append(str(item))
    except Exception:
        pass
    mem_q: dict[str, deque[str]] = getattr(schedule_hermes_run, "_followups", {})
    q = mem_q.pop(run_id, None)
    if q:
        out.extend(list(q))
    return out


def schedule_hermes_run(run_id: str) -> None:
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return
    if run_id in _active_tasks and not _active_tasks[run_id].done():
        return
    _active_tasks[run_id] = loop.create_task(_execute_run(run_id))


async def recover_interrupted_runs() -> list[str]:
    """Recovers runs left active when a previous backend worker terminated unexpectedly."""
    factory = get_session_factory()
    now = datetime.now(timezone.utc)
    resumed_ids: list[str] = []

    async with factory() as db:
        # Expire overdue pending approvals first
        pending_apps = (
            await db.scalars(select(ApprovalRequest).where(ApprovalRequest.status == "pending"))
        ).all()
        for app in pending_apps:
            exp = _as_utc(app.expires_at)
            if exp and exp <= now:
                app.status = "expired"
                app.decided_at = now
                app.decision_note = "Expired while backend restarted"

        active_runs = (
            await db.scalars(
                select(AgentRun).where(
                    AgentRun.status.in_(("queued", "planning", "running", "waiting_approval"))
                )
            )
        ).all()
        for run in active_runs:
            if run.id in _active_tasks and not _active_tasks[run.id].done():
                continue
            lease_exp = _as_utc(run.lease_expires_at)
            if lease_exp and lease_exp > now and run.worker_id:
                continue

            if run.cancel_requested:
                run.status = "stopped"
                run.state_machine_state = "CANCELLED"
                run.completed_at = now
                run.worker_id = None
                run.lease_expires_at = None
                continue

            if (run.retry_count or 0) >= 2:
                run.status = "failed"
                run.state_machine_state = "FAILED"
                run.error_message = "Run interrupted repeatedly across worker restarts; manual resume required."
                run.completed_at = now
                run.worker_id = None
                run.lease_expires_at = None
                continue

            run.retry_count = (run.retry_count or 0) + 1
            run.state_machine_state = "RETRYING"
            run.status = "queued"
            run.worker_id = None
            run.lease_expires_at = None
            resumed_ids.append(run.id)

        await db.commit()

    for rid in resumed_ids:
        schedule_hermes_run(rid)
    return resumed_ids


async def _execute_run(run_id: str) -> None:
    """Durable coordinator bridging AgentRun persistence, Redis locks/controls, Local Agent tools, and Hermes."""
    from app.routers.runs import get_run_control
    from hermes.agent import HermesOrchestrator
    from app.router_engine.model_router import BackendRouterClient

    settings = get_settings()
    worker_id = settings.worker_id
    lease_ttl = max(15, settings.run_lease_ttl_seconds)

    if not await _acquire_run_lock(run_id, worker_id, lease_ttl):
        log_event("info", "Skipping duplicate run execution; lock held by active worker", run_id=run_id)
        return

    factory = get_session_factory()
    ctrl = get_run_control(run_id)
    heartbeat_task: asyncio.Task[None] | None = None

    try:
        async with factory() as db:
            run = await db.get(AgentRun, run_id)
            if not run:
                return
            if run.cancel_requested or run.status in ("stopped", "cancelled"):
                return
            ws = await db.get(IdeWorkspace, run.workspace_id)
            if not ws:
                run.status = "failed"
                run.state_machine_state = "FAILED"
                run.error_message = "Workspace not found"
                run.completed_at = datetime.now(timezone.utc)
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
            run_timeout = getattr(run, "timeout_seconds", None) or settings.run_timeout_seconds

            run.status = "planning"
            run.progress_percent = max(run.progress_percent or 0, 10)
            await db.commit()

        metrics.inc("runs_started_total")
        log_event("info", "Executing durable Hermes run", run_id=run_id, worker_id=worker_id, workspace_id=workspace_id)
        await event_bus.publish(
            f"ide:run:{run_id}",
            {"type": "run_status", "status": "planning", "progress_percent": 10},
        )

        async def _heartbeat_loop() -> None:
            while True:
                await asyncio.sleep(max(5, lease_ttl // 3))
                await _renew_run_lease(run_id, worker_id, lease_ttl)

        heartbeat_task = asyncio.create_task(_heartbeat_loop())

        async def check_control() -> None:
            # Check in-memory control, Redis control signal, and DB durable flags
            if ctrl["stopped"]:
                raise RuntimeError("RUN_STOPPED")
            try:
                redis = get_redis()
                raw = await redis.get(f"ibex:run:{run_id}:control")
                if raw:
                    rctrl = json.loads(raw)
                    if rctrl.get("stopped"):
                        ctrl["stopped"] = True
                        raise RuntimeError("RUN_STOPPED")
                    if rctrl.get("paused"):
                        ctrl["paused"] = True
                        ctrl["resume_event"].clear()
            except RuntimeError:
                raise
            except Exception:
                pass

            async with factory() as db:
                row = await db.get(AgentRun, run_id)
                if row:
                    if row.cancel_requested or row.status in ("stopped", "cancelled"):
                        ctrl["stopped"] = True
                        raise RuntimeError("RUN_STOPPED")
                    if row.status == "paused" and not ctrl["paused"]:
                        ctrl["paused"] = True
                        ctrl["resume_event"].clear()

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
                    workspace_id=workspace_id,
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
            done_steps = sum(1 for st in plan if st.get("status") == "done")
            total_steps = max(1, len(plan))
            progress = 40 + int((done_steps / total_steps) * 45)
            active_step = next((st.get("title") for st in plan if st.get("status") == "in_progress"), None)
            async with factory() as db:
                r = await db.get(AgentRun, run_id)
                if r:
                    r.plan_json = plan
                    r.progress_percent = max(r.progress_percent or 0, progress)
                    if active_step:
                        r.current_step_title = str(active_step)[:200]
                    if r.status == "planning":
                        r.status = "running"
                    await db.commit()
            await event_bus.publish(
                f"ide:run:{run_id}",
                {
                    "type": "plan_updated",
                    "plan": plan,
                    "progress_percent": progress,
                    "current_step_title": active_step,
                },
            )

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

        async def consume_followups() -> list[str]:
            return await _pop_followups(run_id)

        async def emit_state_change(
            sm_state: str,
            phase: str | None = None,
            extra: dict | None = None,
        ) -> None:
            pct = _PHASE_PROGRESS.get(sm_state)
            async with factory() as db:
                row = await db.get(AgentRun, run_id)
                if row:
                    row.state_machine_state = sm_state
                    if phase is not None:
                        row.current_phase = phase
                    if pct is not None:
                        row.progress_percent = max(row.progress_percent or 0, pct)
                    if extra and "intent" in extra:
                        row.intent_json = extra["intent"]
                    await db.commit()
            await event_bus.publish(
                f"ide:run:{run_id}",
                {
                    "type": "state_machine",
                    "state_machine_state": sm_state,
                    "current_phase": phase,
                    "progress_percent": pct,
                    "extra": extra or {},
                },
            )

        async def save_checkpoint(snap_data: dict) -> None:
            with telemetry_store.measure("db", "save_checkpoint", run_id=run_id, trace_id=run_id):
                async with factory() as db:
                    row = await db.get(AgentRun, run_id)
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

        async def emit_token_delta(delta: str) -> None:
            await event_bus.publish(
                f"ide:run:{run_id}",
                {"type": "token_delta", "delta": delta},
            )

        async def emit_stage_metric(stage: str, duration_ms: float, meta: dict[str, Any] | None = None) -> None:
            telemetry_store.record_span(
                PerformanceSpan(
                    category="hermes_stage",
                    name=stage,
                    duration_ms=duration_ms,
                    trace_id=run_id,
                    run_id=run_id,
                    metadata=meta or {},
                )
            )

        resume_nodes_arg = None
        async with factory() as db:
            run_row = await db.get(AgentRun, run_id)
            ws_id = run_row.workspace_id if run_row else None
            if run_row and (run_row.checkpoint_version or 0) > 0:
                latest_cp = await db.scalar(
                    select(TaskCheckpoint)
                    .where(TaskCheckpoint.run_id == run_id)
                    .order_by(TaskCheckpoint.version.desc())
                )
                if latest_cp and latest_cp.state_machine_state not in ("COMPLETED", "CANCELLED"):
                    resume_nodes_arg = latest_cp.subtask_states_json or None

        llm_client = BackendRouterClient(
            user_id=user_id,
            routing_mode=routing_mode,
            manual_model_id=selected_model_id,
            trace_id=run_id,
            run_id=run_id,
            stream_callback=emit_token_delta,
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
            on_stage_metric=emit_stage_metric,
            workspace_id=ws_id,
            max_fix_iterations=max_iterations,
            execution_budget_seconds=float(run_timeout),
            embedding_model="Xenova/bge-small-en-v1.5",
        )
        outcome = await asyncio.wait_for(
            orchestrator.run(prompt=prompt, root_path=root_path, resume_nodes=resume_nodes_arg),
            timeout=float(run_timeout),
        )

        if ws_id:
            from hermes.memory import content_digest, redact_secrets

            async with factory() as db:
                title = redact_secrets(prompt[:160])
                summary_txt = redact_secrets(outcome.summary)
                digest = content_digest(title, summary_txt)
                existing_mem = await db.scalar(
                    select(MemoryEntry).where(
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
                r.progress_percent = 100
                r.summary = outcome.summary
                r.iterations_used = outcome.iterations_used
                r.completed_at = datetime.now(timezone.utc)
                await db.commit()
        metrics.inc("runs_completed_total")
        log_event("info", "Hermes run completed", run_id=run_id, iterations=outcome.iterations_used)
        await event_bus.publish(
            f"ide:run:{run_id}",
            {
                "type": "run_status",
                "status": "completed",
                "state_machine_state": "COMPLETED",
                "progress_percent": 100,
                "summary": outcome.summary,
            },
        )
    except Exception as exc:
        stopped = str(exc) == "RUN_STOPPED" or isinstance(exc, asyncio.CancelledError)
        timed_out = isinstance(exc, TimeoutError)
        err_msg = (
            f"Run exceeded maximum execution timeout ({settings.run_timeout_seconds}s)"
            if timed_out
            else (None if stopped else str(exc))
        )
        await approval_coordinator.cancel_pending_for_run(
            run_id,
            reason="Run cancelled or terminated",
        )
        async with factory() as db:
            r = await db.get(AgentRun, run_id)
            if r:
                r.status = "stopped" if stopped else "failed"
                r.state_machine_state = "CANCELLED" if stopped else "FAILED"
                if err_msg:
                    r.error_message = err_msg
                r.completed_at = datetime.now(timezone.utc)
                await db.commit()
        metrics.inc("runs_stopped_total" if stopped else "runs_failed_total")
        log_event(
            "info" if stopped else "error",
            "Hermes run terminated",
            run_id=run_id,
            stopped=stopped,
            timed_out=timed_out,
            error=err_msg,
        )
        await event_bus.publish(
            f"ide:run:{run_id}",
            {
                "type": "run_status",
                "status": "stopped" if stopped else "failed",
                "state_machine_state": "CANCELLED" if stopped else "FAILED",
                "error_message": err_msg,
            },
        )
    finally:
        if heartbeat_task and not heartbeat_task.done():
            heartbeat_task.cancel()
        await _release_run_lock(run_id, worker_id)
        _active_tasks.pop(run_id, None)
