from __future__ import annotations

import ast
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, MagicMock

from fastapi.testclient import TestClient
import pytest

from app.auth.security import AuthenticatedCaller, create_access_jwt
from app.config import ConfigurationSecurityError, Settings
from app.main import app
from app.services.agent_gateway import ConnectedAgent, agent_gateway
from app.services.tenancy import ORG_ROLES, WRITE_CAPABLE_ROLES
from tests.conftest import signed_headers


def _org_headers(user_id: str, org_id: str, team_id: str | None = None) -> dict[str, str]:
    headers = signed_headers(user_id, team_id=team_id)
    headers["x-hermes-org-id"] = org_id
    return headers


def test_phase1_refuses_default_secrets_unless_explicit_dev_flag():
    # Non-production development must still reject default secrets unless explicitly enabled
    default_dev = Settings(app_env="development")
    with pytest.raises(ConfigurationSecurityError, match="BACKEND_AUTH_SECRET"):
        default_dev.validate_runtime_security()

    weak_db_dev = Settings(
        app_env="development",
        backend_auth_secret="strong-random-non-default-secret-32-chars",
        database_url="postgresql+asyncpg://hermes:hermes_dev_password@localhost:5432/hermes_ide",
    )
    with pytest.raises(ConfigurationSecurityError, match="hermes_dev_password"):
        weak_db_dev.validate_runtime_security()

    # Explicit opt-in allows local dev defaults
    explicit_dev = Settings(app_env="development", allow_insecure_dev_secrets=True)
    explicit_dev.validate_runtime_security()

    # Production MUST fail even if allow_insecure_dev_secrets is accidentally set true
    prod_bypass_attempt = Settings(app_env="production", allow_insecure_dev_secrets=True)
    with pytest.raises(ConfigurationSecurityError, match="ALLOW_INSECURE_DEV_SECRETS"):
        prod_bypass_attempt.validate_runtime_security()

    # JWT carries optional oid claim cleanly
    token, _ = create_access_jwt(AuthenticatedCaller(user_id="u1", team_id="t1", organization_id="org-1"))
    from app.auth.security import verify_access_jwt

    parsed = verify_access_jwt(token)
    assert parsed.user_id == "u1"
    assert parsed.team_id == "t1"
    assert parsed.organization_id == "org-1"


def test_phase1_every_mutating_router_function_uses_authorize_mutation():
    routers_dir = Path(__file__).resolve().parents[1] / "app" / "routers"
    mutating_methods = {"post", "put", "patch", "delete"}
    uncovered: list[str] = []

    for py_file in sorted(routers_dir.glob("*.py")):
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
        for node in tree.body:
            if not isinstance(node, ast.AsyncFunctionDef | ast.FunctionDef):
                continue
            is_mutating = False
            for dec in node.decorator_list:
                if (
                    isinstance(dec, ast.Call)
                    and isinstance(dec.func, ast.Attribute)
                    and dec.func.attr in mutating_methods
                ):
                    is_mutating = True
                    break
            if not is_mutating:
                continue

            calls_unified_auth = False
            for sub in ast.walk(node):
                if isinstance(sub, ast.Call):
                    fn_name = ""
                    if isinstance(sub.func, ast.Name):
                        fn_name = sub.func.id
                    elif isinstance(sub.func, ast.Attribute):
                        fn_name = sub.func.attr
                    if fn_name == "authorize_mutation":
                        calls_unified_auth = True
                        break
                    if fn_name == "resolve_workspace_and_agent" and any(
                        kw.arg == "require_write"
                        and isinstance(kw.value, ast.Constant)
                        and kw.value.value is True
                        for kw in sub.keywords
                    ):
                        calls_unified_auth = True
                        break
            if not calls_unified_auth:
                uncovered.append(f"{py_file.name}:{node.name}")

    assert uncovered == [], f"Mutating routes missing authorize_mutation: {uncovered}"


