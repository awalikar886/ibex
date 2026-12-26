from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
import hashlib
import json
import re
from typing import Any
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.db import get_session_factory
from app.models import AgentRun, ApprovalRequest, SecurityAuditLog
from app.observability import log_event, metrics
from app.redis_client import get_redis
from app.services.event_bus import event_bus

DANGEROUS_TOOLS: dict[str, tuple[str, str]] = {
    "run_command": ("high", "Execute shell command"),
    "git_commit": ("high", "Create Git commit"),
    "delete_file": ("high", "Delete workspace file"),
    "write_file": ("medium", "Write or overwrite workspace file"),
    "apply_patch": ("medium", "Apply patch to workspace file"),
}

SHELL_SAFE_READONLY_PREFIXES = (
    "git status",
    "git diff",
    "git log",
    "pytest",
    "pnpm test",
    "pnpm typecheck",
    "pnpm lint",
    "npm test",
)

LEGAL_APPROVAL_TRANSITIONS: dict[str, set[str]] = {
    "requested": {"pending", "approved", "rejected", "expired", "cancelled"},
    "pending": {"approved", "rejected", "expired", "cancelled"},
    "approved": set(),
    "rejected": set(),
    "expired": set(),
    "cancelled": set(),
}


def compute_operation_hash(workspace_id: str | None, action_type: str, arguments: dict[str, Any]) -> str:
    """Computes deterministic SHA-256 binding an approval to the exact workspace, tool, and arguments."""
    canonical = json.dumps(
        {
            "workspace_id": workspace_id or "",
            "action_type": action_type,
            "arguments": arguments or {},
        },
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _as_utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt


def classify_tool_risk(
    tool_name: str,
    arguments: dict[str, Any],
    *,
    confirm_all: bool = False,
) -> tuple[bool, str, str]:
    """Returns (requires_approval, risk_level, title)."""
    try:
        from hermes.brain.algorithms import assess_operation_risk

        assessment = assess_operation_risk(tool_name, arguments)
        if assessment.blocked:
            raise PermissionError(assessment.block_reason or "Operation blocked by Fox security policy")
        title = "; ".join(assessment.reasons) or tool_name
        requires = assessment.requires_approval or (
            confirm_all and tool_name in ("write_file", "apply_patch", "delete_file", "run_command", "git_commit")
        )
        return requires, assessment.risk_level, title[:180]
    except ImportError:
        pass

    if tool_name in ("git_commit", "delete_file"):
        return True, "high", f"{tool_name} in workspace"
    if tool_name == "run_command":
        cmd = str(arguments.get("command") or "").strip().lower()
        is_chained = any(
            op in cmd
            for op in ("&&", "||", ";", "|", ">", "<", "`", "$(", "\n", "\r", "&", "rm ", "del ", "rmdir", "format", "git push", "git reset --hard")
        )
        if not confirm_all and not is_chained and any(re.match(rf"^{re.escape(prefix)}(?:\s|$)", cmd) for prefix in SHELL_SAFE_READONLY_PREFIXES):
            return False, "low", f"Run diagnostic command: {cmd[:60]}"
        return True, "high", f"Execute terminal command: {cmd[:80]}"
    if tool_name in ("write_file", "apply_patch"):
        path = str(arguments.get("path") or "")
        sensitive = any(
            marker in path.lower()
            for marker in (".env", "package.json", "pyproject.toml", "prisma/schema.prisma", ".github/")
        )
        if sensitive:
            return True, "high", f"Modify sensitive configuration file: {path}"
        return confirm_all, ("high" if confirm_all else "low"), f"Update file: {path}"
    return False, "low", tool_name


async def _audit_approval(
    db: AsyncSession,
    *,
    user_id: str,
    workspace_id: str | None,
    run_id: str,
    approval_id: str,
    event_type: str,
    risk_level: str,
    tool_name: str,
    op_hash: str,
    allowed: bool,
    reason: str | None = None,
) -> None:
    db.add(
        SecurityAuditLog(
            user_id=user_id,
            workspace_id=workspace_id,
            run_id=run_id,
            event_type=event_type,
            risk_level=risk_level,
            tool_name=tool_name,
            target=op_hash[:24],
            allowed=allowed,
            reason=(reason or "")[:480] or None,
            metadata_json={"approval_id": approval_id, "operation_hash": op_hash},
        )
    )


async def list_pending_approvals(
    user_id: str, db: AsyncSession, *, run_id: str | None = None
) -> list[ApprovalRequest]:
    now = datetime.now(timezone.utc)
    stmt = (
        select(ApprovalRequest)
        .where(
            ApprovalRequest.user_id == user_id,
            ApprovalRequest.status == "pending",
        )
        .order_by(ApprovalRequest.created_at.desc())
    )
    if run_id:
        stmt = stmt.where(ApprovalRequest.run_id == run_id)
    rows = list((await db.scalars(stmt)).all())
    active: list[ApprovalRequest] = []
    dirty = False
    for row in rows:
        exp = _as_utc(row.expires_at)
        if exp and exp <= now:
            row.status = "expired"
            row.decided_at = now
            row.decision_note = row.decision_note or "Approval expired"
            dirty = True
            metrics.inc("approvals_expired_total")
        else:
            active.append(row)
    if dirty:
        await db.commit()
    return active


class ApprovalCoordinator:
    def __init__(self) -> None:
        self._waiters: dict[str, asyncio.Event] = {}

    async def verify_operation_authorized(
        self,
        db: AsyncSession,
        *,
        run_id: str,
        workspace_id: str | None,
        action_type: str,
        arguments: dict[str, Any],
    ) -> bool:
        """Verifies an approved ApprovalRequest matches the exact operation_hash."""
        op_hash = compute_operation_hash(workspace_id, action_type, arguments)
        match = await db.scalar(
            select(ApprovalRequest).where(
                ApprovalRequest.run_id == run_id,
                ApprovalRequest.action_type == action_type,
                ApprovalRequest.operation_hash == op_hash,
                ApprovalRequest.status == "approved",
            )
        )
        return match is not None

    async def request_and_wait(
        self,
        *,
        run_id: str,
        user_id: str,
        workspace_id: str | None = None,
        tool_execution_id: str | None,
        action_type: str,
        title: str,
        description: str,
        risk_level: str,
        payload_json: dict[str, Any],
    ) -> tuple[str, str | None]:
        settings = get_settings()
        factory = get_session_factory()
        op_hash = compute_operation_hash(workspace_id, action_type, payload_json)
        now = datetime.now(timezone.utc)
        expires_at = now + timedelta(seconds=settings.approval_timeout_seconds)

        approval_id: str
        created_new = False
        async with factory() as db:
            # 1. Exact approved hash match (safe across checkpoint retries — NEVER matches different args)
            already_approved = await db.scalar(
                select(ApprovalRequest).where(
                    ApprovalRequest.run_id == run_id,
                    ApprovalRequest.user_id == user_id,
                    ApprovalRequest.action_type == action_type,
                    ApprovalRequest.operation_hash == op_hash,
                    ApprovalRequest.status == "approved",
                )
            )
            if already_approved:
                return "approved", already_approved.decision_note

            # 2. Prevent duplicate pending requests for the exact same operation
            existing_pending = await db.scalar(
                select(ApprovalRequest).where(
                    ApprovalRequest.run_id == run_id,
                    ApprovalRequest.user_id == user_id,
                    ApprovalRequest.action_type == action_type,
                    ApprovalRequest.operation_hash == op_hash,
                    ApprovalRequest.status == "pending",
                )
            )
            if existing_pending:
                exp = _as_utc(existing_pending.expires_at)
                if exp and exp <= now:
                    existing_pending.status = "expired"
                    existing_pending.decided_at = now
                    await db.commit()
                    existing_pending = None

            if existing_pending:
                approval_id = existing_pending.id
            else:
                approval = ApprovalRequest(
                    run_id=run_id,
                    workspace_id=workspace_id,
                    user_id=user_id,
                    tool_execution_id=tool_execution_id,
                    action_type=action_type,
                    operation_hash=op_hash,
                    title=title[:200],
                    description=description,
                    risk_level=risk_level,
                    payload_json=payload_json,
                    status="pending",
                    expires_at=expires_at,
                )
                db.add(approval)
                run = await db.get(AgentRun, run_id)
                if run and run.status not in ("stopped", "failed", "cancelled", "completed"):
                    run.status = "waiting_approval"
                await db.flush()
                await _audit_approval(
                    db,
                    user_id=user_id,
                    workspace_id=workspace_id,
                    run_id=run_id,
                    approval_id=approval.id,
                    event_type="approval_requested",
                    risk_level=risk_level,
                    tool_name=action_type,
                    op_hash=op_hash,
                    allowed=True,
                    reason=title,
                )
                await db.commit()
                await db.refresh(approval)
                approval_id = approval.id
                created_new = True
                metrics.inc("approvals_requested_total")

        waiter = self._waiters.setdefault(approval_id, asyncio.Event())

        if created_new:
            log_event(
                "info",
                "Approval requested",
                approval_id=approval_id,
                run_id=run_id,
                action_type=action_type,
                risk_level=risk_level,
            )
            await event_bus.publish(
                f"ide:run:{run_id}",
                {
                    "type": "approval_requested",
                    "approval": {
                        "id": approval_id,
                        "run_id": run_id,
                        "workspace_id": workspace_id,
                        "action_type": action_type,
                        "operation_hash": op_hash,
                        "title": title,
                        "description": description,
                        "risk_level": risk_level,
                        "payload_json": payload_json,
                        "status": "pending",
                        "expires_at": expires_at.isoformat(),
                    },
                },
            )

        # Wait across both in-process Event and Redis Pub/Sub (multi-worker safe!) + bounded poll
        pubsub = None
        redis_listener: asyncio.Task[None] | None = None
        try:
            try:
                redis = get_redis()
                pubsub = redis.pubsub()
                await pubsub.subscribe(f"ibex:approval:{approval_id}")

                async def _watch_pubsub() -> None:
                    assert pubsub is not None
                    async for msg in pubsub.listen():
                        if msg and msg.get("type") == "message":
                            waiter.set()
                            return

                redis_listener = asyncio.create_task(_watch_pubsub())
            except Exception:
                pubsub = None

            deadline = asyncio.get_running_loop().time() + settings.approval_timeout_seconds
            while True:
                remaining = deadline - asyncio.get_running_loop().time()
                if remaining <= 0:
                    raise TimeoutError()
                try:
                    await asyncio.wait_for(waiter.wait(), timeout=min(remaining, 2.0))
                    break
                except TimeoutError:
                    # Also poll DB state in case another worker updated it without Redis pubsub delivery
                    async with factory() as db:
                        row = await db.get(ApprovalRequest, approval_id)
                        if not row or row.status != "pending":
                            break
                        run_row = await db.get(AgentRun, run_id)
                        if run_row and (run_row.cancel_requested or run_row.status in ("stopped", "cancelled")):
                            row.status = "cancelled"
                            row.decided_at = datetime.now(timezone.utc)
                            row.decision_note = "Cancelled because parent run stopped"
                            await db.commit()
                            return "cancelled", row.decision_note
        except TimeoutError:
            async with factory() as db:
                row = await db.get(ApprovalRequest, approval_id)
                if row and row.status == "pending":
                    row.status = "expired"
                    row.decided_at = datetime.now(timezone.utc)
                    row.decision_note = "Approval timed out"
                    await _audit_approval(
                        db,
                        user_id=user_id,
                        workspace_id=workspace_id,
                        run_id=run_id,
                        approval_id=approval_id,
                        event_type="approval_expired",
                        risk_level=risk_level,
                        tool_name=action_type,
                        op_hash=op_hash,
                        allowed=False,
                        reason="Timed out waiting for user decision",
                    )
                    await db.commit()
                    metrics.inc("approvals_expired_total")
            return "expired", "Approval timed out"
        finally:
            if redis_listener and not redis_listener.done():
                redis_listener.cancel()
            if pubsub is not None:
                try:
                    await pubsub.unsubscribe(f"ibex:approval:{approval_id}")
                    await pubsub.close()
                except Exception:
                    pass
            self._waiters.pop(approval_id, None)

        async with factory() as db:
            row = await db.get(ApprovalRequest, approval_id)
            if not row:
                return "rejected", "Approval record missing"
            if row.status == "approved" and row.operation_hash and row.operation_hash != op_hash:
                return "rejected", "Approval operation hash mismatch"
            return row.status, row.decision_note

    async def resolve(
        self,
        db: AsyncSession,
        approval: ApprovalRequest,
        decision: str,
        user_id: str,
        note: str | None = None,
    ) -> ApprovalRequest:
        now = datetime.now(timezone.utc)
        exp = _as_utc(approval.expires_at)
        if decision == "approved" and exp and exp <= now:
            approval.status = "expired"
            approval.decision_by = user_id
            approval.decision_note = note or "Approval expired before confirmation"
            approval.decided_at = now
        else:
            allowed_next = LEGAL_APPROVAL_TRANSITIONS.get(approval.status, set())
            if decision not in allowed_next:
                raise ValueError(f"Illegal approval transition: {approval.status} -> {decision}")
            approval.status = decision
            approval.decision_by = user_id
            approval.decision_note = note
            approval.decided_at = now

        run = (await db.get(AgentRun, approval.run_id)) if approval.run_id else None
        if run and run.status == "waiting_approval":
            run.status = "running" if approval.status == "approved" else run.status

        await _audit_approval(
            db,
            user_id=user_id,
            workspace_id=approval.workspace_id,
            run_id=approval.run_id,
            approval_id=approval.id,
            event_type=f"approval_{approval.status}",
            risk_level=approval.risk_level,
            tool_name=approval.action_type,
            op_hash=approval.operation_hash or "",
            allowed=(approval.status == "approved"),
            reason=note,
        )
        await db.commit()
        await db.refresh(approval)
        metrics.inc(f"approvals_{approval.status}_total")
        log_event(
            "info",
            "Approval resolved",
            approval_id=approval.id,
            run_id=approval.run_id,
            status=approval.status,
        )

        await event_bus.publish(
            f"ide:run:{approval.run_id}",
            {
                "type": "approval_resolved",
                "approval_id": approval.id,
                "status": approval.status,
                "decision_note": approval.decision_note,
            },
        )
        try:
            redis = get_redis()
            await redis.publish(f"ibex:approval:{approval.id}", approval.status)
        except Exception:
            pass

        waiter = self._waiters.get(approval.id)
        if waiter:
            waiter.set()
        return approval

    async def cancel_pending_for_run(self, run_id: str, reason: str = "Run stopped or cancelled") -> int:
        factory = get_session_factory()
        now = datetime.now(timezone.utc)
        cancelled_ids: list[str] = []
        async with factory() as db:
            rows = (
                await db.scalars(
                    select(ApprovalRequest).where(
                        ApprovalRequest.run_id == run_id,
                        ApprovalRequest.status == "pending",
                    )
                )
            ).all()
            for row in rows:
                row.status = "cancelled"
                row.decided_at = now
                row.decision_note = reason
                cancelled_ids.append(row.id)
                await _audit_approval(
                    db,
                    user_id=row.user_id,
                    workspace_id=row.workspace_id,
                    run_id=run_id,
                    approval_id=row.id,
                    event_type="approval_cancelled",
                    risk_level=row.risk_level,
                    tool_name=row.action_type,
                    op_hash=row.operation_hash or "",
                    allowed=False,
                    reason=reason,
                )
            if cancelled_ids:
                await db.commit()

        for aid in cancelled_ids:
            waiter = self._waiters.get(aid)
            if waiter:
                waiter.set()
            try:
                redis = get_redis()
                await redis.publish(f"ibex:approval:{aid}", "cancelled")
            except Exception:
                pass
        return len(cancelled_ids)


approval_coordinator = ApprovalCoordinator()
