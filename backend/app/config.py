from __future__ import annotations

from functools import lru_cache
import os
import socket
import uuid
from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

_INSECURE_DEV_SECRETS = {
    "",
    "dev-shared-hmac-secret-change-in-production",
    "change-me-shared-hmac-secret-min-32-chars",
    "dev-hermes-internal-secret",
    "change-me-hermes-internal-secret",
    "secret",
    "changeme",
}


class ConfigurationSecurityError(RuntimeError):
    """Raised on startup when mandatory production configuration is unsafe or missing."""


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_env: str = "development"
    allow_insecure_dev_secrets: bool = False
    host: str = "0.0.0.0"
    port: int = 8000

    database_url: str = (
        "postgresql+asyncpg://hermes:hermes_dev_password@localhost:5432/hermes_ide"
    )
    database_pool_size: int = 10
    database_max_overflow: int = 20
    redis_url: str = "redis://localhost:6379/0"

    backend_auth_secret: str = "dev-shared-hmac-secret-change-in-production"
    jwt_issuer: str = "ibex-control-plane"
    jwt_audience: str = "ibex-api"
    jwt_ttl_seconds: int = 900
    provider_encryption_key: str = ""
    frontend_origin: str = "http://localhost:3107"
    cors_origins: str = ""
    public_ws_url: str = ""

    hermes_service_url: str = "http://localhost:8010"
    hermes_internal_secret: str = "dev-hermes-internal-secret"
    hermes_embedded: bool = True

    ollama_base_url: str = "http://localhost:11434"

    max_autonomous_fix_iterations: int = 3
    approval_timeout_seconds: int = 600
    run_timeout_seconds: int = 900
    run_lease_ttl_seconds: int = 60
    hmac_max_skew_seconds: int = 300
    ws_token_ttl_seconds: int = 120

    rate_limit_enabled: bool = True
    rate_limit_requests_per_minute: int = 180
    rate_limit_sensitive_per_minute: int = 40
    log_level: str = "INFO"

    worker_id: str = Field(
        default_factory=lambda: f"{socket.gethostname()}-{os.getpid()}-{uuid.uuid4().hex[:6]}"
    )

    @property
    def is_production(self) -> bool:
        return self.app_env.strip().lower() in {"production", "prod", "staging"}

    def parsed_cors_origins(self) -> list[str]:
        origins: list[str] = []
        raw_parts = [self.frontend_origin, *(self.cors_origins.split(",") if self.cors_origins else [])]
        for item in raw_parts:
            clean = item.strip().rstrip("/")
            if clean and clean not in origins:
                origins.append(clean)
        if not self.is_production:
            for dev_origin in ("http://localhost:3107", "http://127.0.0.1:3107"):
                if dev_origin not in origins:
                    origins.append(dev_origin)
        return origins

    def validate_runtime_security(self) -> None:
        """Fail closed when mandatory security configuration is unsafe or uses default secrets."""
        if not self.backend_auth_secret.strip():
            raise ConfigurationSecurityError("BACKEND_AUTH_SECRET must not be empty.")
        if self.is_production and self.allow_insecure_dev_secrets:
            raise ConfigurationSecurityError("ALLOW_INSECURE_DEV_SECRETS cannot be enabled in production.")

        allow_dev_defaults = (not self.is_production) and bool(self.allow_insecure_dev_secrets)
        secret = self.backend_auth_secret.strip()
        if not allow_dev_defaults and (secret.lower() in _INSECURE_DEV_SECRETS or len(secret) < 32):
            raise ConfigurationSecurityError(
                "BACKEND_AUTH_SECRET uses a default or weak secret. Configure a random secret (>=32 chars) "
                "or explicitly set ALLOW_INSECURE_DEV_SECRETS=true in non-production development."
            )

        if not allow_dev_defaults and not self.hermes_embedded:
            h_secret = self.hermes_internal_secret.strip()
            if h_secret.lower() in _INSECURE_DEV_SECRETS or len(h_secret) < 32:
                raise ConfigurationSecurityError(
                    "HERMES_INTERNAL_SECRET must be a non-default >=32 char secret when HERMES_EMBEDDED=false "
                    "(or set ALLOW_INSECURE_DEV_SECRETS=true in non-production development)."
                )

        db_lower = self.database_url.lower()
        if not allow_dev_defaults and "hermes_dev_password" in db_lower:
            raise ConfigurationSecurityError(
                "DATABASE_URL uses default password 'hermes_dev_password'. Configure a non-default password "
                "or explicitly set ALLOW_INSECURE_DEV_SECRETS=true in non-production development."
            )

        if not self.is_production:
            ws_cfg = self.public_ws_url.strip()
            if ws_cfg and not (ws_cfg.startswith("ws://") or ws_cfg.startswith("wss://")):
                raise ConfigurationSecurityError("PUBLIC_WS_URL must start with ws:// or wss:// when set.")
            return

        problems: list[str] = []
        ws_cfg = self.public_ws_url.strip()
        if ws_cfg and not (ws_cfg.startswith("ws://") or ws_cfg.startswith("wss://")):
            problems.append("PUBLIC_WS_URL must start with ws:// or wss:// when configured.")
        if secret.lower() in _INSECURE_DEV_SECRETS or len(secret) < 32:
            problems.append("BACKEND_AUTH_SECRET must be a random non-default secret of at least 32 chars in production.")

        if not self.provider_encryption_key.strip():
            problems.append("PROVIDER_ENCRYPTION_KEY (Fernet key) is mandatory in production.")

        if not self.hermes_embedded:
            h_secret = self.hermes_internal_secret.strip()
            if h_secret.lower() in _INSECURE_DEV_SECRETS or len(h_secret) < 32:
                problems.append("HERMES_INTERNAL_SECRET must be a non-default >=32 char secret in production.")

        if "hermes_dev_password" in db_lower:
            problems.append("DATABASE_URL uses default development password 'hermes_dev_password' in production.")
        if db_lower.startswith("sqlite"):
            problems.append("SQLite DATABASE_URL is not supported for production; configure PostgreSQL.")

        origins = self.parsed_cors_origins()
        if not origins or any(o == "*" for o in origins):
            problems.append("Explicit non-wildcard FRONTEND_ORIGIN / CORS_ORIGINS must be configured in production.")

        if problems:
            raise ConfigurationSecurityError("Production security validation failed: " + " | ".join(problems))


@lru_cache
def get_settings() -> Settings:
    return Settings()
