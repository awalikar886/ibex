from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from typing import Any
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.db import get_session_factory
from app.models import AgentRun, ApprovalRequest
from app.services.event_bus import event_bus

DANGEROUS_TOOLS: dict[str, tuple[str, str]] = {
    "run_command": ("high", "Execute shell command"),
    "git_commit": ("high", "Create Git commit"),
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
    import re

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


class ApprovalCoordinator:
    def __init__(self) -> None:
        self._waiters: dict[str, asyncio.Event] = {}

    async def request_and_wait(
        self,
        *,
        run_id: str,
        user_id: str,
        tool_execution_id: str | None,
        action_type: str,
        title: str,
        description: str,
        risk_level: str,
        payload_json: dict[str, Any],
    ) -> tuple[str, str | None]:
        settings = get_settings()
        factory = get_session_factory()
        async with factory() as db:
            approval = ApprovalRequest(
                run_id=run_id,
                user_id=user_id,
                tool_execution_id=tool_execution_id,
                action_type=action_type,
                title=title,
                description=description,
                risk_level=risk_level,
                payload_json=payload_json,
                status="pending",
            )
            db.add(approval)
            run = await db.get(AgentRun, run_id)
            if run and run.status not in ("stopped", "failed"):
                run.status = "waiting_approval"
            await db.commit()
            await db.refresh(approval)
            approval_id = approval.id

        waiter = asyncio.Event()
        self._waiters[approval_id] = waiter

        await event_bus.publish(
            f"ide:run:{run_id}",
            {
                "type": "approval_requested",
                "approval": {
                    "id": approval_id,
                    "run_id": run_id,
                    "action_type": action_type,
                    "title": title,
                    "description": description,
                    "risk_level": risk_level,
                    "payload_json": payload_json,
                    "status": "pending",
                },
            },
        )

        try:
            await asyncio.wait_for(waiter.wait(), timeout=settings.approval_timeout_seconds)
        except TimeoutError:
            async with factory() as db:
                row = await db.get(ApprovalRequest, approval_id)
                if row and row.status == "pending":
                    row.status = "expired"
                    row.decided_at = datetime.now(timezone.utc)
                    await db.commit()
            return "expired", "Approval timed out"
        finally:
            self._waiters.pop(approval_id, None)

        async with factory() as db:
            row = await db.get(ApprovalRequest, approval_id)
            if not row:
                return "rejected", "Approval record missing"
            return row.status, row.decision_note

    async def resolve(
        self,
        db: AsyncSession,
        approval: ApprovalRequest,
        decision: str,
        user_id: str,
        note: str | None = None,
    ) -> ApprovalRequest:
        approval.status = decision
        approval.decision_by = user_id
        approval.decision_note = note
        approval.decided_at = datetime.now(timezone.utc)

        run = await db.get(AgentRun, approval.run_id)
        if run and run.status == "waiting_approval":
            run.status = "running" if decision == "approved" else run.status

        await db.commit()
        await db.refresh(approval)

        await event_bus.publish(
            f"ide:run:{approval.run_id}",
            {
                "type": "approval_resolved",
                "approval_id": approval.id,
                "status": approval.status,
                "decision_note": approval.decision_note,
            },
        )
        waiter = self._waiters.get(approval.id)
        if waiter:
            waiter.set()
        return approval


approval_coordinator = ApprovalCoordinator()


async def list_pending_approvals(
    user_id: str,
    db: AsyncSession,
    run_id: str | None = None,
) -> list[ApprovalRequest]:
    stmt = select(ApprovalRequest).where(ApprovalRequest.user_id == user_id)
    if run_id:
        stmt = stmt.where(ApprovalRequest.run_id == run_id)
    stmt = stmt.order_by(ApprovalRequest.created_at.desc())
    return list((await db.scalars(stmt)).all())
