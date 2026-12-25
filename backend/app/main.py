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
from app.routers import (
    agents,
    approvals,
    health,
    ide_auth,
    intelligence,
    models,
    patches,
    providers,
    runs,
    workspaces,
    ws,
)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    await init_db()
    yield


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(
        title="Hermes AI IDE Control Plane",
        version="0.1.0",
        lifespan=lifespan,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=[settings.frontend_origin, "http://localhost:3107", "http://127.0.0.1:3107"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    app.include_router(health.router)
    app.include_router(ide_auth.router)
    app.include_router(intelligence.router)
    app.include_router(agents.router)
    app.include_router(workspaces.router)
    app.include_router(providers.router)
    app.include_router(models.router)
    app.include_router(patches.router)
    app.include_router(runs.router)
    app.include_router(approvals.router)
    app.include_router(ws.router)
    return app


app = create_app()
