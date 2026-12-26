from __future__ import annotations

from contextlib import asynccontextmanager
import sys
from pathlib import Path

# Make independent `hermes` package importable before loading routers that use it
_HERMES_PKG_ROOT = Path(__file__).resolve().parents[2] / "hermes"
if str(_HERMES_PKG_ROOT) not in sys.path:
    sys.path.insert(0, str(_HERMES_PKG_ROOT))

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.config import get_settings
from app.db import init_db
from app.observability import TraceAndRateLimitMiddleware, log_event, register_exception_handlers
from app.routers import (
    agents,
    approvals,
    collaboration,
    collaboration_ux,
    engineering,
    extensions,
    health,
    ide_auth,
    infrastructure,
    intelligence,
    mcp,
    models,
    organizations,
    patches,
    performance,
    providers,
    reasoning,
    research,
    runs,
    security,
    workspaces,
    ws,
)
from app.router_engine.providers import close_http_clients
from app.services.event_bus import event_bus
from app.services.indexing_service import recover_stalled_indexing_jobs
from app.services.run_orchestrator import recover_interrupted_runs


@asynccontextmanager
async def lifespan(_app: FastAPI):
    settings = get_settings()
    settings.validate_runtime_security()
    await init_db()
    await event_bus.start_redis_subscriber()
    recovered = await recover_interrupted_runs()
    if recovered:
        log_event("info", "Recovered interrupted runs on startup", count=len(recovered), run_ids=recovered)
    idx_recovered = await recover_stalled_indexing_jobs()
    if idx_recovered:
        log_event("info", "Recovered stalled indexing jobs on startup", count=len(idx_recovered))
    yield
    await event_bus.stop_redis_subscriber()
    await close_http_clients()


def create_app() -> FastAPI:
    settings = get_settings()
    settings.validate_runtime_security()

    app = FastAPI(
        title="Hermes AI IDE Control Plane",
        version="0.2.0",
        lifespan=lifespan,
    )

    allowed_methods = ["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"]
    allowed_headers = (
        ["Authorization", "Content-Type", "Accept", "X-Trace-ID", "X-Request-ID", "X-Hermes-User-ID", "X-Hermes-Team-ID", "X-Hermes-TS", "X-Hermes-Signature"]
        if settings.is_production
        else ["*"]
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.parsed_cors_origins(),
        allow_credentials=True,
        allow_methods=allowed_methods,
        allow_headers=allowed_headers,
    )
    app.add_middleware(TraceAndRateLimitMiddleware)
    register_exception_handlers(app)

    app.include_router(health.router)
    app.include_router(ide_auth.router)
    app.include_router(intelligence.router)
    app.include_router(engineering.router)
    app.include_router(collaboration.router)
    app.include_router(research.router)
    app.include_router(organizations.router)
    app.include_router(extensions.router)
    app.include_router(reasoning.router)
    app.include_router(security.router)
    app.include_router(infrastructure.router)
    app.include_router(collaboration_ux.router)
    app.include_router(agents.router)
    app.include_router(workspaces.router)
    app.include_router(providers.router)
    app.include_router(models.router)
    app.include_router(mcp.router)
    app.include_router(patches.router)
    app.include_router(runs.router)
    app.include_router(approvals.router)
    app.include_router(performance.router)
    app.include_router(ws.router)
    return app


app = create_app()
