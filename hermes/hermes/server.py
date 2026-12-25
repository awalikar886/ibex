from __future__ import annotations

from typing import Any
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel

app = FastAPI(title="Hermes Independent Agent Service", version="0.1.0")


class HealthOut(BaseModel):
    status: str
    service: str


@app.get("/health", response_model=HealthOut)
async def health() -> HealthOut:
    return HealthOut(status="ok", service="hermes-agent")


@app.post("/plan")
async def plan_only(payload: dict[str, Any]) -> dict[str, Any]:
    raise HTTPException(
        status_code=501,
        detail="Standalone HTTP execution requires configured backend gateway URL.",
    )
