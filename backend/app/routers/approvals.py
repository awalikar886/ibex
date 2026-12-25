from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.security import AuthenticatedCaller, require_caller
from app.db import get_db
from app.models import ApprovalRequest
from app.schemas.ide import ApprovalDecisionIn, ApprovalOut
from app.services.approval_service import approval_coordinator, list_pending_approvals

router = APIRouter(prefix="/ide/approvals", tags=["approvals"])


def _serialize(a: ApprovalRequest) -> ApprovalOut:
    return ApprovalOut(
        id=a.id,
        run_id=a.run_id,
        action_type=a.action_type,
        title=a.title,
        description=a.description,
        risk_level=a.risk_level,
        payload_json=a.payload_json or {},
        status=a.status,
        decision_note=a.decision_note,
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
    row = await db.scalar(
        select(ApprovalRequest).where(
            ApprovalRequest.id == approval_id,
            ApprovalRequest.user_id == caller.user_id,
        )
    )
    if not row:
        raise HTTPException(status_code=404, detail="Approval request not found")
    if row.status != "pending":
        raise HTTPException(status_code=409, detail=f"Approval is already {row.status}")

    updated = await approval_coordinator.resolve(
        db, row, body.decision, caller.user_id, body.note
    )
    return _serialize(updated)
