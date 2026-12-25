from functools import lru_cache
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_env: str = "development"
    host: str = "0.0.0.0"
    port: int = 8000

    database_url: str = (
        "postgresql+asyncpg://hermes:hermes_dev_password@localhost:5432/hermes_ide"
    )
    redis_url: str = "redis://localhost:6379/0"

    backend_auth_secret: str = "dev-shared-hmac-secret-change-in-production"
    provider_encryption_key: str = ""
    frontend_origin: str = "http://localhost:3107"

    hermes_service_url: str = "http://localhost:8010"
    hermes_internal_secret: str = "dev-hermes-internal-secret"
    hermes_embedded: bool = True

    ollama_base_url: str = "http://localhost:11434"

    max_autonomous_fix_iterations: int = 3
    approval_timeout_seconds: int = 600
    hmac_max_skew_seconds: int = 300
    ws_token_ttl_seconds: int = 120


@lru_cache
def get_settings() -> Settings:
    return Settings()
