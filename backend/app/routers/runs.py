from __future__ import annotations

import asyncio
from typing import Any
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.security import AuthenticatedCaller, require_caller
from app.db import get_db
from app.models import (
    AgentRun,
    ApprovalRequest,
    RunMessage,
    ToolExecution,
)
from app.router_engine.free_policy import FreePolicyViolationError
from app.router_engine.registry import get_static_model_map
from app.schemas.ide import RunCreateIn, RunMessageIn, RunOut
from app.services.event_bus import event_bus
from app.services.tenancy import authorize_mutation
from app.telemetry import telemetry_store

router = APIRouter(prefix="/ide/runs", tags=["runs"])

# Active run control flags & background tasks keyed by run_id
_run_controls: dict[str, dict[str, Any]] = {}


def get_run_control(run_id: str) -> dict[str, Any]:
    ctrl = _run_controls.get(run_id)
    if not ctrl:
        ctrl = {"paused": False, "stopped": False, "resume_event": asyncio.Event()}
        ctrl["resume_event"].set()
        _run_controls[run_id] = ctrl
    return ctrl


def _serialize_run(run: AgentRun) -> RunOut:
    return RunOut(
        id=run.id,
        workspace_id=run.workspace_id,
        prompt=run.prompt,
        status=run.status,
        state_machine_state=getattr(run, "state_machine_state", "CREATED") or "CREATED",
        current_phase=getattr(run, "current_phase", None),
        intent_json=getattr(run, "intent_json", None) or {},
        checkpoint_version=getattr(run, "checkpoint_version", 0) or 0,
        routing_mode=run.routing_mode,
        approval_policy=getattr(run, "approval_policy", "default") or "default",
        selected_model_id=run.selected_model_id,
        active_model_id=run.active_model_id,
        active_provider_id=run.active_provider_id,
        plan_json=run.plan_json or [],
        summary=run.summary,
        error_message=run.error_message,
        iterations_used=run.iterations_used,
        max_iterations=run.max_iterations,
        progress_percent=getattr(run, "progress_percent", 0) or 0,
        current_step_title=getattr(run, "current_step_title", None),
        worker_id=getattr(run, "worker_id", None),
        cancel_requested=bool(getattr(run, "cancel_requested", False)),
        retry_count=getattr(run, "retry_count", 0) or 0,
        timeout_seconds=getattr(run, "timeout_seconds", 900) or 900,
        started_at=getattr(run, "started_at", None),
        created_at=run.created_at,
        updated_at=run.updated_at,
        completed_at=run.completed_at,
    )


@router.get("", response_model=list[RunOut])
async def list_runs(
    workspace_id: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    caller: AuthenticatedCaller = Depends(require_caller),
    db: AsyncSession = Depends(get_db),
) -> list[RunOut]:
    stmt = select(AgentRun).where(AgentRun.user_id == caller.user_id)
    if workspace_id:
        stmt = stmt.where(AgentRun.workspace_id == workspace_id)
    stmt = stmt.order_by(AgentRun.created_at.desc()).offset(offset).limit(limit)
    rows = (await db.scalars(stmt)).all()
    return [_serialize_run(r) for r in rows]


@router.post("", response_model=RunOut)
async def create_run(
    body: RunCreateIn,
    caller: AuthenticatedCaller = Depends(require_caller),
    db: AsyncSession = Depends(get_db),
) -> RunOut:
    auth = await authorize_mutation(
        caller,
        db,
        workspace_id=body.workspace_id,
        check_workspace_agent=True,
    )
    ws = auth.workspace
    assert ws is not None

    if body.routing_mode == "manual":
        if not body.selected_model_id:
            raise HTTPException(status_code=400, detail="selected_model_id is required in manual routing mode")
        static_models = get_static_model_map()
        if body.selected_model_id in static_models:
            from app.router_engine.free_policy import assert_model_is_verified_free
            try:
                assert_model_is_verified_free(static_models[body.selected_model_id])
            except FreePolicyViolationError as exc:
                raise HTTPException(status_code=403, detail=str(exc)) from exc
        elif not body.selected_model_id.startswith("ollama:") and not body.selected_model_id.endswith(":free"):
            raise HTTPException(
                status_code=403,
                detail="Manual model selection cannot bypass the strict free-only policy.",
            )

    run = AgentRun(
        user_id=caller.user_id,
        team_id=caller.team_id,
        workspace_id=ws.id,
        prompt=body.prompt.strip(),
        status="queued",
        routing_mode=body.routing_mode,
        approval_policy=body.approval_policy,
        selected_model_id=body.selected_model_id,
        max_iterations=body.max_iterations,
    )
    db.add(run)
    await db.flush()

    db.add(
        RunMessage(
            run_id=run.id,
            role="user",
            content=run.prompt,
        )
    )
    await db.commit()
    await db.refresh(run)

    # Launch Hermes orchestration in background when orchestrator is registered
    from app.services.run_orchestrator import schedule_hermes_run
    schedule_hermes_run(run.id)

    return _serialize_run(run)


