from fastapi import APIRouter, Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.security import AuthenticatedCaller, create_ws_token, require_caller
from app.config import get_settings
from app.db import get_db
from app.schemas.ide import WsTokenOut
from app.services.tenancy import authorize_mutation

router = APIRouter(prefix="/ide", tags=["ide-auth"])


@router.post("/ws-token", response_model=WsTokenOut)
async def issue_ws_token(
    request: Request,
    caller: AuthenticatedCaller = Depends(require_caller),
    db: AsyncSession = Depends(get_db),
) -> WsTokenOut:
    await authorize_mutation(caller, db)
    token, expires_at = create_ws_token(caller)
    configured_ws = get_settings().public_ws_url.strip().rstrip("/")
    scheme = "wss" if request.url.scheme == "https" else "ws"
    host = request.headers.get("host") or f"{request.url.hostname}:{request.url.port or 8000}"
    return WsTokenOut(
        token=token,
        expires_at=expires_at,
        ws_base_url=configured_ws or f"{scheme}://{host}",
    )
