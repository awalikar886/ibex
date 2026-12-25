from collections.abc import AsyncGenerator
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
        connect_args = {}
        if settings.database_url.startswith("sqlite"):
            connect_args = {"check_same_thread": False}
        _engine = create_async_engine(
            settings.database_url,
            echo=False,
            pool_pre_ping=not settings.database_url.startswith("sqlite"),
            connect_args=connect_args,
        )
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
    if database_url is not None:
        settings = get_settings()
        settings.database_url = database_url
    _engine = None
    _session_factory = None


async def _ensure_agent_run_columns(conn) -> None:
    """Idempotently adds new AgentRun columns on pre-existing SQLite/PostgreSQL schemas."""
    from sqlalchemy import text

    dialect = conn.dialect.name
    desired = [
        ("state_machine_state", "VARCHAR(32) DEFAULT 'CREATED'"),
        ("current_phase", "VARCHAR(64)"),
        ("intent_json", "JSON DEFAULT '{}'" if dialect != "postgresql" else "JSONB DEFAULT '{}'::jsonb"),
        ("checkpoint_version", "INTEGER DEFAULT 0"),
        ("approval_policy", "VARCHAR(32) DEFAULT 'default'"),
    ]
    if dialect == "sqlite":
        rows = (await conn.execute(text("PRAGMA table_info(ide_agent_runs)"))).fetchall()
        existing = {row[1] for row in rows}
    else:
        rows = (
            await conn.execute(
                text(
                    "SELECT column_name FROM information_schema.columns WHERE table_name = 'ide_agent_runs'"
                )
            )
        ).fetchall()
        existing = {row[0] for row in rows}

    for col_name, col_def in desired:
        if col_name not in existing:
            await conn.execute(text(f"ALTER TABLE ide_agent_runs ADD COLUMN {col_name} {col_def}"))


async def init_db() -> None:
    import app.models  # noqa: F401

    engine = get_engine()
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
        await _ensure_agent_run_columns(conn)


async def get_db() -> AsyncGenerator[AsyncSession, None]:
    factory = get_session_factory()
    async with factory() as session:
        yield session
