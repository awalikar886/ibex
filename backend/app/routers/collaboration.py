from __future__ import annotations

from typing import Any
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.security import AuthenticatedCaller, require_caller
from app.db import get_db
from app.models import (
    AgentConflictRecord,
    AgentMessageRecord,
    AgentTeamRunRecord,
    IdeWorkspace,
)
from app.services.event_bus import event_bus
from app.services.tenancy import authorize_mutation
from hermes.agents.collaboration import (
    TEAM_WORKFLOWS,
    AgentProposal,
    WorkflowKind,
    build_team_workflow_dag,
    detect_agent_conflicts,
    resolve_conflict_by_evidence,
    select_team_for_task,
)
from hermes.agents.communication import AgentMessageBus
from hermes.agents.contracts import AGENT_PROFILES

router = APIRouter(prefix="/ide", tags=["collaboration"])


async def _get_owned_workspace(workspace_id: str, user_id: str, db: AsyncSession) -> IdeWorkspace:
    ws = await db.scalar(
        select(IdeWorkspace).where(
            IdeWorkspace.id == workspace_id,
            IdeWorkspace.user_id == user_id,
        )
    )
    if not ws:
        raise HTTPException(status_code=404, detail="Workspace not found")
    return ws


class TeamPlanIn(BaseModel):
    goal: str = Field(min_length=3, max_length=4000)
    task_type: str = Field(default="feature", max_length=80)
    workflow_kind: WorkflowKind | None = None
    complexity_score: float = Field(default=0.7, ge=0.0, le=1.0)
    target_files: list[str] = Field(default_factory=list)


class ProposalIn(BaseModel):
    agent_role: str = Field(min_length=1, max_length=64)
    proposal_id: str = Field(min_length=1, max_length=64)
    summary: str = Field(min_length=1, max_length=2000)
    target_files: list[str] = Field(default_factory=list)
    api_contracts: dict[str, Any] = Field(default_factory=dict)
    architecture_choice: str = Field(default="", max_length=240)
    tests_passed: bool = False
    security_rejected: bool = False
    security_reason: str = Field(default="", max_length=500)
    requirement_coverage: float = Field(default=1.0, ge=0.0, le=1.0)
    evidence: list[str] = Field(default_factory=list)


class ConflictResolveIn(BaseModel):
    team_run_id: str | None = None
    proposals: list[ProposalIn] = Field(min_length=2, max_length=10)


