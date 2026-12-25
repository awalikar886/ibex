from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch
from fastapi import HTTPException
import pytest
from sqlalchemy import select

from app.auth.security import (
    AuthenticatedCaller,
    create_access_jwt,
    hash_password,
    verify_access_jwt,
    verify_password,
)
from app.config import ConfigurationSecurityError, Settings
from app.db import get_session_factory
from app.models import AgentRun, ApprovalRequest, SecurityAuditLog
from app.observability import redact_sensitive_text
from app.redis_client import get_redis
from app.services.approval_service import ApprovalCoordinator, compute_operation_hash
from app.services.run_orchestrator import _acquire_run_lock, _release_run_lock, recover_interrupted_runs
from tests.conftest import signed_headers


def test_module1_production_config_validation_and_jwt_and_passwords():
    # Default dev secrets must be rejected when app_env is production
    bad = Settings(app_env="production")
    with pytest.raises(ConfigurationSecurityError, match="BACKEND_AUTH_SECRET"):
        bad.validate_runtime_security()

    # Valid hardened production config passes
    from cryptography.fernet import Fernet

    good = Settings(
        app_env="production",
        backend_auth_secret="prod-super-strong-hmac-secret-at-least-32-chars-long",
        provider_encryption_key=Fernet.generate_key().decode("utf-8"),
        database_url="postgresql+asyncpg://ibex_user:Str0ngProdPass!@db.internal:5432/ibex",
        frontend_origin="https://ide.ibex.example.com",
        hermes_embedded=True,
    )
    good.validate_runtime_security()

    # JWT issue/verify and tampered/expired checks
    token, _exp = create_access_jwt(AuthenticatedCaller(user_id="jwt-user", team_id="team-9"))
    caller = verify_access_jwt(token)
    assert caller.user_id == "jwt-user"
    assert caller.team_id == "team-9"

    tampered = token[:-2] + ("aa" if not token.endswith("aa") else "bb")
    with pytest.raises(HTTPException):
        verify_access_jwt(tampered)

    expired, _ = create_access_jwt(AuthenticatedCaller(user_id="jwt-user"), ttl_seconds=-10)
    with pytest.raises(HTTPException):
        verify_access_jwt(expired)

    # Password PBKDF2 hashing & verification
    hashed = hash_password("StrongPass!123")
    assert verify_password("StrongPass!123", hashed) is True
    assert verify_password("WrongPass!123", hashed) is False


def test_module8_observability_health_metrics_and_rate_limiting(client):
    # Readiness check verifies DB & FakeRedis
    ready = client.get("/health/ready")
    assert ready.status_code == 200
    assert ready.json()["database"] is True
    assert ready.json()["redis"] is True

    # Trace ID & security headers
    h = client.get("/health", headers={"x-trace-id": "trace-abc-123"})
    assert h.status_code == 200
    assert h.headers.get("x-trace-id") == "trace-abc-123"
    assert h.headers.get("x-content-type-options") == "nosniff"
    assert h.headers.get("x-frame-options") == "DENY"

    # Standardized error envelope preserves `detail` and adds `error`
    err = client.get("/ide/runs/non-existent", headers=signed_headers("u-obs"))
    assert err.status_code == 404
    body = err.json()
    assert body["error"]["code"] == "HTTP_404"
    assert body["error"]["trace_id"]

    # Secret redaction filter strips tokens/keys
    masked = redact_sensitive_text("Bearer my.jwt.token gsk_abc1234567890xyz password=mysecret")
    assert "my.jwt.token" not in masked
    assert "gsk_abc1234567890xyz" not in masked
    assert "mysecret" not in masked

    # Rate limit enforcement triggers 429
    from app.config import get_settings
    settings = get_settings()
    orig_limit = settings.rate_limit_requests_per_minute
    try:
        settings.rate_limit_requests_per_minute = 2
        headers = signed_headers("u-rl-test")
        assert client.get("/ide/workspaces", headers=headers).status_code == 200
        assert client.get("/ide/workspaces", headers=headers).status_code == 200
        limited = client.get("/ide/workspaces", headers=headers)
        assert limited.status_code == 429
        assert limited.json()["error"]["code"] == "RATE_LIMIT_EXCEEDED"
    finally:
        settings.rate_limit_requests_per_minute = orig_limit

    metrics_resp = client.get("/metrics")
    assert metrics_resp.status_code == 200
    assert metrics_resp.json()["counters"]["http_requests_total"] >= 1


@pytest.mark.asyncio
async def test_module4_durable_locks_recovery_and_cancel(client, tmp_path: Path):
    headers = signed_headers("u-dur")
    ws = client.post("/ide/workspaces", headers=headers, json={"name": "DurWS", "root_path": str(tmp_path)}).json()

    with patch("app.services.run_orchestrator.schedule_hermes_run"):
        r1 = client.post("/ide/runs", headers=headers, json={"workspace_id": ws["id"], "prompt": "Test durability"}).json()
        r2 = client.post("/ide/runs", headers=headers, json={"workspace_id": ws["id"], "prompt": "Cancelled run"}).json()

    run_id = r1["id"]
    # Distributed lock allows worker-a and rejects competing worker-b
    assert await _acquire_run_lock(run_id, "worker-a", 60) is True
    assert await _acquire_run_lock(run_id, "worker-b", 60) is False
    await _release_run_lock(run_id, "worker-a")

    # Simulate stale interrupted run & cancel_requested run across restart
    factory = get_session_factory()
    past = datetime.now(timezone.utc) - timedelta(minutes=5)
    async with factory() as db:
        row1 = await db.get(AgentRun, run_id)
        row2 = await db.get(AgentRun, r2["id"])
        assert row1 and row2
        row1.status = "running"
        row1.worker_id = "dead-worker"
        row1.lease_expires_at = past
        row2.status = "running"
        row2.worker_id = "dead-worker"
        row2.lease_expires_at = past
        row2.cancel_requested = True
        await db.commit()

    with patch("app.services.run_orchestrator.schedule_hermes_run") as mock_sched:
        recovered = await recover_interrupted_runs()
        assert run_id in recovered
        assert r2["id"] not in recovered
        mock_sched.assert_called_once_with(run_id)

    async with factory() as db:
        row1_after = await db.get(AgentRun, run_id)
        row2_after = await db.get(AgentRun, r2["id"])
        assert row1_after.retry_count == 1
        assert row1_after.state_machine_state == "RETRYING"
        assert row2_after.status == "stopped"
        assert row2_after.state_machine_state == "CANCELLED"


