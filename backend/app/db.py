from collections.abc import AsyncGenerator
from sqlalchemy import NullPool, text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import DeclarativeBase

from app.config import get_settings


class Base(DeclarativeBase):
    pass


_engine: AsyncEngine | None = None
_session_factory: async_sessionmaker[AsyncSession] | None = None


def get_engine() -> AsyncEngine:
    global _engine
    if _engine is None:
        settings = get_settings()
        is_sqlite = settings.database_url.startswith("sqlite")
        engine_kwargs: dict = {
            "echo": False,
            "pool_pre_ping": not is_sqlite,
        }
        if is_sqlite:
            engine_kwargs["connect_args"] = {"check_same_thread": False}
            if ":memory:" not in settings.database_url:
                engine_kwargs["poolclass"] = NullPool
        else:
            engine_kwargs["pool_size"] = settings.database_pool_size
            engine_kwargs["max_overflow"] = settings.database_max_overflow
        _engine = create_async_engine(settings.database_url, **engine_kwargs)
    return _engine


def get_session_factory() -> async_sessionmaker[AsyncSession]:
    global _session_factory
    if _session_factory is None:
        _session_factory = async_sessionmaker(
            bind=get_engine(),
            class_=AsyncSession,
            expire_on_commit=False,
            autoflush=False,
        )
    return _session_factory


def reset_db_engine(database_url: str | None = None) -> None:
    """Used by tests to swap database URLs cleanly."""
    global _engine, _session_factory
    if _engine is not None:
        try:
            _engine.sync_engine.dispose()
        except Exception:
            pass
    if database_url is not None:
        settings = get_settings()
        settings.database_url = database_url
    _engine = None
    _session_factory = None


async def _ensure_table_columns(conn, table_name: str, desired: list[tuple[str, str]]) -> None:
    dialect = conn.dialect.name
    if dialect == "sqlite":
        rows = (await conn.execute(text(f"PRAGMA table_info({table_name})"))).fetchall()
        existing = {row[1] for row in rows}
    else:
        rows = (
            await conn.execute(
                text(
                    "SELECT column_name FROM information_schema.columns WHERE table_name = :tbl"
                ),
                {"tbl": table_name},
            )
        ).fetchall()
        existing = {row[0] for row in rows}

    for col_name, col_def in desired:
        if col_name not in existing:
            await conn.execute(text(f"ALTER TABLE {table_name} ADD COLUMN {col_name} {col_def}"))


async def _ensure_agent_run_columns(conn) -> None:
    """Idempotently adds Phase 1 durable task columns on pre-existing SQLite/PostgreSQL schemas."""
    dialect = conn.dialect.name
    ts_type = "DATETIME" if dialect == "sqlite" else "TIMESTAMPTZ"
    bool_default = "BOOLEAN DEFAULT 0" if dialect == "sqlite" else "BOOLEAN DEFAULT FALSE"
    desired = [
        ("state_machine_state", "VARCHAR(32) DEFAULT 'CREATED'"),
        ("current_phase", "VARCHAR(64)"),
        ("intent_json", "JSON DEFAULT '{}'" if dialect != "postgresql" else "JSONB DEFAULT '{}'::jsonb"),
        ("checkpoint_version", "INTEGER DEFAULT 0"),
        ("approval_policy", "VARCHAR(32) DEFAULT 'default'"),
        ("progress_percent", "INTEGER DEFAULT 0"),
        ("current_step_title", "VARCHAR(200)"),
        ("worker_id", "VARCHAR(120)"),
        ("lease_expires_at", ts_type),
        ("cancel_requested", bool_default),
        ("retry_count", "INTEGER DEFAULT 0"),
        ("timeout_seconds", "INTEGER DEFAULT 900"),
        ("started_at", ts_type),
    ]
    await _ensure_table_columns(conn, "ide_agent_runs", desired)


async def _ensure_approval_columns(conn) -> None:
    """Idempotently adds Phase 1 approval integrity & expiration columns."""
    dialect = conn.dialect.name
    ts_type = "DATETIME" if dialect == "sqlite" else "TIMESTAMPTZ"
    desired = [
        ("workspace_id", "VARCHAR(36)"),
        ("operation_hash", "VARCHAR(64)"),
        ("expires_at", ts_type),
    ]
    await _ensure_table_columns(conn, "ide_approval_requests", desired)


async def init_db() -> None:
    import app.models  # noqa: F401

    engine = get_engine()
    async with engine.begin() as conn:
        if conn.dialect.name == "postgresql":
            try:
                await conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
            except Exception:
                pass
        await conn.run_sync(Base.metadata.create_all)
        await _ensure_agent_run_columns(conn)
        await _ensure_approval_columns(conn)


async def get_db() -> AsyncGenerator[AsyncSession, None]:
    factory = get_session_factory()
    async with factory() as session:
        yield session
