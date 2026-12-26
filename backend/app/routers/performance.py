from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.security import AuthenticatedCaller, require_caller
from app.db import get_db
from app.models import AgentRun, ProviderHealthMetric, ToolExecution
from app.observability import metrics, redact_sensitive_text, trace_id_var
from app.services.tenancy import authorize_mutation
from app.telemetry import PerformanceSpan, telemetry_store

router = APIRouter(prefix="/ide/performance", tags=["performance"])

_BENCHMARK_DIR = Path(__file__).resolve().parents[2] / "benchmarks"


class FrontendBeaconIn(BaseModel):
    metric_name: str = Field(min_length=1, max_length=120)
    duration_ms: float = Field(ge=0.0, le=600_000.0)
    route: str = Field(default="/", max_length=200)
    run_id: str | None = Field(default=None, max_length=100)
    metadata: dict[str, Any] = Field(default_factory=dict)


def _sanitize_meta(raw: dict[str, Any]) -> dict[str, Any]:
    clean: dict[str, Any] = {}
    for k, v in list(raw.items())[:20]:
        lk = str(k).lower()
        if any(s in lk for s in ("secret", "password", "api_key", "token", "signature")):
            continue
        clean[str(k)] = redact_sensitive_text(v) if isinstance(v, str) else v
    return clean


def _load_json_if_exists(path: Path) -> dict[str, Any] | None:
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None


@router.get("/summary")
async def get_performance_summary(
    caller: AuthenticatedCaller = Depends(require_caller),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    summary = telemetry_store.summary()
    app_metrics = metrics.snapshot()

    health_rows = (
        await db.scalars(
            select(ProviderHealthMetric).where(ProviderHealthMetric.user_id == caller.user_id)
        )
    ).all()
    providers_health: list[dict[str, Any]] = []
    for h in health_rows:
        total = (h.success_count or 0) + (h.failure_count or 0)
        failure_rate = round((h.failure_count or 0) / total, 4) if total else 0.0
        providers_health.append(
            {
                "provider_id": h.provider_id,
                "model_id": h.model_id,
                "success_count": h.success_count or 0,
                "failure_count": h.failure_count or 0,
                "failure_rate": failure_rate,
                "rate_limit_count": h.rate_limit_count or 0,
                "latency_ema_ms": round(float(h.latency_ema_ms or 0.0), 2),
                "circuit_state": h.circuit_state,
                "last_error_class": h.last_error_class,
            }
        )

    recent_runs = (
        await db.scalars(
            select(AgentRun)
            .where(AgentRun.user_id == caller.user_id)
            .order_by(AgentRun.created_at.desc())
            .limit(20)
        )
    ).all()
    run_rows = []
    completed_durations: list[float] = []
    for r in recent_runs:
        dur_ms: float | None = None
        ref_start = r.started_at or r.created_at
        if ref_start and r.completed_at:
            dur_ms = round((r.completed_at - ref_start).total_seconds() * 1000.0, 2)
            completed_durations.append(dur_ms)
        run_rows.append(
            {
                "id": r.id,
                "prompt": r.prompt[:120],
                "status": r.status,
                "state_machine_state": getattr(r, "state_machine_state", "CREATED"),
                "active_model_id": r.active_model_id,
                "active_provider_id": r.active_provider_id,
                "iterations_used": r.iterations_used,
                "duration_ms": dur_ms,
                "created_at": r.created_at,
                "completed_at": r.completed_at,
            }
        )

    avg_task_ms = (
        round(sum(completed_durations) / len(completed_durations), 2)
        if completed_durations
        else 0.0
    )

    return {
        "telemetry": summary,
        "http_metrics": app_metrics,
        "task_completion_avg_ms": avg_task_ms,
        "provider_health": providers_health,
        "recent_runs": run_rows,
    }


@router.get("/runs/{run_id}")
async def get_run_performance(
    run_id: str,
    caller: AuthenticatedCaller = Depends(require_caller),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    run = await db.scalar(
        select(AgentRun).where(AgentRun.id == run_id, AgentRun.user_id == caller.user_id)
    )
    if not run:
        raise HTTPException(status_code=404, detail="Run not found")

    tool_rows = (
        await db.scalars(
            select(ToolExecution)
            .where(ToolExecution.run_id == run_id)
            .order_by(ToolExecution.created_at.asc())
        )
    ).all()
    spans = telemetry_store.get_run_timeline(run_id)
    stage_totals: dict[str, float] = {}
    for sp in spans:
        if sp.get("category") == "hermes_stage":
            stage_totals[sp["name"]] = round(float(sp.get("duration_ms") or 0.0), 2)

    ref_start = run.started_at or run.created_at
    total_ms = (
        round((run.completed_at - ref_start).total_seconds() * 1000.0, 2)
        if ref_start and run.completed_at
        else None
    )
    return {
        "run_id": run.id,
        "status": run.status,
        "state_machine_state": getattr(run, "state_machine_state", "CREATED"),
        "prompt": run.prompt[:200],
        "active_model_id": run.active_model_id,
        "total_duration_ms": total_ms,
        "stage_timings_ms": stage_totals,
        "spans": spans,
        "tools": [
            {
                "id": t.id,
                "tool_name": t.tool_name,
                "status": t.status,
                "duration_ms": t.duration_ms,
                "created_at": t.created_at,
                "completed_at": t.completed_at,
            }
            for t in tool_rows
        ],
    }


@router.get("/benchmarks")
async def get_benchmark_comparison(
    _caller: AuthenticatedCaller = Depends(require_caller),
) -> dict[str, Any]:
    baseline = _load_json_if_exists(_BENCHMARK_DIR / "results_baseline.json")
    optimized = _load_json_if_exists(_BENCHMARK_DIR / "results_optimized.json")
    comparisons: list[dict[str, Any]] = []

    if baseline and optimized:
        for group in ("rag_and_onboarding", "workflows"):
            b_group = baseline.get(group) or {}
            o_group = optimized.get(group) or {}
            for scenario, b_vals in b_group.items():
                o_vals = o_group.get(scenario)
                if not isinstance(b_vals, dict) or not isinstance(o_vals, dict):
                    continue
                b_avg = float(b_vals.get("avg_ms") or 0.0)
                o_avg = float(o_vals.get("avg_ms") or 0.0)
                delta_pct = round(((o_avg - b_avg) / b_avg) * 100.0, 2) if b_avg > 0 else 0.0
                comparisons.append(
                    {
                        "group": group,
                        "scenario": scenario,
                        "baseline_avg_ms": b_avg,
                        "optimized_avg_ms": o_avg,
                        "delta_percent": delta_pct,
                        "baseline_p95_ms": b_vals.get("p95_ms"),
                        "optimized_p95_ms": o_vals.get("p95_ms"),
                        "baseline_llm_calls": b_vals.get("llm_calls_per_task"),
                        "optimized_llm_calls": o_vals.get("llm_calls_per_task"),
                    }
                )

    return {
        "baseline": baseline,
        "optimized": optimized,
        "comparisons": comparisons,
    }


@router.post("/frontend-beacon")
async def record_frontend_beacon(
    body: FrontendBeaconIn,
    caller: AuthenticatedCaller = Depends(require_caller),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    await authorize_mutation(caller, db, workspace_id=None)
    telemetry_store.record_span(
        PerformanceSpan(
            category="frontend",
            name=body.metric_name,
            duration_ms=body.duration_ms,
            trace_id=trace_id_var.get("-"),
            run_id=body.run_id,
            metadata={
                "route": body.route,
                "user_id": caller.user_id,
                **_sanitize_meta(body.metadata),
            },
        )
    )
    return {"recorded": True}