@pytest.mark.asyncio
async def test_module5_approval_hash_binding_dedup_expiration_and_cancel(client, tmp_path: Path):
    headers = signed_headers("u-app")
    ws = client.post("/ide/workspaces", headers=headers, json={"name": "AppWS", "root_path": str(tmp_path)}).json()
    with patch("app.services.run_orchestrator.schedule_hermes_run"):
        run = client.post("/ide/runs", headers=headers, json={"workspace_id": ws["id"], "prompt": "Run with approval"}).json()

    h1 = compute_operation_hash(ws["id"], "run_command", {"command": "git status"})
    h2 = compute_operation_hash(ws["id"], "run_command", {"command": "rm -rf build"})
    assert h1 != h2

    # Insert approved approval for h1 and verify modified command (h2) is NOT authorized
    factory = get_session_factory()
    coord = ApprovalCoordinator()
    async with factory() as db:
        db.add(
            ApprovalRequest(
                run_id=run["id"],
                workspace_id=ws["id"],
                user_id="u-app",
                action_type="run_command",
                operation_hash=h1,
                title="Allow git status",
                description="safe",
                risk_level="low",
                payload_json={"command": "git status"},
                status="approved",
                expires_at=datetime.now(timezone.utc) + timedelta(minutes=10),
            )
        )
        # Also insert an overdue pending approval that should expire when queried
        db.add(
            ApprovalRequest(
                run_id=run["id"],
                workspace_id=ws["id"],
                user_id="u-app",
                action_type="run_command",
                operation_hash=h2,
                title="Expired op",
                description="old",
                risk_level="high",
                payload_json={"command": "rm -rf build"},
                status="pending",
                expires_at=datetime.now(timezone.utc) - timedelta(seconds=5),
            )
        )
        await db.commit()

    async with factory() as db:
        assert await coord.verify_operation_authorized(db, run_id=run["id"], workspace_id=ws["id"], action_type="run_command", arguments={"command": "git status"}) is True
        assert await coord.verify_operation_authorized(db, run_id=run["id"], workspace_id=ws["id"], action_type="run_command", arguments={"command": "rm -rf build"}) is False

    # Listing pending approvals automatically expires the overdue record
    pending = client.get(f"/ide/approvals?run_id={run['id']}", headers=headers)
    assert pending.status_code == 200
    assert pending.json() == []

    # Stopping the run cancels any fresh pending approval and logs audit event
    async with factory() as db:
        app_row = ApprovalRequest(
            run_id=run["id"],
            workspace_id=ws["id"],
            user_id="u-app",
            action_type="git_commit",
            operation_hash=compute_operation_hash(ws["id"], "git_commit", {"message": "test"}),
            title="Commit",
            description="Commit",
            risk_level="high",
            payload_json={"message": "test"},
            status="pending",
            expires_at=datetime.now(timezone.utc) + timedelta(minutes=5),
        )
        db.add(app_row)
        await db.commit()
        aid = app_row.id

    cancel_resp = client.post(f"/ide/approvals/{aid}/cancel", headers=headers)
    assert cancel_resp.status_code == 200
    assert cancel_resp.json()["status"] == "cancelled"

    async with factory() as db:
        audits = (
            await db.scalars(select(SecurityAuditLog).where(SecurityAuditLog.run_id == run["id"]))
        ).all()
        assert any(a.event_type == "approval_cancelled" for a in audits)


def test_alembic_upgrade_head_on_sqlite(tmp_path: Path):
    from alembic import command
    from alembic.config import Config
    from sqlalchemy import inspect, create_engine

    db_file = tmp_path / "alembic_check.db"
    sync_url = f"sqlite:///{db_file.as_posix()}"
    backend_root = Path(__file__).resolve().parents[1]

    cfg = Config(str(backend_root / "alembic.ini"))
    cfg.set_main_option("script_location", str(backend_root / "alembic"))
    from app.config import get_settings
    settings = get_settings()
    prev_url = settings.database_url
    try:
        settings.database_url = f"sqlite+aiosqlite:///{db_file.as_posix()}"
        command.upgrade(cfg, "head")
    finally:
        settings.database_url = prev_url

    eng = create_engine(sync_url)
    insp = inspect(eng)
    run_cols = {c["name"] for c in insp.get_columns("ide_agent_runs")}
    app_cols = {c["name"] for c in insp.get_columns("ide_approval_requests")}
    assert {"progress_percent", "worker_id", "lease_expires_at", "cancel_requested", "timeout_seconds"} <= run_cols
    assert {"workspace_id", "operation_hash", "expires_at"} <= app_cols
    eng.dispose()
