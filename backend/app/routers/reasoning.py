"""Phase 11 Milestone 11.1 structured reasoning & complexity classification routes."""

from __future__ import annotations

from pathlib import Path
from typing import Any
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.security import AuthenticatedCaller, require_caller
from app.db import get_db
from app.models import AgentRun, ReasoningSessionRecord
from app.services.tenancy import authorize_mutation, resolve_workspace_for_caller
from hermes.intelligence import HybridRetriever, get_or_update_cached_index, intelligence_cache
from hermes.reasoning import (
    build_reasoning_session,
    classify_reasoning_complexity,
    sanitize_reasoning_text,
)

router = APIRouter(prefix="/ide", tags=["reasoning"])


class ReasoningClassifyIn(BaseModel):
    prompt: str = Field(min_length=3, max_length=8000)
    target_files: list[str] = Field(default_factory=list, max_length=40)
    risk_signals: list[str] = Field(default_factory=list, max_length=20)
    include_workspace_context: bool = True


class ReasoningSessionIn(BaseModel):
    prompt: str = Field(min_length=3, max_length=8000)
    target_files: list[str] = Field(default_factory=list, max_length=40)
    assumptions: list[str] = Field(default_factory=list, max_length=20)
    missing_info: list[str] = Field(default_factory=list, max_length=20)
    conflicting_evidence: list[str] = Field(default_factory=list, max_length=20)
    risk_signals: list[str] = Field(default_factory=list, max_length=20)
    run_id: str | None = Field(default=None, max_length=36)
    include_workspace_context: bool = True


def _serialize_record(row: ReasoningSessionRecord) -> dict[str, Any]:
    return {
        "session_id": row.id,
        "workspace_id": row.workspace_id,
        "organization_id": row.organization_id,
        "user_id": row.user_id,
        "run_id": row.run_id,
        "prompt_summary": row.prompt_summary,
        "status": row.status,
        "classification": row.classification_json or {
            "tier": row.complexity_tier,
            "score": row.complexity_score,
            "task_type": row.task_type,
            "budget": row.budget_json or {},
            "requires_human_approval": row.requires_human_approval,
        },
        "artifact": row.artifact_json or {},
        "uncertainty_level": row.uncertainty_level,
        "evidence_coverage": row.evidence_coverage,
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
    }


def _load_workspace_intelligence(
    workspace_id: str,
    root_path: str,
    include_workspace_context: bool,
) -> tuple[Any, Any, Any, Any]:
    if not include_workspace_context:
        return None, None, None, None
    root = Path(root_path)
    if not root.exists() or not root.is_dir():
        return None, None, None, None
    idx, _ = get_or_update_cached_index(workspace_id, root)
    overview, _ = intelligence_cache.get_or_update_onboarding(workspace_id, root)
    kg = intelligence_cache.get_or_build_graph(workspace_id, root, index=idx, onboarding=overview)
    retriever = HybridRetriever(idx, knowledge_graph=kg)
    return idx, overview, kg, retriever


@router.post("/workspaces/{workspace_id}/reasoning/classify")
async def classify_workspace_task(
    workspace_id: str,
    body: ReasoningClassifyIn,
    caller: AuthenticatedCaller = Depends(require_caller),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    ws = (await authorize_mutation(caller, db, workspace_id=workspace_id)).workspace
    assert ws is not None
    idx, overview, kg, _ = _load_workspace_intelligence(ws.id, ws.root_path, body.include_workspace_context)
    classification = classify_reasoning_complexity(
        body.prompt,
        onboarding_overview=overview,
        target_files=body.target_files,
        index=idx,
        knowledge_graph=kg,
        explicit_risk_signals=body.risk_signals,
    )
    return {
        "workspace_id": ws.id,
        "classification": classification.to_dict(),
    }


@router.post("/workspaces/{workspace_id}/reasoning/sessions")
async def create_reasoning_session(
    workspace_id: str,
    body: ReasoningSessionIn,
    caller: AuthenticatedCaller = Depends(require_caller),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    ws = (await authorize_mutation(caller, db, workspace_id=workspace_id)).workspace
    assert ws is not None

    verified_run_id: str | None = None
    if body.run_id:
        run_row = await db.scalar(
            select(AgentRun).where(
                AgentRun.id == body.run_id,
                AgentRun.workspace_id == ws.id,
            )
        )
        if not run_row:
            raise HTTPException(status_code=404, detail="Referenced run not found in workspace")
        verified_run_id = run_row.id

    idx, overview, kg, retriever = _load_workspace_intelligence(
        ws.id, ws.root_path, body.include_workspace_context
    )
    session = build_reasoning_session(
        body.prompt,
        workspace_id=ws.id,
        task_id=verified_run_id,
        target_files=body.target_files,
        onboarding_overview=overview,
        index=idx,
        retriever=retriever,
        knowledge_graph=kg,
        explicit_assumptions=body.assumptions,
        explicit_missing_info=body.missing_info,
        conflicting_evidence=body.conflicting_evidence,
        explicit_risk_signals=body.risk_signals,
    )

    cls_dict = session.classification.to_dict()
    art_dict = session.artifact.to_dict()
    row = ReasoningSessionRecord(
        workspace_id=ws.id,
        organization_id=ws.organization_id,
        user_id=caller.user_id,
        run_id=verified_run_id,
        prompt_summary=sanitize_reasoning_text(session.prompt_summary, max_length=320),
        complexity_tier=session.classification.tier,
        complexity_score=float(session.classification.score),
        task_type=session.classification.task_type,
        status=session.status,
        requires_human_approval=session.classification.requires_human_approval,
        uncertainty_level=session.artifact.uncertainty.level,
        evidence_coverage=float(session.artifact.uncertainty.evidence_coverage),
        budget_json=cls_dict["budget"],
        classification_json=cls_dict,
        artifact_json=art_dict,
    )
    db.add(row)
    await db.commit()
    await db.refresh(row)
    return _serialize_record(row)


@router.get("/workspaces/{workspace_id}/reasoning/sessions")
async def list_reasoning_sessions(
    workspace_id: str,
    limit: int = Query(default=20, ge=1, le=50),
    caller: AuthenticatedCaller = Depends(require_caller),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    ws = await resolve_workspace_for_caller(workspace_id, caller, db)
    rows = list(
        (
            await db.scalars(
                select(ReasoningSessionRecord)
                .where(ReasoningSessionRecord.workspace_id == ws.id)
                .order_by(desc(ReasoningSessionRecord.created_at))
                .limit(limit)
            )
        ).all()
    )
    return {
        "workspace_id": ws.id,
        "sessions": [_serialize_record(r) for r in rows],
    }


@router.get("/workspaces/{workspace_id}/reasoning/sessions/{session_id}")
async def get_reasoning_session(
    workspace_id: str,
    session_id: str,
    caller: AuthenticatedCaller = Depends(require_caller),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    ws = await resolve_workspace_for_caller(workspace_id, caller, db)
    row = await db.scalar(
        select(ReasoningSessionRecord).where(
            ReasoningSessionRecord.id == session_id,
            ReasoningSessionRecord.workspace_id == ws.id,
        )
    )
    if not row:
        raise HTTPException(status_code=404, detail="Reasoning session not found")
    return _serialize_record(row)
