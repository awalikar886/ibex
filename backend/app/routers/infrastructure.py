"""Phase 14 Distributed Infrastructure, Workload Scheduler, Task Queue, Cloud Environments & Cost Governance APIs."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.security import AuthenticatedCaller, require_caller
from app.db import get_db
from app.models import (
    CloudEnvironmentRecord,
    DistributedTaskRecord,
    DistributedWorkerRecord,
    PlatformEventRecord,
    ProviderHealthMetric,
    SecurityPolicyRecord,
    WorkspaceBudgetRecord,
)
from app.services.event_bus import event_bus
from app.services.tenancy import authorize_mutation, resolve_workspace_for_caller
from app.telemetry import telemetry_store
from hermes.distributed import (
    ALL_AGENT_POOLS,
    WorkerSnapshot,
    detect_workspace_sync_conflicts,
    make_idempotency_key,
    schedule_workload,
)
from hermes.security import evaluate_agent_operation

router = APIRouter(prefix="/ide", tags=["infrastructure"])


class WorkerRegisterIn(BaseModel):
    worker_name: str = Field(min_length=2, max_length=120)
    pool_role: str = Field(default="coding")
    execution_location: str = Field(default="local")
    capabilities: list[str] = Field(default_factory=list)
    cpu_pct: float = Field(default=15.0, ge=0.0, le=100.0)
    ram_mb: int = Field(default=4096, ge=256)
    gpu_available: bool = False
    max_concurrency: int = Field(default=2, ge=1, le=32)
    latency_ms: float = Field(default=12.0, ge=0.0)
    health_status: str = Field(default="healthy")


class ScheduleTaskIn(BaseModel):
    title: str = Field(min_length=2, max_length=240)
    pool_role: str = Field(default="coding")
    complexity_tier: str = Field(default="moderate")
    priority: int = Field(default=50, ge=1, le=100)
    requires_gpu: bool = False
    requires_local_fs: bool = False
    estimated_tokens: int = Field(default=4000, ge=0)
    price_per_million_usd: float = Field(default=0.0, ge=0.0)
    deadline_seconds: int | None = Field(default=None, ge=1)
    idempotency_key: str | None = Field(default=None, max_length=64)
    max_retries: int = Field(default=2, ge=0, le=5)


class CloudEnvCreateIn(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    runtime_image: str = Field(default="python:3.12-slim", max_length=120)
    cpu_cores: int = Field(default=2, ge=1, le=16)
    memory_mb: int = Field(default=2048, ge=512, le=32768)


class CloudEnvExecIn(BaseModel):
    command: str = Field(min_length=1, max_length=500)


class BudgetUpdateIn(BaseModel):
    monthly_limit_usd: float = Field(ge=0.0, le=100_000.0)
    hard_enforce: bool = True
    alert_threshold_pct: int = Field(default=80, ge=10, le=100)


class SyncCheckIn(BaseModel):
    local_manifest: dict[str, str]
    remote_manifest: dict[str, str]
    base_manifest: dict[str, str] | None = None


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


async def _emit_platform_event(
    db: AsyncSession,
    *,
    workspace_id: str,
    user_id: str,
    event_type: str,
    title: str,
    severity: str = "info",
    payload: dict[str, Any] | None = None,
) -> PlatformEventRecord:
    ev = PlatformEventRecord(
        workspace_id=workspace_id,
        user_id=user_id,
        event_type=event_type,
        schema_version="v1",
        severity=severity,
        read=False,
        title=title[:200],
        payload_json=payload or {},
    )
    db.add(ev)
    await event_bus.publish(
        f"ide:workspace:{workspace_id}",
        {"type": event_type, "schema_version": "v1", "title": title, "severity": severity, "payload": payload or {}},
    )
    return ev


async def _get_or_create_budget(db: AsyncSession, workspace_id: str) -> WorkspaceBudgetRecord:
    row = await db.scalar(select(WorkspaceBudgetRecord).where(WorkspaceBudgetRecord.workspace_id == workspace_id))
    if row:
        return row
    row = WorkspaceBudgetRecord(workspace_id=workspace_id, monthly_limit_usd=10.0, spent_usd=0.0, hard_enforce=True)
    db.add(row)
    await db.commit()
    await db.refresh(row)
    return row


@router.get("/workspaces/{workspace_id}/infra/overview")
async def get_infra_overview(
    workspace_id: str,
    caller: AuthenticatedCaller = Depends(require_caller),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    ws = await resolve_workspace_for_caller(workspace_id, caller, db)
    budget = await _get_or_create_budget(db, ws.id)
    workers = list(
        (await db.scalars(select(DistributedWorkerRecord).where(DistributedWorkerRecord.workspace_id == ws.id))).all()
    )
    tasks = list(
        (
            await db.scalars(
                select(DistributedTaskRecord)
                .where(DistributedTaskRecord.workspace_id == ws.id)
                .order_by(desc(DistributedTaskRecord.created_at))
                .limit(50)
            )
        ).all()
    )
    envs = list(
        (
            await db.scalars(
                select(CloudEnvironmentRecord)
                .where(CloudEnvironmentRecord.workspace_id == ws.id)
                .order_by(desc(CloudEnvironmentRecord.created_at))
                .limit(20)
            )
        ).all()
    )
    provider_health = list((await db.scalars(select(ProviderHealthMetric).limit(20))).all())
    events = list(
        (
            await db.scalars(
                select(PlatformEventRecord)
                .where(PlatformEventRecord.workspace_id == ws.id)
                .order_by(desc(PlatformEventRecord.created_at))
                .limit(25)
            )
        ).all()
    )

    queue_stats = {
        "queued": sum(1 for t in tasks if t.status == "queued"),
        "running": sum(1 for t in tasks if t.status == "running"),
        "completed": sum(1 for t in tasks if t.status == "completed"),
        "dlq": sum(1 for t in tasks if t.status == "dlq"),
        "cancelled": sum(1 for t in tasks if t.status == "cancelled"),
    }
    avg_cpu = round(sum(w.cpu_pct for w in workers) / len(workers), 1) if workers else 0.0
    total_ram = sum(w.ram_mb for w in workers)
    tel_summary = telemetry_store.summary()

    return {
        "workspace_id": ws.id,
        "available_pools": list(ALL_AGENT_POOLS),
        "workers": [
            {
                "id": w.id,
                "worker_name": w.worker_name,
                "pool_role": w.pool_role,
                "execution_location": w.execution_location,
                "capabilities": w.capabilities_json or [],
                "cpu_pct": w.cpu_pct,
                "ram_mb": w.ram_mb,
                "gpu_available": w.gpu_available,
                "active_tasks": w.active_tasks,
                "max_concurrency": w.max_concurrency,
                "latency_ms": w.latency_ms,
                "health_status": w.health_status,
            }
            for w in workers
        ],
        "queue_stats": queue_stats,
        "tasks": [
            {
                "id": t.id,
                "title": t.title,
                "pool_role": t.pool_role,
                "execution_target": t.execution_target,
                "priority": t.priority,
                "status": t.status,
                "attempts": t.attempts,
                "estimated_cost_usd": t.estimated_cost_usd,
                "scheduled_reason": t.scheduled_reason,
                "created_at": t.created_at.isoformat() if t.created_at else None,
            }
            for t in tasks
        ],
        "environments": [
            {
                "id": e.id,
                "name": e.name,
                "runtime_image": e.runtime_image,
                "cpu_cores": e.cpu_cores,
                "memory_mb": e.memory_mb,
                "status": e.status,
                "sandbox_profile": e.sandbox_profile,
                "logs": (e.logs_json or [])[-10:],
            }
            for e in envs
        ],
        "budget": {
            "monthly_limit_usd": budget.monthly_limit_usd,
            "spent_usd": round(budget.spent_usd, 6),
            "remaining_usd": round(max(0.0, budget.monthly_limit_usd - budget.spent_usd), 4),
            "hard_enforce": budget.hard_enforce,
            "alert_threshold_pct": budget.alert_threshold_pct,
        },
        "resources": {
            "worker_count": len(workers),
            "avg_cpu_pct": avg_cpu,
            "total_ram_mb": total_ram,
            "telemetry_summary": tel_summary,
        },
        "model_health": [
            {
                "model_id": m.model_id,
                "provider_id": m.provider_id,
                "avg_latency_ms": round(m.avg_latency_ms, 1),
                "success_count": m.success_count,
                "failure_count": m.failure_count,
                "cooldown_until": m.cooldown_until.isoformat() if m.cooldown_until else None,
            }
            for m in provider_health
        ],
        "events": [
            {
                "id": ev.id,
                "event_type": ev.event_type,
                "schema_version": ev.schema_version,
                "severity": ev.severity,
                "title": ev.title,
                "created_at": ev.created_at.isoformat() if ev.created_at else None,
            }
            for ev in events
        ],
    }


@router.post("/workspaces/{workspace_id}/infra/workers")
async def register_distributed_worker(
    workspace_id: str,
    body: WorkerRegisterIn,
    caller: AuthenticatedCaller = Depends(require_caller),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    ws = (await authorize_mutation(caller, db, workspace_id=workspace_id)).workspace
    assert ws is not None
    if body.pool_role not in ALL_AGENT_POOLS:
        raise HTTPException(status_code=400, detail=f"Invalid pool_role `{body.pool_role}`")
    row = await db.scalar(
        select(DistributedWorkerRecord).where(
            DistributedWorkerRecord.workspace_id == ws.id,
            DistributedWorkerRecord.worker_name == body.worker_name,
        )
    )
    if row:
        row.pool_role = body.pool_role
        row.execution_location = body.execution_location
        row.capabilities_json = body.capabilities or [body.pool_role]
        row.cpu_pct = body.cpu_pct
        row.ram_mb = body.ram_mb
        row.gpu_available = body.gpu_available
        row.max_concurrency = body.max_concurrency
        row.latency_ms = body.latency_ms
        row.health_status = body.health_status
        row.last_heartbeat_at = _utcnow()
    else:
        row = DistributedWorkerRecord(
            workspace_id=ws.id,
            worker_name=body.worker_name,
            pool_role=body.pool_role,
            execution_location=body.execution_location,
            capabilities_json=body.capabilities or [body.pool_role],
            cpu_pct=body.cpu_pct,
            ram_mb=body.ram_mb,
            gpu_available=body.gpu_available,
            max_concurrency=body.max_concurrency,
            latency_ms=body.latency_ms,
            health_status=body.health_status,
        )
        db.add(row)
    await _emit_platform_event(
        db,
        workspace_id=ws.id,
        user_id=caller.user_id,
        event_type="worker_registered",
        title=f"Worker `{body.worker_name}` ready in {body.pool_role} pool ({body.execution_location})",
    )
    await db.commit()
    await db.refresh(row)
    return {"id": row.id, "worker_name": row.worker_name, "pool_role": row.pool_role, "health_status": row.health_status}


@router.post("/workspaces/{workspace_id}/infra/schedule")
async def schedule_and_enqueue_task(
    workspace_id: str,
    body: ScheduleTaskIn,
    caller: AuthenticatedCaller = Depends(require_caller),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    ws = (await authorize_mutation(caller, db, workspace_id=workspace_id)).workspace
    assert ws is not None
    idem = body.idempotency_key or make_idempotency_key(ws.id, body.title, body.pool_role)

    existing = await db.scalar(
        select(DistributedTaskRecord).where(
            DistributedTaskRecord.workspace_id == ws.id,
            DistributedTaskRecord.idempotency_key == idem,
        )
    )
    if existing:
        return {
            "deduplicated": True,
            "task": {
                "id": existing.id,
                "status": existing.status,
                "execution_target": existing.execution_target,
                "scheduled_reason": existing.scheduled_reason,
            },
        }

    budget = await _get_or_create_budget(db, ws.id)
    workers_db = list(
        (await db.scalars(select(DistributedWorkerRecord).where(DistributedWorkerRecord.workspace_id == ws.id))).all()
    )
    snapshots = [
        WorkerSnapshot(
            worker_id=w.id,
            worker_name=w.worker_name,
            pool_role=w.pool_role,
            execution_location=w.execution_location if w.execution_location in ("local", "remote", "cloud") else "local",  # type: ignore[arg-type]
            capabilities=list(w.capabilities_json or []),
            cpu_pct=w.cpu_pct,
            ram_mb=w.ram_mb,
            gpu_available=w.gpu_available,
            active_tasks=w.active_tasks,
            max_concurrency=w.max_concurrency,
            latency_ms=w.latency_ms,
            health_status=w.health_status if w.health_status in ("healthy", "degraded", "offline") else "healthy",  # type: ignore[arg-type]
        )
        for w in workers_db
    ]
    decision = schedule_workload(
        pool_role=body.pool_role,
        complexity_tier=body.complexity_tier,
        priority=body.priority,
        requires_gpu=body.requires_gpu,
        requires_local_fs=body.requires_local_fs,
        estimated_tokens=body.estimated_tokens,
        price_per_million_usd=body.price_per_million_usd,
        deadline_seconds=body.deadline_seconds,
        workers=snapshots,
        monthly_limit_usd=budget.monthly_limit_usd,
        spent_usd=budget.spent_usd,
        hard_enforce_budget=budget.hard_enforce,
    )
    if not decision.allowed:
        await _emit_platform_event(
            db,
            workspace_id=ws.id,
            user_id=caller.user_id,
            event_type="budget_limit_blocked",
            severity="critical",
            title=str(decision.blocked_reason or "Task blocked by workspace cost budget"),
        )
        await db.commit()
        raise HTTPException(status_code=402, detail=decision.blocked_reason)

    task = DistributedTaskRecord(
        workspace_id=ws.id,
        user_id=caller.user_id,
        idempotency_key=idem,
        title=body.title,
        pool_role=body.pool_role,
        execution_target=decision.execution_target,
        assigned_worker_id=decision.selected_worker_id,
        priority=body.priority,
        status="queued",
        max_retries=body.max_retries,
        estimated_cost_usd=decision.estimated_cost_usd,
        scheduled_reason="; ".join(decision.reasons),
    )
    db.add(task)
    budget.spent_usd = float(budget.spent_usd) + float(decision.estimated_cost_usd)
    await _emit_platform_event(
        db,
        workspace_id=ws.id,
        user_id=caller.user_id,
        event_type="distributed_task_scheduled",
        title=f"Scheduled `{body.title}` -> {decision.execution_target}",
        payload=decision.to_dict(),
    )
    await db.commit()
    await db.refresh(task)
    return {
        "deduplicated": False,
        "decision": decision.to_dict(),
        "task": {
            "id": task.id,
            "idempotency_key": task.idempotency_key,
            "status": task.status,
            "execution_target": task.execution_target,
            "assigned_worker_id": task.assigned_worker_id,
            "scheduled_reason": task.scheduled_reason,
        },
    }


@router.post("/workspaces/{workspace_id}/infra/tasks/{task_id}/{action}")
async def mutate_distributed_task(
    workspace_id: str,
    task_id: str,
    action: str,
    caller: AuthenticatedCaller = Depends(require_caller),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    ws = (await authorize_mutation(caller, db, workspace_id=workspace_id)).workspace
    assert ws is not None
    row = await db.scalar(
        select(DistributedTaskRecord).where(
            DistributedTaskRecord.id == task_id,
            DistributedTaskRecord.workspace_id == ws.id,
        )
    )
    if not row:
        raise HTTPException(status_code=404, detail="Distributed task not found")

    if action == "cancel":
        row.status = "cancelled"
    elif action == "fail":
        row.attempts += 1
        row.status = "dlq" if row.attempts >= row.max_retries else "queued"
        row.error_message = "Simulated/reported worker execution failure"
    elif action == "retry":
        if row.status not in ("dlq", "failed"):
            raise HTTPException(status_code=400, detail="Only failed or DLQ tasks can be retried")
        row.status = "queued"
        row.attempts = 0
    elif action == "complete":
        row.status = "completed"
    else:
        raise HTTPException(status_code=400, detail=f"Unknown task action `{action}`")

    await db.commit()
    await db.refresh(row)
    return {"id": row.id, "status": row.status, "attempts": row.attempts}


@router.post("/workspaces/{workspace_id}/infra/environments")
async def provision_cloud_environment(
    workspace_id: str,
    body: CloudEnvCreateIn,
    caller: AuthenticatedCaller = Depends(require_caller),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    ws = (await authorize_mutation(caller, db, workspace_id=workspace_id)).workspace
    assert ws is not None
    policy = await db.scalar(select(SecurityPolicyRecord).where(SecurityPolicyRecord.workspace_id == ws.id))
    profile = policy.sandbox_profile if policy else "strict_sandbox"
    if profile == "isolated_audit":
        raise HTTPException(status_code=403, detail="Workspace policy `isolated_audit` blocks provisioning compute containers")

    env = CloudEnvironmentRecord(
        workspace_id=ws.id,
        user_id=caller.user_id,
        name=body.name,
        runtime_image=body.runtime_image,
        cpu_cores=body.cpu_cores,
        memory_mb=body.memory_mb,
        status="running",
        sandbox_profile=profile,
        logs_json=[f"[{_utcnow().isoformat()}] Provisioned isolated `{body.runtime_image}` workspace environment ({profile})"],
    )
    db.add(env)
    await _emit_platform_event(
        db,
        workspace_id=ws.id,
        user_id=caller.user_id,
        event_type="cloud_env_provisioned",
        title=f"Cloud environment `{body.name}` provisioned ({body.runtime_image})",
    )
    await db.commit()
    await db.refresh(env)
    return {"id": env.id, "name": env.name, "status": env.status, "sandbox_profile": env.sandbox_profile}


@router.post("/workspaces/{workspace_id}/infra/environments/{env_id}/{op}")
async def operate_cloud_environment(
    workspace_id: str,
    env_id: str,
    op: str,
    body: CloudEnvExecIn | None = None,
    caller: AuthenticatedCaller = Depends(require_caller),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    ws = (await authorize_mutation(caller, db, workspace_id=workspace_id)).workspace
    assert ws is not None
    env = await db.scalar(
        select(CloudEnvironmentRecord).where(
            CloudEnvironmentRecord.id == env_id,
            CloudEnvironmentRecord.workspace_id == ws.id,
        )
    )
    if not env:
        raise HTTPException(status_code=404, detail="Cloud environment not found")

    if op == "stop":
        env.status = "stopped"
        env.logs_json = [*(env.logs_json or []), f"[{_utcnow().isoformat()}] Stopped cleanly"]
        await db.commit()
        return {"id": env.id, "status": env.status}

    if op == "exec":
        if env.status != "running":
            raise HTTPException(status_code=400, detail="Environment is not running")
        cmd = body.command if body else ""
        is_test_cmd = cmd.strip().lower().startswith(("pytest", "vitest", "npm test", "pnpm test"))
        sec = evaluate_agent_operation(
            agent_role="devops_engineer" if is_test_cmd else "coder",
            tool_name="run_tests" if is_test_cmd else "run_command",
            arguments={"command": cmd},
            sandbox_profile=env.sandbox_profile if env.sandbox_profile in ("strict_sandbox", "standard_dev", "isolated_audit") else "strict_sandbox",  # type: ignore[arg-type]
        )
        if not sec.allowed:
            raise HTTPException(status_code=403, detail=sec.reason)
        env.logs_json = [*(env.logs_json or []), f"[{_utcnow().isoformat()}] authorized_exec({cmd}) -> accepted under {env.sandbox_profile}"]
        await db.commit()
        return {"id": env.id, "accepted": True, "policy_reason": sec.reason}

    raise HTTPException(status_code=400, detail=f"Unsupported environment op `{op}`")


@router.put("/workspaces/{workspace_id}/infra/budget")
async def update_workspace_budget(
    workspace_id: str,
    body: BudgetUpdateIn,
    caller: AuthenticatedCaller = Depends(require_caller),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    ws = (await authorize_mutation(caller, db, workspace_id=workspace_id)).workspace
    assert ws is not None
    budget = await _get_or_create_budget(db, ws.id)
    budget.monthly_limit_usd = body.monthly_limit_usd
    budget.hard_enforce = body.hard_enforce
    budget.alert_threshold_pct = body.alert_threshold_pct
    budget.updated_by = caller.user_id
    await db.commit()
    await db.refresh(budget)
    return {
        "workspace_id": ws.id,
        "monthly_limit_usd": budget.monthly_limit_usd,
        "spent_usd": budget.spent_usd,
        "hard_enforce": budget.hard_enforce,
    }


@router.post("/workspaces/{workspace_id}/infra/sync/check")
async def check_workspace_sync_conflicts(
    workspace_id: str,
    body: SyncCheckIn,
    caller: AuthenticatedCaller = Depends(require_caller),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    ws = (await authorize_mutation(caller, db, workspace_id=workspace_id)).workspace
    assert ws is not None
    result = detect_workspace_sync_conflicts(body.local_manifest, body.remote_manifest, body.base_manifest)
    return {"workspace_id": ws.id, **result}


@router.get("/workspaces/{workspace_id}/infra/events")
async def list_workspace_events(
    workspace_id: str,
    limit: int = Query(default=30, ge=1, le=100),
    caller: AuthenticatedCaller = Depends(require_caller),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    ws = await resolve_workspace_for_caller(workspace_id, caller, db)
    rows = list(
        (
            await db.scalars(
                select(PlatformEventRecord)
                .where(PlatformEventRecord.workspace_id == ws.id)
                .order_by(desc(PlatformEventRecord.created_at))
                .limit(limit)
            )
        ).all()
    )
    return {
        "events": [
            {
                "id": r.id,
                "event_type": r.event_type,
                "schema_version": r.schema_version,
                "severity": r.severity,
                "title": r.title,
                "payload": r.payload_json or {},
                "created_at": r.created_at.isoformat() if r.created_at else None,
            }
            for r in rows
        ]
    }