@router.get("/workspaces/{workspace_id}/collaboration/workflows")
async def list_collaboration_workflows(
    workspace_id: str,
    caller: AuthenticatedCaller = Depends(require_caller),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    await _get_owned_workspace(workspace_id, caller.user_id, db)
    return {
        "workflows": [wf.to_dict() for wf in TEAM_WORKFLOWS.values()],
        "specialists": [p.to_dict() for p in AGENT_PROFILES.values()],
    }


@router.post("/workspaces/{workspace_id}/collaboration/plan-team")
async def plan_collaboration_team(
    workspace_id: str,
    body: TeamPlanIn,
    caller: AuthenticatedCaller = Depends(require_caller),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    await authorize_mutation(caller, db, workspace_id=workspace_id)
    wf_kind, roles = select_team_for_task(
        task_type=body.task_type,
        complexity_score=body.complexity_score,
        target_files=body.target_files,
        workflow_override=body.workflow_kind,
    )
    dag = build_team_workflow_dag(
        wf_kind,
        body.goal,
        target_files=body.target_files,
        complexity_score=body.complexity_score,
    )
    dag["selected_roles"] = roles

    rec = AgentTeamRunRecord(
        workspace_id=workspace_id,
        user_id=caller.user_id,
        workflow_kind=dag["workflow_kind"],
        goal=body.goal,
        selected_roles_json=dag["selected_roles"],
        critical_path_json=dag["critical_path"],
        dag_nodes_json=dag["nodes"],
        status="planned",
    )
    db.add(rec)
    await db.flush()

    bus = AgentMessageBus(task_id=rec.id)
    for node in dag["nodes"]:
        msg = bus.send(
            sender="planner",
            receiver=node["agent_role"],
            message_type="task_assignment",
            payload={"step_id": node["id"], "title": node["title"], "target_files": node["target_files"]},
        )
        db.add(
            AgentMessageRecord(
                workspace_id=workspace_id,
                user_id=caller.user_id,
                task_id=rec.id,
                sender_role=msg.sender,
                receiver_role=msg.receiver,
                message_type=msg.message_type,
                status=msg.status,
                payload_json=msg.payload,
            )
        )

    await db.commit()
    await db.refresh(rec)
    await event_bus.publish(
        f"ide:workspace:{workspace_id}",
        {
            "type": "team_planned",
            "workspace_id": workspace_id,
            "team_run_id": rec.id,
            "workflow_kind": rec.workflow_kind,
            "selected_roles": rec.selected_roles_json,
        },
    )
    return {
        "team_run_id": rec.id,
        "workspace_id": workspace_id,
        **dag,
        "messages": bus.timeline(),
    }


@router.post("/workspaces/{workspace_id}/collaboration/resolve-conflict")
async def resolve_collaboration_conflict(
    workspace_id: str,
    body: ConflictResolveIn,
    caller: AuthenticatedCaller = Depends(require_caller),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    await authorize_mutation(caller, db, workspace_id=workspace_id)
    proposals = [
        AgentProposal(
            agent_role=p.agent_role,
            proposal_id=p.proposal_id,
            summary=p.summary,
            target_files=p.target_files,
            api_contracts=p.api_contracts,
            architecture_choice=p.architecture_choice,
            tests_passed=p.tests_passed,
            security_rejected=p.security_rejected,
            security_reason=p.security_reason,
            requirement_coverage=p.requirement_coverage,
            evidence=p.evidence,
        )
        for p in body.proposals
    ]
    conflicts = detect_agent_conflicts(proposals)
    bus = AgentMessageBus(task_id=body.team_run_id or "conflict-check")
    resolutions = []

    for c in conflicts:
        res = resolve_conflict_by_evidence(c, bus=bus)
        resolutions.append({"conflict": c.to_dict(), "resolution": res.to_dict()})
        db.add(
            AgentConflictRecord(
                workspace_id=workspace_id,
                user_id=caller.user_id,
                team_run_id=body.team_run_id,
                conflict_type=c.conflict_type,
                involved_agents_json=c.involved_agents,
                affected_files_json=c.affected_files,
                description=c.description,
                resolved=res.resolved,
                chosen_proposal_id=res.chosen_proposal_id,
                chosen_agent_role=res.chosen_agent_role,
                resolution_strategy=res.resolution_strategy,
                requires_approval=res.requires_approval,
                rationale=res.rationale,
            )
        )

    await db.commit()
    await event_bus.publish(
        f"ide:workspace:{workspace_id}",
        {
            "type": "conflict_evaluated",
            "workspace_id": workspace_id,
            "conflict_count": len(conflicts),
        },
    )
    return {
        "workspace_id": workspace_id,
        "conflict_count": len(conflicts),
        "resolutions": resolutions,
        "messages": bus.timeline(),
    }


@router.get("/workspaces/{workspace_id}/collaboration/history")
async def get_collaboration_history(
    workspace_id: str,
    caller: AuthenticatedCaller = Depends(require_caller),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    await _get_owned_workspace(workspace_id, caller.user_id, db)
    teams = (
        await db.scalars(
            select(AgentTeamRunRecord)
            .where(AgentTeamRunRecord.workspace_id == workspace_id, AgentTeamRunRecord.user_id == caller.user_id)
            .order_by(AgentTeamRunRecord.created_at.desc())
            .limit(20)
        )
    ).all()
    conflicts = (
        await db.scalars(
            select(AgentConflictRecord)
            .where(AgentConflictRecord.workspace_id == workspace_id, AgentConflictRecord.user_id == caller.user_id)
            .order_by(AgentConflictRecord.created_at.desc())
            .limit(20)
        )
    ).all()
    return {
        "workspace_id": workspace_id,
        "team_runs": [
            {
                "id": t.id,
                "workflow_kind": t.workflow_kind,
                "goal": t.goal,
                "selected_roles": t.selected_roles_json or [],
                "critical_path": t.critical_path_json or [],
                "status": t.status,
                "created_at": t.created_at,
            }
            for t in teams
        ],
        "conflicts": [
            {
                "id": c.id,
                "conflict_type": c.conflict_type,
                "involved_agents": c.involved_agents_json or [],
                "affected_files": c.affected_files_json or [],
                "description": c.description,
                "resolved": c.resolved,
                "chosen_proposal_id": c.chosen_proposal_id,
                "chosen_agent_role": c.chosen_agent_role,
                "resolution_strategy": c.resolution_strategy,
                "requires_approval": c.requires_approval,
                "rationale": c.rationale,
                "created_at": c.created_at,
            }
            for c in conflicts
        ],
    }