def test_phase1_add_org_member_protects_owner_and_remote_authorize_folder_removed(
    client: TestClient, tmp_path: Path
):
    owner_id = "org-owner-protect"
    org = client.post(
        "/ide/organizations",
        headers=signed_headers(owner_id),
        json={"name": "OwnerGuard Org", "region": "us-east"},
    )
    assert org.status_code == 200
    org_id = org.json()["id"]

    # Attempting to overwrite the existing owner's role via add_org_member must fail cleanly
    attempt = client.post(
        f"/ide/organizations/{org_id}/members",
        headers=signed_headers(owner_id),
        json={"user_id": owner_id, "role": "developer"},
    )
    assert attempt.status_code == 400
    org_state = client.get(f"/ide/organizations/{org_id}", headers=signed_headers(owner_id))
    assert org_state.status_code == 200
    assert org_state.json()["my_role"] == "owner"

    # Remote /{agent_id}/folders endpoint must not exist
    ag = client.post(
        "/ide/agents",
        headers=signed_headers(owner_id),
        json={"name": "OwnerLaptop", "authorized_folders": [str(tmp_path)]},
    ).json()
    remote_folder_res = client.post(
        f"/ide/agents/{ag['id']}/folders",
        headers=signed_headers(owner_id),
        json={"authorized_folders": [str(tmp_path)]},
    )
    assert remote_folder_res.status_code in (404, 405)


