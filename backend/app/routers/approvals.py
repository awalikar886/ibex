from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.security import AuthenticatedCaller, require_caller
from app.db import get_db
from app.models import AgentRun, ApprovalRequest
from app.schemas.ide import ApprovalDecisionIn, ApprovalOut
from app.services.approval_service import approval_coordinator, list_pending_approvals
from app.services.tenancy import authorize_mutation

router = APIRouter(prefix="/ide/approvals", tags=["approvals"])


def _serialize(a: ApprovalRequest) -> ApprovalOut:
    return ApprovalOut(
        id=a.id,
        run_id=a.run_id,
        workspace_id=getattr(a, "workspace_id", None),
        action_type=a.action_type,
        operation_hash=getattr(a, "operation_hash", None),
        title=a.title,
        description=a.description,
        risk_level=a.risk_level,
        payload_json=a.payload_json or {},
        status=a.status,
        decision_note=a.decision_note,
        expires_at=getattr(a, "expires_at", None),
        decided_at=a.decided_at,
        created_at=a.created_at,
    )


@router.get("", response_model=list[ApprovalOut])
async def get_approvals(
    run_id: str | None = Query(default=None),
    caller: AuthenticatedCaller = Depends(require_caller),
    db: AsyncSession = Depends(get_db),
) -> list[ApprovalOut]:
    rows = await list_pending_approvals(caller.user_id, db, run_id=run_id)
    return [_serialize(r) for r in rows]


@router.post("/{approval_id}/decision", response_model=ApprovalOut)
async def decide_approval(
    approval_id: str,
    body: ApprovalDecisionIn,
    caller: AuthenticatedCaller = Depends(require_caller),
    db: AsyncSession = Depends(get_db),
) -> ApprovalOut:
    await authorize_mutation(caller, db)
    row = await db.scalar(
        select(ApprovalRequest).where(
            ApprovalRequest.id == approval_id,
            ApprovalRequest.user_id == caller.user_id,
        )
    )
    if row:
        run = await db.get(AgentRun, row.run_id) if row.run_id else None
        ws_id = run.workspace_id if run else getattr(row, "workspace_id", None)
        if ws_id:
            await authorize_mutation(caller, db, workspace_id=ws_id, check_workspace_agent=bool(row.run_id))
    if not row:
        raise HTTPException(status_code=404, detail="Approval request not found")
    if row.status != "pending":
        raise HTTPException(status_code=409, detail=f"Approval is already {row.status}")

    try:
        updated = await approval_coordinator.resolve(
            db, row, body.decision, caller.user_id, body.note
        )
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return _serialize(updated)


@router.post("/{approval_id}/cancel", response_model=ApprovalOut)
async def cancel_approval(
    approval_id: str,
    caller: AuthenticatedCaller = Depends(require_caller),
    db: AsyncSession = Depends(get_db),
) -> ApprovalOut:
    await authorize_mutation(caller, db)
    row = await db.scalar(
        select(ApprovalRequest).where(
            ApprovalRequest.id == approval_id,
            ApprovalRequest.user_id == caller.user_id,
        )
    )
    if row:
        run = await db.get(AgentRun, row.run_id) if row.run_id else None
        ws_id = run.workspace_id if run else getattr(row, "workspace_id", None)
        if ws_id:
            await authorize_mutation(caller, db, workspace_id=ws_id, check_workspace_agent=bool(row.run_id))
    if not row:
        raise HTTPException(status_code=404, detail="Approval request not found")
    if row.status != "pending":
        raise HTTPException(status_code=409, detail=f"Approval is already {row.status}")

    updated = await approval_coordinator.resolve(
        db, row, "cancelled", caller.user_id, "Cancelled by user"
    )
    return _serialize(updated)
