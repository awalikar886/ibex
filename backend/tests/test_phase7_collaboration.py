from __future__ import annotations

from pathlib import Path
from alembic import command
from alembic.config import Config as AlembicConfig
import pytest

from hermes.agents.collaboration import (
    TEAM_WORKFLOWS,
    AgentProposal,
    build_team_workflow_dag,
    detect_agent_conflicts,
    resolve_conflict_by_evidence,
    select_team_for_task,
)
from hermes.agents.communication import AgentMessageBus, validate_protocol_message
from hermes.agents.contracts import AGENT_PROFILES, is_tool_authorized_for_role
from hermes.brain.dag_scheduler import DAGNode, detect_dag_cycle
from tests.conftest import signed_headers


def test_milestone71_team_selection_contracts_and_acyclic_workflows():
    # Specialist least-privilege separation
    assert is_tool_authorized_for_role("requirements_engineer", "write_file") is False
    assert is_tool_authorized_for_role("database_engineer", "apply_patch") is True
    assert is_tool_authorized_for_role("product_manager", "git_commit") is False
    assert "devops_engineer" in AGENT_PROFILES

    # Low-complexity bug must NOT spawn full 9-agent team
    wf_low, roles_low = select_team_for_task(task_type="bug_fix", complexity_score=0.25, target_files=["app/auth.py"])
    assert wf_low == "bug_investigation"
    assert len(roles_low) == 3

    # High-complexity full-stack task spans domain specialists safely as acyclic DAG
    for wf_kind in TEAM_WORKFLOWS:
        dag = build_team_workflow_dag(
            wf_kind,
            "Implement billing webhooks and dashboard",
            target_files=["backend/app/models/billing.py", "backend/app/routers/billing.py", "frontend/src/app/billing/page.tsx"],
            complexity_score=0.85,
        )
        nodes = [
            DAGNode(
                id=n["id"],
                title=n["title"],
                description=n["description"],
                agent_role=n["agent_role"],
                depends_on=n["depends_on"],
                target_files=n["target_files"],
            )
            for n in dag["nodes"]
        ]
        assert detect_dag_cycle(nodes) is False
        assert dag["critical_path"]


def test_milestone71_structured_protocol_and_evidence_conflict_resolution():
    bus = AgentMessageBus(task_id="team-1")
    with pytest.raises(ValueError):
        validate_protocol_message("task_assignment", {})  # Missing required step_id

    m = bus.send(
        sender="planner",
        receiver="backend_engineer",
        message_type="task_assignment",
        payload={"step_id": "team-1-backend_engineer"},
        correlation_id="corr-71",
    )
    assert m.correlation_id == "corr-71"

    # Security veto MUST block even if multiple coder proposals pass tests (no majority-vote bypass)
    sec_conflict = detect_agent_conflicts(
        [
            AgentProposal(agent_role="backend_engineer", proposal_id="p1", summary="Fast SQL string format", target_files=["api.py"], tests_passed=True),
            AgentProposal(agent_role="coder", proposal_id="p2", summary="Same raw SQL query", target_files=["api.py"], tests_passed=True),
            AgentProposal(agent_role="security", proposal_id="p3", summary="SQL injection risk", target_files=["api.py"], security_rejected=True, security_reason="Unparameterized SQL"),
        ]
    )
    sec_blockers = [c for c in sec_conflict if c.conflict_type == "security_rejection"]
    assert sec_blockers
    res_sec = resolve_conflict_by_evidence(sec_blockers[0], bus=bus)
    assert res_sec.resolution_strategy == "security_policy_veto"
    assert res_sec.requires_approval is True

    # API contract mismatch resolves in favor of tested + evidence-backed proposal
    api_conflicts = detect_agent_conflicts(
        [
            AgentProposal(agent_role="frontend_engineer", proposal_id="fe-1", summary="Expects camelCase", api_contracts={"/api/orders": ["orderId"]}, tests_passed=False, requirement_coverage=0.7),
            AgentProposal(agent_role="backend_engineer", proposal_id="be-1", summary="Uses snake_case matching DB", api_contracts={"/api/orders": ["order_id"]}, tests_passed=True, requirement_coverage=1.0, evidence=["pytest order tests green"]),
        ]
    )
    assert len(api_conflicts) == 1 and api_conflicts[0].conflict_type == "contract_mismatch"
    res_api = resolve_conflict_by_evidence(api_conflicts[0], bus=bus)
    assert res_api.resolved is True
    assert res_api.chosen_proposal_id == "be-1"


def test_milestone71_alembic_0004_and_collaboration_api_routes(client, tmp_path: Path):
    db_file = tmp_path / "alembic_m71.db"
    backend_dir = Path(__file__).resolve().parents[1]
    cfg = AlembicConfig(str(backend_dir / "alembic.ini"))
    cfg.set_main_option("script_location", str(backend_dir / "alembic"))
    cfg.set_main_option("sqlalchemy.url", f"sqlite:///{db_file.as_posix()}")
    command.upgrade(cfg, "head")

    ws_res = client.post(
        "/ide/workspaces",
        headers=signed_headers("user-1"),
        json={"name": "m71-ws", "root_path": str(tmp_path)},
    )
    assert ws_res.status_code == 200
    ws_id = ws_res.json()["id"]

    # Ownership check
    assert client.get(f"/ide/workspaces/{ws_id}/collaboration/workflows", headers=signed_headers("user-2")).status_code == 404

    wf = client.get(f"/ide/workspaces/{ws_id}/collaboration/workflows", headers=signed_headers("user-1"))
    assert wf.status_code == 200
    assert len(wf.json()["workflows"]) == 5

    plan_res = client.post(
        f"/ide/workspaces/{ws_id}/collaboration/plan-team",
        headers=signed_headers("user-1"),
        json={
            "goal": "Build OAuth settings and tests",
            "task_type": "feature",
            "workflow_kind": "full_stack",
            "complexity_score": 0.85,
            "target_files": ["backend/app/routers/auth.py", "frontend/src/app/settings/page.tsx"],
        },
    )
    assert plan_res.status_code == 200
    team_run_id = plan_res.json()["team_run_id"]
    assert plan_res.json()["nodes"]
    assert plan_res.json()["messages"]

    conf_res = client.post(
        f"/ide/workspaces/{ws_id}/collaboration/resolve-conflict",
        headers=signed_headers("user-1"),
        json={
            "team_run_id": team_run_id,
            "proposals": [
                {
                    "agent_role": "frontend_engineer",
                    "proposal_id": "prop-fe",
                    "summary": "Edit shared config",
                    "target_files": ["shared.ts"],
                    "tests_passed": False,
                    "requirement_coverage": 0.6,
                },
                {
                    "agent_role": "backend_engineer",
                    "proposal_id": "prop-be",
                    "summary": "Edit shared config with schema check",
                    "target_files": ["shared.ts"],
                    "tests_passed": True,
                    "requirement_coverage": 1.0,
                    "evidence": ["schema test passed"],
                },
            ],
        },
    )
    assert conf_res.status_code == 200
    assert conf_res.json()["conflict_count"] == 1
    assert conf_res.json()["resolutions"][0]["resolution"]["chosen_proposal_id"] == "prop-be"

    hist = client.get(f"/ide/workspaces/{ws_id}/collaboration/history", headers=signed_headers("user-1"))
    assert hist.status_code == 200
    assert len(hist.json()["team_runs"]) == 1
    assert len(hist.json()["conflicts"]) == 1