def test_phase1_every_role_against_every_mutating_route_and_agent_ownership(
    client: TestClient, tmp_path: Path, monkeypatch
):
    owner_id = "matrix-owner"
    repo_dir = tmp_path / "repo"
    repo_dir.mkdir()
    (repo_dir / "main.py").write_text("def hello():\n    return 'world'\n", encoding="utf-8")

    # 1. Create organization (owner_id becomes owner) + add one user per role across all ORG_ROLES
    org = client.post(
        "/ide/organizations",
        headers=signed_headers(owner_id),
        json={"name": "Matrix Org", "region": "us-east"},
    ).json()
    org_id = org["id"]

    team = client.post(
        f"/ide/organizations/{org_id}/teams",
        headers=signed_headers(owner_id),
        json={"name": "Eng Team"},
    ).json()
    team_id = team["id"]

    role_users: dict[str, str] = {"owner": owner_id}
    for role in sorted(ORG_ROLES):
        if role == "owner":
            continue
        uid = f"matrix-{role}"
        res = client.post(
            f"/ide/organizations/{org_id}/members",
            headers=signed_headers(owner_id),
            json={"user_id": uid, "role": role},
        )
        assert res.status_code == 200, res.text
        role_users[role] = uid

    # 2. Register an owned local agent + mock online connection on agent_gateway
    ag = client.post(
        "/ide/agents",
        headers=_org_headers(owner_id, org_id),
        json={"name": "OwnerBox", "authorized_folders": [str(repo_dir)]},
    ).json()
    owner_agent_id = ag["id"]

    ws = MagicMock()
    ws.send_text = AsyncMock()
    agent_gateway.register(
        ConnectedAgent(
            agent_id=owner_agent_id,
            user_id=owner_id,
            websocket=ws,
            authorized_folders=[str(repo_dir)],
            hostname="host",
            os_info="Windows",
        )
    )
    monkeypatch.setattr(
        agent_gateway,
        "call_tool",
        AsyncMock(return_value={"ok": True, "matches": [], "diff": "", "passed": True, "cancelled": True}),
    )

    try:
        # 3. Create workspace (no team gate so all org write roles can hit workspace routes)
        ws_res = client.post(
            "/ide/workspaces",
            headers=_org_headers(owner_id, org_id),
            json={
                "name": "MatrixWS",
                "root_path": str(repo_dir),
                "organization_id": org_id,
                "agent_id": owner_agent_id,
            },
        )
        assert ws_res.status_code == 200, ws_res.text
        ws_id = ws_res.json()["id"]

        # Create dummy workspace WITHOUT an agent for non-agent-owner role tests on agent routes
        ws_no_agent_res = client.post(
            "/ide/workspaces",
            headers=_org_headers(owner_id, org_id),
            json={"name": "NoAgentWS", "root_path": str(repo_dir), "organization_id": org_id},
        )
        # Note: find_user_agent attaches owner_agent_id if live, so pick non-agent routes carefully
        assert ws_no_agent_res.status_code == 200
        ws_del_id = ws_no_agent_res.json()["id"]

        # 4. Verify agent ownership check: developer (write-capable!) CANNOT use owner's agent!
        dev_headers = _org_headers(role_users["developer"], org_id)
        for method, path, payload in [
            ("POST", "/ide/workspaces", {"name": "Hijack", "root_path": str(repo_dir), "organization_id": org_id, "agent_id": owner_agent_id}),
            ("DELETE", f"/ide/agents/{owner_agent_id}", None),
            ("PUT", f"/ide/workspaces/{ws_id}/file", {"path": "main.py", "content": "x=1\n"}),
            ("POST", f"/ide/workspaces/{ws_id}/search", {"query": "hello"}),
            ("POST", f"/ide/workspaces/{ws_id}/git/rollback", {"paths": ["main.py"]}),
            ("POST", f"/ide/workspaces/{ws_id}/terminal/exec", {"command": "git status"}),
            ("POST", f"/ide/workspaces/{ws_id}/browser-test", {"url": "http://127.0.0.1:3107"}),
            ("POST", "/ide/runs", {"workspace_id": ws_id, "prompt": "check"}),
            ("DELETE", f"/ide/workspaces/{ws_id}", None),
        ]:
            resp = client.request(method, path, headers=dev_headers, json=payload)
            assert resp.status_code == 403, f"Expected 403 agent ownership block for developer on {method} {path}, got {resp.status_code}: {resp.text}"

        # 5. Discover ALL mutating routes in OpenAPI schema and map every single one
        schema = app.openapi()
        discovered_routes: set[tuple[str, str]] = set()
        for path, ops in schema["paths"].items():
            for m in ("post", "put", "patch", "delete"):
                if m in ops:
                    discovered_routes.add((m.upper(), path))

        # Route table: (METHOD, openapi_path) -> (concrete_path_fn, json_body_fn, allowed_roles)
        # allowed_roles reflects the exact role policy expected on that route when acting on org_id/ws_id
        def _empty_json() -> dict[str, Any]:
            return {}

        route_specs: dict[tuple[str, str], tuple[str, dict[str, Any] | None, frozenset[str]]] = {
            ("POST", "/ide/agents"): ("/ide/agents", {"name": "RoleAgent", "authorized_folders": []}, WRITE_CAPABLE_ROLES),
            ("POST", "/ide/agents/pick-folder"): ("/ide/agents/pick-folder", None, WRITE_CAPABLE_ROLES),
            ("DELETE", "/ide/agents/{agent_id}"): ("/ide/agents/nonexistent-agent", None, WRITE_CAPABLE_ROLES),
            ("POST", "/ide/approvals/{approval_id}/cancel"): ("/ide/approvals/nonexistent-app/cancel", None, WRITE_CAPABLE_ROLES),
            ("POST", "/ide/approvals/{approval_id}/decision"): ("/ide/approvals/nonexistent-app/decision", {"decision": "approved"}, WRITE_CAPABLE_ROLES),
            ("POST", "/ide/extensions/publish"): ("/ide/extensions/publish", {"visibility": "private", "manifest": {}}, WRITE_CAPABLE_ROLES),
            ("POST", "/ide/extensions/validate"): ("/ide/extensions/validate", {"manifest": {}}, WRITE_CAPABLE_ROLES),
            ("POST", "/ide/extensions/{extension_id}/install"): ("/ide/extensions/ext-1/install", {"workspace_id": ws_id}, WRITE_CAPABLE_ROLES),
            ("DELETE", "/ide/extensions/{extension_id}/install/{workspace_id}"): (f"/ide/extensions/ext-1/install/{ws_id}", None, WRITE_CAPABLE_ROLES),
            ("POST", "/ide/extensions/{extension_id}/toggle"): ("/ide/extensions/ext-1/toggle", {"workspace_id": ws_id, "enabled": True}, WRITE_CAPABLE_ROLES),
            ("POST", "/ide/mcp/servers"): ("/ide/mcp/servers", {"workspace_id": ws_id, "name": "probe", "transport": "http", "endpoint_or_command": "https://example.com/mcp", "allowed_tools": ["ping"]}, WRITE_CAPABLE_ROLES),
            ("DELETE", "/ide/mcp/servers/{server_id}"): ("/ide/mcp/servers/srv-nonexistent", None, WRITE_CAPABLE_ROLES),
            ("POST", "/ide/mcp/servers/{server_id}/call"): ("/ide/mcp/servers/srv-nonexistent/call", {"tool_name": "ping", "arguments": {}}, WRITE_CAPABLE_ROLES),
            ("POST", "/ide/mcp/servers/{server_id}/request-approval"): ("/ide/mcp/servers/srv-nonexistent/request-approval", {"tool_name": "ping", "arguments": {}}, WRITE_CAPABLE_ROLES),
            ("PATCH", "/ide/memory/{memory_id}"): ("/ide/memory/mem-nonexistent", {"content": "updated"}, WRITE_CAPABLE_ROLES),
            ("DELETE", "/ide/memory/{memory_id}"): ("/ide/memory/mem-nonexistent", None, WRITE_CAPABLE_ROLES),
            ("POST", "/ide/notifications/{notification_id}/read"): ("/ide/notifications/notif-nonexistent/read", None, WRITE_CAPABLE_ROLES),
            ("POST", "/ide/organizations"): ("/ide/organizations", {"name": "TempOrgCheck"}, WRITE_CAPABLE_ROLES),
            ("PATCH", "/ide/organizations/{org_id}"): (f"/ide/organizations/{org_id}", {"name": "Matrix Org"}, frozenset({"owner", "admin"})),
            ("DELETE", "/ide/organizations/{org_id}"): (f"/ide/organizations/{org_id}", None, frozenset({"owner"})),
            ("POST", "/ide/organizations/{org_id}/members"): (f"/ide/organizations/{org_id}/members", {"user_id": "probe-u", "role": "guest"}, frozenset({"owner", "admin"})),
            ("PATCH", "/ide/organizations/{org_id}/members/{member_user_id}"): (f"/ide/organizations/{org_id}/members/nonexistent-u", {"role": "guest"}, frozenset({"owner", "admin"})),
            ("DELETE", "/ide/organizations/{org_id}/members/{member_user_id}"): (f"/ide/organizations/{org_id}/members/nonexistent-u", None, frozenset({"owner", "admin"})),
            ("POST", "/ide/organizations/{org_id}/migrate-workspaces"): (f"/ide/organizations/{org_id}/migrate-workspaces", None, frozenset({"owner", "admin", "team_admin", "developer"})),
            ("POST", "/ide/organizations/{org_id}/teams"): (f"/ide/organizations/{org_id}/teams", {"name": "ProbeTeam"}, frozenset({"owner", "admin", "team_admin"})),
            ("POST", "/ide/organizations/{org_id}/teams/{team_id}/members"): (f"/ide/organizations/{org_id}/teams/{team_id}/members", {"user_id": "nonexistent-u"}, frozenset({"owner", "admin", "team_admin"})),
            ("POST", "/ide/organizations/{org_id}/transfer-ownership"): (f"/ide/organizations/{org_id}/transfer-ownership", {"target_user_id": "nonexistent-u"}, frozenset({"owner"})),
            ("POST", "/ide/patches/{patch_id}/apply"): ("/ide/patches/patch-nonexistent/apply", {}, WRITE_CAPABLE_ROLES),
            ("POST", "/ide/patches/{patch_id}/rollback"): ("/ide/patches/patch-nonexistent/rollback", None, WRITE_CAPABLE_ROLES),
            ("POST", "/ide/performance/frontend-beacon"): ("/ide/performance/frontend-beacon", {"metric_name": "lcp", "duration_ms": 12.0}, WRITE_CAPABLE_ROLES),
            ("PUT", "/ide/preferences"): ("/ide/preferences", {"preferred_language": "en"}, WRITE_CAPABLE_ROLES),
            ("PUT", "/ide/providers"): ("/ide/providers", {"provider_id": "ollama", "api_key": "", "verify": False}, WRITE_CAPABLE_ROLES),
            ("DELETE", "/ide/providers/{provider_id}"): ("/ide/providers/nonexistent", None, WRITE_CAPABLE_ROLES),
            ("POST", "/ide/runs"): ("/ide/runs", {"workspace_id": ws_id, "prompt": "hi"}, WRITE_CAPABLE_ROLES),
            ("POST", "/ide/runs/{run_id}/messages"): ("/ide/runs/run-nonexistent/messages", {"content": "hi"}, WRITE_CAPABLE_ROLES),
            ("POST", "/ide/runs/{run_id}/pause"): ("/ide/runs/run-nonexistent/pause", None, WRITE_CAPABLE_ROLES),
            ("POST", "/ide/runs/{run_id}/resume"): ("/ide/runs/run-nonexistent/resume", None, WRITE_CAPABLE_ROLES),
            ("POST", "/ide/runs/{run_id}/resume-checkpoint"): ("/ide/runs/run-nonexistent/resume-checkpoint", None, WRITE_CAPABLE_ROLES),
            ("POST", "/ide/runs/{run_id}/stop"): ("/ide/runs/run-nonexistent/stop", None, WRITE_CAPABLE_ROLES),
            ("POST", "/ide/security/mfa/setup"): ("/ide/security/mfa/setup", None, WRITE_CAPABLE_ROLES),
            ("POST", "/ide/security/mfa/verify"): ("/ide/security/mfa/verify", {"secret": "JBSWY3DPEHPK3PXP", "code": "000000"}, WRITE_CAPABLE_ROLES),
            ("POST", "/ide/security/sessions"): ("/ide/security/sessions", {"device_label": "test"}, WRITE_CAPABLE_ROLES),
            ("POST", "/ide/security/sessions/revoke"): ("/ide/security/sessions/revoke", {"session_id": "nonexistent"}, WRITE_CAPABLE_ROLES),
            ("POST", "/ide/workspaces"): ("/ide/workspaces", {"name": "MatrixCheck", "root_path": str(repo_dir), "organization_id": org_id}, WRITE_CAPABLE_ROLES),
            ("DELETE", "/ide/workspaces/{workspace_id}"): (f"/ide/workspaces/{ws_del_id}", None, WRITE_CAPABLE_ROLES),
            ("POST", "/ide/workspaces/{workspace_id}/browser-test"): (f"/ide/workspaces/{ws_id}/browser-test", {"url": "http://127.0.0.1:3107"}, WRITE_CAPABLE_ROLES),
            ("POST", "/ide/workspaces/{workspace_id}/collaboration/plan-team"): (f"/ide/workspaces/{ws_id}/collaboration/plan-team", {"goal": "implement auth module", "task_type": "feature", "complexity_score": 0.4}, WRITE_CAPABLE_ROLES),
            ("POST", "/ide/workspaces/{workspace_id}/collaboration/resolve-conflict"): (f"/ide/workspaces/{ws_id}/collaboration/resolve-conflict", {"proposals": [{"agent_role": "backend", "proposal_id": "p1", "summary": "Option A"}, {"agent_role": "frontend", "proposal_id": "p2", "summary": "Option B"}]}, WRITE_CAPABLE_ROLES),
            ("POST", "/ide/workspaces/{workspace_id}/context-package"): (f"/ide/workspaces/{ws_id}/context-package", {"user_request": "explain main"}, WRITE_CAPABLE_ROLES),
            ("POST", "/ide/workspaces/{workspace_id}/engineering/debate"): (f"/ide/workspaces/{ws_id}/engineering/debate", {"task_prompt": "Compare designs cleanly", "complexity_score": 0.4}, WRITE_CAPABLE_ROLES),
            ("POST", "/ide/workspaces/{workspace_id}/engineering/refactor-scan"): (f"/ide/workspaces/{ws_id}/engineering/refactor-scan", {}, WRITE_CAPABLE_ROLES),
            ("POST", "/ide/workspaces/{workspace_id}/engineering/regression-check"): (f"/ide/workspaces/{ws_id}/engineering/regression-check", {"target_files": ["main.py"]}, WRITE_CAPABLE_ROLES),
            ("POST", "/ide/workspaces/{workspace_id}/engineering/regression-compare"): (f"/ide/workspaces/{ws_id}/engineering/regression-compare", {"baseline_passed": [], "baseline_failed": [], "current_passed": [], "current_failed": []}, WRITE_CAPABLE_ROLES),
            ("POST", "/ide/workspaces/{workspace_id}/engineering/test-generate"): (f"/ide/workspaces/{ws_id}/engineering/test-generate", {"file_path": "main.py"}, WRITE_CAPABLE_ROLES),
            ("PUT", "/ide/workspaces/{workspace_id}/file"): (f"/ide/workspaces/{ws_id}/file", {"path": "main.py", "content": "pass\n"}, WRITE_CAPABLE_ROLES),
            ("POST", "/ide/workspaces/{workspace_id}/git/rollback"): (f"/ide/workspaces/{ws_id}/git/rollback", {"paths": ["main.py"]}, WRITE_CAPABLE_ROLES),
            ("POST", "/ide/workspaces/{workspace_id}/graph/impact"): (f"/ide/workspaces/{ws_id}/graph/impact", {"target_files": ["main.py"]}, WRITE_CAPABLE_ROLES),
            ("POST", "/ide/workspaces/{workspace_id}/index/sync"): (f"/ide/workspaces/{ws_id}/index/sync", {"force": False}, WRITE_CAPABLE_ROLES),
            ("PUT", "/ide/workspaces/{workspace_id}/infra/budget"): (f"/ide/workspaces/{ws_id}/infra/budget", {"monthly_limit_usd": 50.0}, WRITE_CAPABLE_ROLES),
            ("POST", "/ide/workspaces/{workspace_id}/infra/environments"): (f"/ide/workspaces/{ws_id}/infra/environments", {"name": "env1", "runtime_image": "python:3.12"}, WRITE_CAPABLE_ROLES),
            ("POST", "/ide/workspaces/{workspace_id}/infra/environments/{env_id}/{op}"): (f"/ide/workspaces/{ws_id}/infra/environments/env-nonexistent/stop", None, WRITE_CAPABLE_ROLES),
            ("POST", "/ide/workspaces/{workspace_id}/infra/schedule"): (f"/ide/workspaces/{ws_id}/infra/schedule", {"title": "lint", "pool_role": "coder"}, WRITE_CAPABLE_ROLES),
            ("POST", "/ide/workspaces/{workspace_id}/infra/sync/check"): (f"/ide/workspaces/{ws_id}/infra/sync/check", {"local_manifest": {}, "remote_manifest": {}, "base_manifest": {}}, WRITE_CAPABLE_ROLES),
            ("POST", "/ide/workspaces/{workspace_id}/infra/tasks/{task_id}/{action}"): (f"/ide/workspaces/{ws_id}/infra/tasks/task-nonexistent/cancel", None, WRITE_CAPABLE_ROLES),
            ("POST", "/ide/workspaces/{workspace_id}/infra/workers"): (f"/ide/workspaces/{ws_id}/infra/workers", {"worker_name": "w1", "pool_role": "coder"}, WRITE_CAPABLE_ROLES),
            ("POST", "/ide/workspaces/{workspace_id}/memory"): (f"/ide/workspaces/{ws_id}/memory", {"title": "rule", "content": "use types", "category": "decision"}, WRITE_CAPABLE_ROLES),
            ("POST", "/ide/workspaces/{workspace_id}/memory/consolidate"): (f"/ide/workspaces/{ws_id}/memory/consolidate", None, WRITE_CAPABLE_ROLES),
            ("POST", "/ide/workspaces/{workspace_id}/multimodal-analyze"): (f"/ide/workspaces/{ws_id}/multimodal-analyze", {"filename": "ui.png", "content_text": "button"}, WRITE_CAPABLE_ROLES),
            ("POST", "/ide/workspaces/{workspace_id}/patches"): (f"/ide/workspaces/{ws_id}/patches", {"title": "p1", "items": [{"path": "main.py", "proposed_content": "pass\n"}]}, WRITE_CAPABLE_ROLES),
            ("POST", "/ide/workspaces/{workspace_id}/planner/recompute"): (f"/ide/workspaces/{ws_id}/planner/recompute", {"steps": [{"id": "s1", "title": "Init", "depends_on": []}], "modified_step_id": "s1"}, WRITE_CAPABLE_ROLES),
            ("POST", "/ide/workspaces/{workspace_id}/reasoning/classify"): (f"/ide/workspaces/{ws_id}/reasoning/classify", {"prompt": "add auth"}, WRITE_CAPABLE_ROLES),
            ("POST", "/ide/workspaces/{workspace_id}/reasoning/sessions"): (f"/ide/workspaces/{ws_id}/reasoning/sessions", {"prompt": "add auth"}, WRITE_CAPABLE_ROLES),
            ("POST", "/ide/workspaces/{workspace_id}/research/papers/analyze"): (f"/ide/workspaces/{ws_id}/research/papers/analyze", {"title": "paper", "text_content": "abstract text"}, WRITE_CAPABLE_ROLES),
            ("POST", "/ide/workspaces/{workspace_id}/research/sources/verify-claim"): (f"/ide/workspaces/{ws_id}/research/sources/verify-claim", {"claim_text": "Algorithm is fast"}, WRITE_CAPABLE_ROLES),
            ("POST", "/ide/workspaces/{workspace_id}/research/tasks"): (f"/ide/workspaces/{ws_id}/research/tasks", {"query": "sort algo"}, WRITE_CAPABLE_ROLES),
            ("POST", "/ide/workspaces/{workspace_id}/search"): (f"/ide/workspaces/{ws_id}/search", {"query": "hello"}, WRITE_CAPABLE_ROLES),
            ("POST", "/ide/workspaces/{workspace_id}/search-hybrid"): (f"/ide/workspaces/{ws_id}/search-hybrid", {"query": "hello"}, WRITE_CAPABLE_ROLES),
            ("POST", "/ide/workspaces/{workspace_id}/security/dast"): (f"/ide/workspaces/{ws_id}/security/dast", {"target_url": "http://127.0.0.1:3107", "snapshot_response": {"status_code": 200, "headers": {}, "body": "ok"}}, WRITE_CAPABLE_ROLES),
            ("POST", "/ide/workspaces/{workspace_id}/security/findings/{finding_id}/remediate"): (f"/ide/workspaces/{ws_id}/security/findings/find-nonexistent/remediate", {"action": "mark_remediated"}, WRITE_CAPABLE_ROLES),
            ("POST", "/ide/workspaces/{workspace_id}/security/incidents"): (f"/ide/workspaces/{ws_id}/security/incidents", {"title": "sec alert", "severity": "low", "trigger_type": "manual"}, WRITE_CAPABLE_ROLES),
            ("PATCH", "/ide/workspaces/{workspace_id}/security/incidents/{incident_id}"): (f"/ide/workspaces/{ws_id}/security/incidents/inc-nonexistent", {"next_stage": "contained"}, WRITE_CAPABLE_ROLES),
            ("PUT", "/ide/workspaces/{workspace_id}/security/policy"): (f"/ide/workspaces/{ws_id}/security/policy", {"sandbox_profile": "strict_sandbox"}, WRITE_CAPABLE_ROLES),
            ("POST", "/ide/workspaces/{workspace_id}/security/prompt-check"): (f"/ide/workspaces/{ws_id}/security/prompt-check", {"text": "hello"}, WRITE_CAPABLE_ROLES),
            ("POST", "/ide/workspaces/{workspace_id}/security/scan"): (f"/ide/workspaces/{ws_id}/security/scan", {"include_supply_chain": False}, WRITE_CAPABLE_ROLES),
            ("POST", "/ide/workspaces/{workspace_id}/terminal/exec"): (f"/ide/workspaces/{ws_id}/terminal/exec", {"command": "git status"}, WRITE_CAPABLE_ROLES),
            ("POST", "/ide/workspaces/{workspace_id}/voice-command"): (f"/ide/workspaces/{ws_id}/voice-command", {"transcript": "open main.py"}, WRITE_CAPABLE_ROLES),
            ("POST", "/ide/ws-token"): ("/ide/ws-token", None, WRITE_CAPABLE_ROLES),
        }

        assert set(route_specs.keys()) == discovered_routes, (
            f"Matrix mismatch! missing={discovered_routes - set(route_specs.keys())}, extra={set(route_specs.keys()) - discovered_routes}"
        )

        # Agent-bound routes where non-owner write roles hit agent ownership 403 even with valid role
        owner_agent_routes = {
            ("PUT", "/ide/workspaces/{workspace_id}/file"),
            ("POST", "/ide/workspaces/{workspace_id}/search"),
            ("POST", "/ide/workspaces/{workspace_id}/git/rollback"),
            ("POST", "/ide/workspaces/{workspace_id}/terminal/exec"),
            ("POST", "/ide/workspaces/{workspace_id}/browser-test"),
            ("POST", "/ide/workspaces/{workspace_id}/patches"),
            ("POST", "/ide/runs"),
        }

        # Run DELETE /ide/organizations/{org_id} LAST or skip actual soft-delete during intermediate roles;
        # Since non-owners get 403 on DELETE /ide/organizations/{org_id}, run non-owners first and owner last!
        ordered_roles = [r for r in sorted(ORG_ROLES) if r != "owner"] + ["owner"]
        for role in ordered_roles:
            uid = role_users[role]
            headers = _org_headers(uid, org_id)
            for (method, template_path), (concrete_path, body, allowed_roles) in sorted(route_specs.items()):
                # Avoid side-effect of mutating org_id on DELETE org until owner's final turn,
                # and avoid creating/mutating actual teams/members that break subsequent roles
                req_path = concrete_path
                if (method, template_path) == ("POST", "/ide/organizations"):
                    # Keep org slug unique per role
                    req_body = {"name": f"TmpOrg-{role}"}
                elif (method, template_path) == ("POST", "/ide/organizations/{org_id}/teams"):
                    req_body = {"name": f"Team-{role}"}
                elif (method, template_path) == ("POST", "/ide/organizations/{org_id}/members"):
                    req_body = {"user_id": f"invited-{role}", "role": "guest"}
                else:
                    req_body = body

                resp = client.request(method, req_path, headers=headers, json=req_body)
                assert resp.status_code != 422, (
                    f"Schema validation error (422) on {method} {template_path} for `{role}`: {resp.text}"
                )

                if role not in allowed_roles:
                    assert resp.status_code == 403, (
                        f"Role `{role}` must be denied (403) on {method} {template_path}, got {resp.status_code}: {resp.text}"
                    )
                elif role != "owner" and (method, template_path) in owner_agent_routes:
                    assert resp.status_code == 403, (
                        f"Non-owner agent caller `{role}` expected 403 on {method} {template_path}, got {resp.status_code}"
                    )
                elif role != "owner" and (method, template_path) == ("DELETE", "/ide/workspaces/{workspace_id}"):
                    # ws_del_id was created by owner with find_user_agent -> owner's agent
                    assert resp.status_code in (200, 403)
                else:
                    # Authorized role passes auth check (may be 200 or 400/404/503 for nonexistent probe entity, NEVER 401/403 from role)
                    assert resp.status_code not in (401, 403, 500), (
                        f"Authorized role `{role}` failed auth/server on {method} {template_path}: {resp.status_code} {resp.text}"
                    )
    finally:
        agent_gateway.unregister(owner_agent_id)