@router.get("/{run_id}", response_model=RunOut)
async def get_run(
    run_id: str,
    caller: AuthenticatedCaller = Depends(require_caller),
    db: AsyncSession = Depends(get_db),
) -> RunOut:
    run = await db.scalar(
        select(AgentRun).where(AgentRun.id == run_id, AgentRun.user_id == caller.user_id)
    )
    if not run:
        raise HTTPException(status_code=404, detail="Run not found")
    return _serialize_run(run)


@router.get("/{run_id}/timeline")
async def get_run_timeline(
    run_id: str,
    caller: AuthenticatedCaller = Depends(require_caller),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    run = await db.scalar(
        select(AgentRun).where(AgentRun.id == run_id, AgentRun.user_id == caller.user_id)
    )
    if not run:
        raise HTTPException(status_code=404, detail="Run not found")

    messages = (
        await db.scalars(
            select(RunMessage)
            .where(RunMessage.run_id == run_id)
            .order_by(RunMessage.created_at.asc())
        )
    ).all()
    tools = (
        await db.scalars(
            select(ToolExecution)
            .where(ToolExecution.run_id == run_id)
            .order_by(ToolExecution.created_at.asc())
        )
    ).all()
    approvals = (
        await db.scalars(
            select(ApprovalRequest)
            .where(ApprovalRequest.run_id == run_id)
            .order_by(ApprovalRequest.created_at.asc())
        )
    ).all()

    return {
        "run": _serialize_run(run),
        "messages": [
            {
                "id": m.id,
                "role": m.role,
                "content": m.content,
                "model_used": m.model_used,
                "provider_used": m.provider_used,
                "created_at": m.created_at,
            }
            for m in messages
        ],
        "tools": [
            {
                "id": t.id,
                "step_id": t.step_id,
                "tool_name": t.tool_name,
                "arguments_json": t.arguments_json,
                "status": t.status,
                "output_json": t.output_json,
                "error_message": t.error_message,
                "duration_ms": t.duration_ms,
                "created_at": t.created_at,
                "completed_at": t.completed_at,
            }
            for t in tools
        ],
        "approvals": [
            {
                "id": a.id,
                "action_type": a.action_type,
                "title": a.title,
                "description": a.description,
                "risk_level": a.risk_level,
                "payload_json": a.payload_json,
                "status": a.status,
                "decision_note": a.decision_note,
                "created_at": a.created_at,
                "decided_at": a.decided_at,
            }
            for a in approvals
        ],
        "performance_spans": telemetry_store.get_run_timeline(run_id),
    }


@router.post("/{run_id}/pause", response_model=RunOut)
async def pause_run(
    run_id: str,
    caller: AuthenticatedCaller = Depends(require_caller),
    db: AsyncSession = Depends(get_db),
) -> RunOut:
    from app.services.run_orchestrator import publish_control_signal

    await authorize_mutation(caller, db)
    run = await db.scalar(
        select(AgentRun).where(AgentRun.id == run_id, AgentRun.user_id == caller.user_id)
    )
    if run and run.workspace_id:
        await authorize_mutation(caller, db, workspace_id=run.workspace_id, check_workspace_agent=True)
    if not run:
        raise HTTPException(status_code=404, detail="Run not found")
    ctrl = get_run_control(run_id)
    ctrl["paused"] = True
    ctrl["resume_event"].clear()
    await publish_control_signal(run_id, paused=True)
    if run.status in ("queued", "planning", "running"):
        run.status = "paused"
        await db.commit()
        await db.refresh(run)
    await event_bus.publish(f"ide:run:{run_id}", {"type": "run_status", "status": run.status})
    return _serialize_run(run)


@router.post("/{run_id}/resume", response_model=RunOut)
async def resume_run(
    run_id: str,
    caller: AuthenticatedCaller = Depends(require_caller),
    db: AsyncSession = Depends(get_db),
) -> RunOut:
    from app.services.run_orchestrator import publish_control_signal

    await authorize_mutation(caller, db)
    run = await db.scalar(
        select(AgentRun).where(AgentRun.id == run_id, AgentRun.user_id == caller.user_id)
    )
    if run and run.workspace_id:
        await authorize_mutation(caller, db, workspace_id=run.workspace_id, check_workspace_agent=True)
    if not run:
        raise HTTPException(status_code=404, detail="Run not found")
    ctrl = get_run_control(run_id)
    ctrl["paused"] = False
    ctrl["resume_event"].set()
    await publish_control_signal(run_id, paused=False)
    if run.status == "paused":
        run.status = "running"
        await db.commit()
        await db.refresh(run)
    await event_bus.publish(f"ide:run:{run_id}", {"type": "run_status", "status": run.status})
    return _serialize_run(run)


@router.post("/{run_id}/stop", response_model=RunOut)
async def stop_run(
    run_id: str,
    caller: AuthenticatedCaller = Depends(require_caller),
    db: AsyncSession = Depends(get_db),
) -> RunOut:
    from app.services.approval_service import approval_coordinator
    from app.services.run_orchestrator import publish_control_signal

    await authorize_mutation(caller, db)
    run = await db.scalar(
        select(AgentRun).where(AgentRun.id == run_id, AgentRun.user_id == caller.user_id)
    )
    if run and run.workspace_id:
        await authorize_mutation(caller, db, workspace_id=run.workspace_id, check_workspace_agent=True)
    if not run:
        raise HTTPException(status_code=404, detail="Run not found")
    ctrl = get_run_control(run_id)
    ctrl["stopped"] = True
    ctrl["paused"] = False
    ctrl["resume_event"].set()
    run.cancel_requested = True
    await publish_control_signal(run_id, paused=False, stopped=True)
    if run.status not in ("completed", "failed", "stopped"):
        run.status = "stopped"
        run.state_machine_state = "CANCELLED"
    await db.commit()
    await db.refresh(run)
    await approval_coordinator.cancel_pending_for_run(run_id, reason="Run stopped by user")
    await event_bus.publish(f"ide:run:{run_id}", {"type": "run_status", "status": run.status, "state_machine_state": run.state_machine_state})
    return _serialize_run(run)


@router.post("/{run_id}/messages")
async def post_followup_message(
    run_id: str,
    body: RunMessageIn,
    caller: AuthenticatedCaller = Depends(require_caller),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    from app.services.run_orchestrator import enqueue_followup_message

    await authorize_mutation(caller, db)
    run = await db.scalar(
        select(AgentRun).where(AgentRun.id == run_id, AgentRun.user_id == caller.user_id)
    )
    if run and run.workspace_id:
        await authorize_mutation(caller, db, workspace_id=run.workspace_id, check_workspace_agent=True)
    if not run:
        raise HTTPException(status_code=404, detail="Run not found")
    clean_text = body.content.strip()
    msg = RunMessage(run_id=run.id, role="user", content=clean_text)
    db.add(msg)
    await db.commit()
    await db.refresh(msg)

    await enqueue_followup_message(run.id, clean_text)

    await event_bus.publish(
        f"ide:run:{run_id}",
        {
            "type": "message",
            "message": {
                "id": msg.id,
                "role": msg.role,
                "content": msg.content,
                "created_at": msg.created_at.isoformat(),
            },
        },
    )
    return {"id": msg.id, "status": "accepted", "queued_for_agent": True}


@router.get("/{run_id}/checkpoints")
async def list_run_checkpoints(
    run_id: str,
    caller: AuthenticatedCaller = Depends(require_caller),
    db: AsyncSession = Depends(get_db),
) -> list[dict[str, Any]]:
    from app.models import TaskCheckpoint

    run = await db.scalar(
        select(AgentRun).where(AgentRun.id == run_id, AgentRun.user_id == caller.user_id)
    )
    if not run:
        raise HTTPException(status_code=404, detail="Run not found")
    rows = (
        await db.scalars(
            select(TaskCheckpoint)
            .where(TaskCheckpoint.run_id == run_id)
            .order_by(TaskCheckpoint.version.desc())
        )
    ).all()
    return [
        {
            "id": cp.id,
            "run_id": cp.run_id,
            "version": cp.version,
            "state_machine_state": cp.state_machine_state,
            "plan_version": cp.plan_version,
            "current_agent": cp.current_agent,
            "subtask_states": cp.subtask_states_json,
            "execution_state": cp.execution_state_json,
            "created_at": cp.created_at,
        }
        for cp in rows
    ]


@router.post("/{run_id}/resume-checkpoint", response_model=RunOut)
async def resume_run_from_checkpoint(
    run_id: str,
    caller: AuthenticatedCaller = Depends(require_caller),
    db: AsyncSession = Depends(get_db),
) -> RunOut:
    from app.services.run_orchestrator import publish_control_signal, schedule_hermes_run

    await authorize_mutation(caller, db)
    run = await db.scalar(
        select(AgentRun).where(AgentRun.id == run_id, AgentRun.user_id == caller.user_id)
    )
    if run and run.workspace_id:
        await authorize_mutation(caller, db, workspace_id=run.workspace_id, check_workspace_agent=True)
    if not run:
        raise HTTPException(status_code=404, detail="Run not found")
    if run.status in ("queued", "planning", "running"):
        raise HTTPException(status_code=409, detail="Run is already active")

    ctrl = get_run_control(run_id)
    ctrl["stopped"] = False
    ctrl["paused"] = False
    ctrl["resume_event"].set()
    await publish_control_signal(run_id, paused=False, stopped=False)
    run.cancel_requested = False
    run.status = "running"
    run.state_machine_state = "RETRYING"
    run.retry_count = (run.retry_count or 0) + 1
    run.error_message = None
    run.completed_at = None
    await db.commit()
    await db.refresh(run)

    schedule_hermes_run(run.id)
    return _serialize_run(run)
