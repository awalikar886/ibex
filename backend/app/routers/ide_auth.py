from fastapi import APIRouter, Depends, Request

from app.auth.security import AuthenticatedCaller, create_ws_token, require_caller
from app.schemas.ide import WsTokenOut

router = APIRouter(prefix="/ide", tags=["ide-auth"])


@router.post("/ws-token", response_model=WsTokenOut)
async def issue_ws_token(
    request: Request,
    caller: AuthenticatedCaller = Depends(require_caller),
) -> WsTokenOut:
    token, expires_at = create_ws_token(caller)
    scheme = "wss" if request.url.scheme == "https" else "ws"
    host = request.headers.get("host") or f"{request.url.hostname}:{request.url.port or 8000}"
    return WsTokenOut(
        token=token,
        expires_at=expires_at,
        ws_base_url=f"{scheme}://{host}",
    )
