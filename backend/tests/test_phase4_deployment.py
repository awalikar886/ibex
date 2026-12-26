from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest
from starlette.requests import Request

from app.config import ConfigurationSecurityError, Settings, get_settings
from app.routers import ide_auth


REPO_ROOT = Path(__file__).resolve().parents[2]


def test_phase4_public_ws_url_setting_and_validation() -> None:
    valid = Settings(
        app_env="production",
        backend_auth_secret="x" * 36,
        provider_encryption_key="y" * 44,
        database_url="postgresql+asyncpg://ibex:strongpass@postgres:5432/ibex",
        frontend_origin="https://ide.example.com",
        public_ws_url="wss://ws.example.com/",
    )
    valid.validate_runtime_security()

    invalid = Settings(
        app_env="development",
        allow_insecure_dev_secrets=True,
        public_ws_url="https://wrong-scheme.example.com",
    )
    with pytest.raises(ConfigurationSecurityError, match="PUBLIC_WS_URL"):
        invalid.validate_runtime_security()


@pytest.mark.asyncio
async def test_phase4_ws_token_uses_public_ws_url_or_falls_back(monkeypatch: pytest.MonkeyPatch) -> None:
    async def _noop_auth(*_args, **_kwargs):
        return None

    monkeypatch.setattr(ide_auth, "authorize_mutation", _noop_auth)
    caller = SimpleNamespace(user_id="user-1", team_id=None, organization_id=None)

    scope = {
        "type": "http",
        "method": "POST",
        "scheme": "http",
        "path": "/ide/ws-token",
        "headers": [(b"host", b"internal-backend:8000")],
    }
    req = Request(scope)

    monkeypatch.setattr(
        ide_auth,
        "get_settings",
        lambda: Settings(
            app_env="development",
            allow_insecure_dev_secrets=True,
            public_ws_url="wss://edge.ibex.dev/",
        ),
    )
    out = await ide_auth.issue_ws_token(request=req, caller=caller, db=None)  # type: ignore[arg-type]
    assert out.ws_base_url == "wss://edge.ibex.dev"

    monkeypatch.setattr(
        ide_auth,
        "get_settings",
        lambda: Settings(app_env="development", allow_insecure_dev_secrets=True, public_ws_url=""),
    )
    out_fallback = await ide_auth.issue_ws_token(request=req, caller=caller, db=None)  # type: ignore[arg-type]
    assert out_fallback.ws_base_url == "ws://internal-backend:8000"
    get_settings.cache_clear()


def test_phase4_postgres_better_auth_dockerfiles_compose_and_ci() -> None:
    schema = (REPO_ROOT / "frontend" / "prisma" / "schema.prisma").read_text(encoding="utf-8")
    assert 'provider = "postgresql"' in schema
    assert 'provider = "sqlite"' not in schema

    auth_ts = (REPO_ROOT / "frontend" / "src" / "lib" / "auth.ts").read_text(encoding="utf-8")
    assert 'provider: "postgresql"' in auth_ts
    assert 'provider: "sqlite"' not in auth_ts

    migrations = list((REPO_ROOT / "frontend" / "prisma" / "migrations").iterdir())
    migration_dirs = [p.name for p in migrations if p.is_dir()]
    assert migration_dirs == ["0001_init_better_auth"]
    sql = (REPO_ROOT / "frontend" / "prisma" / "migrations" / "0001_init_better_auth" / "migration.sql").read_text(
        encoding="utf-8"
    )
    assert 'CREATE TABLE "users"' in sql
    assert 'CREATE TABLE "session"' in sql
    assert 'CREATE TABLE "account"' in sql
    assert 'CREATE TABLE "verification"' in sql

    next_cfg = (REPO_ROOT / "frontend" / "next.config.ts").read_text(encoding="utf-8")
    assert '"standalone"' in next_cfg

    fe_dockerfile = (REPO_ROOT / "frontend" / "Dockerfile").read_text(encoding="utf-8")
    assert "CHANGELOG.md" not in fe_dockerfile
    assert "LICENSE" not in fe_dockerfile
    assert "server-request-timeout.cjs" not in fe_dockerfile
    assert "NEXT_PUBLIC_WS_URL" in fe_dockerfile
    assert "/api/health" in fe_dockerfile

    be_dockerfile = (REPO_ROOT / "backend" / "Dockerfile").read_text(encoding="utf-8")
    assert "alembic upgrade head" in be_dockerfile
    assert "uvicorn app.main:app" in be_dockerfile

    compose = (REPO_ROOT / "docker-compose.yml").read_text(encoding="utf-8")
    for svc in ("postgres:", "redis:", "backend:", "frontend-migrate:", "frontend:"):
        assert svc in compose
    assert "PUBLIC_WS_URL" in compose
    assert "NEXT_PUBLIC_WS_URL" in compose

    ci = (REPO_ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    assert "backend/Dockerfile" in ci
    assert "frontend/Dockerfile" in ci
    assert "file:./prisma/ci.db" not in ci
