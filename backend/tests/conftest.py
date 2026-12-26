from __future__ import annotations

import hashlib
import hmac
import sys
import time
from pathlib import Path

import fakeredis.aioredis
import pytest
from fastapi.testclient import TestClient

BACKEND_ROOT = Path(__file__).resolve().parents[1]
HERMES_ROOT = BACKEND_ROOT.parent / "hermes"
for p in (str(BACKEND_ROOT), str(HERMES_ROOT)):
    if p not in sys.path:
        sys.path.insert(0, p)

from app.config import get_settings  # noqa: E402
from app.db import init_db, reset_db_engine  # noqa: E402

_boot_settings = get_settings()
if len(_boot_settings.backend_auth_secret.strip()) < 32 or _boot_settings.backend_auth_secret.strip().lower() in {
    "dev-shared-hmac-secret-change-in-production",
    "change-me-shared-hmac-secret-min-32-chars",
}:
    _boot_settings.backend_auth_secret = "test-secret-key-for-hmac-32-chars"
if "hermes_dev_password" in _boot_settings.database_url.lower():
    _boot_settings.database_url = "sqlite+aiosqlite:///./test_boot.db"

from app.main import create_app  # noqa: E402
from app.redis_client import set_redis_client  # noqa: E402


@pytest.fixture
def client(tmp_path: Path):
    db_file = tmp_path / "test_ide.db"
    settings = get_settings()
    settings.backend_auth_secret = "test-secret-key-for-hmac-32-chars"
    settings.provider_encryption_key = ""
    reset_db_engine(f"sqlite+aiosqlite:///{db_file.as_posix()}")

    fake_redis = fakeredis.aioredis.FakeRedis(decode_responses=True)
    set_redis_client(fake_redis)

    app = create_app()
    with TestClient(app) as tc:
        try:
            yield tc
        finally:
            set_redis_client(None)
            reset_db_engine()


def signed_headers(user_id: str = "user-1", team_id: str | None = None) -> dict[str, str]:
    settings = get_settings()
    ts = str(int(time.time()))
    payload = f"{user_id}:{team_id}:{ts}" if team_id else f"{user_id}:{ts}"
    sig = hmac.new(
        settings.backend_auth_secret.encode("utf-8"),
        payload.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()
    headers = {
        "x-hermes-user-id": user_id,
        "x-hermes-ts": ts,
        "x-hermes-signature": sig,
    }
    if team_id:
        headers["x-hermes-team-id"] = team_id
    return headers
