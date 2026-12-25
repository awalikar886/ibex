from __future__ import annotations

from pathlib import Path
from alembic import command
from alembic.config import Config as AlembicConfig

from app.services.tenancy import scoped_redis_key
from tests.conftest import signed_headers


def test_milestone91_alembic_0006_and_multitenant_isolation(client, tmp_path: Path):
    db_file = tmp_path / "alembic_m91.db"
    backend_dir = Path(__file__).resolve().parents[1]
    cfg = AlembicConfig(str(backend_dir / "alembic.ini"))
    cfg.set_main_option("script_location", str(backend_dir / "alembic"))
    cfg.set_main_option("sqlalchemy.url", f"sqlite:///{db_file.as_posix()}")
    command.upgrade(cfg, "head")

    assert scoped_redis_key("org-abc", "cache", "idx1") == "ibex:t:org-abc:cache:idx1"

    # Tenant A creates organization -> auto owner + Core team
    org_res = client.post(
        "/ide/organizations",
        headers=signed_headers("user-a"),
        json={"name": "Acme Corp", "region": "us-east"},
    )
    assert org_res.status_code == 200
    org = org_res.json()
    org_id = org["id"]
    assert org["my_role"] == "owner"

    # Tenant B (non-member) gets 404 on org endpoints (IDOR / enumeration defense)
    assert client.get(f"/ide/organizations/{org_id}", headers=signed_headers("user-b")).status_code == 404
    assert client.post(
        f"/ide/organizations/{org_id}/members",
        headers=signed_headers("user-b"),
        json={"user_id": "user-b", "role": "admin"},
    ).status_code == 404

    # Cannot grant 'owner' via member add
    assert client.post(
        f"/ide/organizations/{org_id}/members",
        headers=signed_headers("user-a"),
        json={"user_id": "user-b", "role": "owner"},
    ).status_code == 400

    # Add user-b as readonly, user-c as developer
    assert client.post(
        f"/ide/organizations/{org_id}/members",
        headers=signed_headers("user-a"),
        json={"user_id": "user-b", "role": "readonly"},
    ).status_code == 200
    assert client.post(
        f"/ide/organizations/{org_id}/members",
        headers=signed_headers("user-a"),
        json={"user_id": "user-c", "role": "developer"},
    ).status_code == 200

    # Privilege escalation guard: developer cannot add members (403)
    assert client.post(
        f"/ide/organizations/{org_id}/members",
        headers=signed_headers("user-c"),
        json={"user_id": "user-d", "role": "admin"},
    ).status_code == 403

    # Create team + team-scoped workspace
    t_res = client.post(
        f"/ide/organizations/{org_id}/teams",
        headers=signed_headers("user-a"),
        json={"name": "Platform Security"},
    )
    assert t_res.status_code == 200
    team_id = t_res.json()["id"]

    # readonly user-b cannot create org workspace (403)
    assert client.post(
        "/ide/workspaces",
        headers=signed_headers("user-b"),
        json={"name": "ro-attempt", "root_path": str(tmp_path), "organization_id": org_id},
    ).status_code == 403

    # owner creates team-scoped workspace
    ws_team = client.post(
        "/ide/workspaces",
        headers=signed_headers("user-a"),
        json={"name": "sec-ws", "root_path": str(tmp_path), "organization_id": org_id, "team_id": team_id},
    )
    assert ws_team.status_code == 200
    ws_team_id = ws_team.json()["id"]

    # user-c is org developer, NOT on Platform Security team -> blocked from team-scoped engineering access (404)
    assert client.get(
        f"/ide/workspaces/{ws_team_id}/engineering/dependencies",
        headers=signed_headers("user-c"),
    ).status_code == 404

    # Add user-c to team -> now authorized cleanly
    assert client.post(
        f"/ide/organizations/{org_id}/teams/{team_id}/members",
        headers=signed_headers("user-a"),
        json={"user_id": "user-c", "team_role": "member"},
    ).status_code == 200

    # Sole owner cannot be removed without transfer
    assert client.delete(
        f"/ide/organizations/{org_id}/members/user-a",
        headers=signed_headers("user-a"),
    ).status_code == 400

    # Personal single-user workspace works without org and migrates cleanly
    ws_personal = client.post(
        "/ide/workspaces",
        headers=signed_headers("user-a"),
        json={"name": "local-solo", "root_path": str(tmp_path)},
    )
    assert ws_personal.status_code == 200
    assert ws_personal.json()["organization_id"] is None

    mig = client.post(
        f"/ide/organizations/{org_id}/migrate-workspaces",
        headers=signed_headers("user-a"),
    )
    assert mig.status_code == 200
    assert mig.json()["migrated_workspaces"] == 1

    # Secure ownership transfer user-a -> user-c
    xfer = client.post(
        f"/ide/organizations/{org_id}/transfer-ownership",
        headers=signed_headers("user-a"),
        json={"target_user_id": "user-c"},
    )
    assert xfer.status_code == 200
    assert xfer.json()["new_owner_user_id"] == "user-c"
