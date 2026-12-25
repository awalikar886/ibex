from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import time
from dataclasses import dataclass
from cryptography.fernet import Fernet, InvalidToken
from fastapi import Depends, Header, HTTPException, status

from app.config import get_settings


@dataclass(frozen=True)
class AuthenticatedCaller:
    user_id: str
    team_id: str | None = None


def _fernet() -> Fernet:
    settings = get_settings()
    raw_key = settings.provider_encryption_key.strip()
    if raw_key:
        return Fernet(raw_key.encode("utf-8"))
    # Deterministic dev derivation only when PROVIDER_ENCRYPTION_KEY is omitted
    digest = hashlib.sha256(settings.backend_auth_secret.encode("utf-8")).digest()
    derived = base64.urlsafe_b64encode(digest)
    return Fernet(derived)


def encrypt_secret(plaintext: str) -> str:
    return _fernet().encrypt(plaintext.encode("utf-8")).decode("utf-8")


def decrypt_secret(ciphertext: str) -> str:
    try:
        return _fernet().decrypt(ciphertext.encode("utf-8")).decode("utf-8")
    except InvalidToken as exc:
        raise ValueError("Unable to decrypt stored provider secret") from exc


def generate_agent_token() -> tuple[str, str, str]:
    """Returns (plaintext_token, sha256_hash, display_prefix)."""
    raw = f"hla_{secrets.token_urlsafe(32)}"
    token_hash = hashlib.sha256(raw.encode("utf-8")).hexdigest()
    return raw, token_hash, raw[:12]


def hash_agent_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def verify_hmac_headers(
    x_hermes_user_id: str | None = Header(default=None),
    x_hermes_team_id: str | None = Header(default=None),
    x_hermes_ts: str | None = Header(default=None),
    x_hermes_signature: str | None = Header(default=None),
) -> AuthenticatedCaller:
    """Validates signed BFF headers from frontend/src/lib/backend-auth.ts."""
    if not x_hermes_user_id:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing caller user identity",
        )

    settings = get_settings()
    secret = settings.backend_auth_secret.strip()
    team_id = x_hermes_team_id.strip() if x_hermes_team_id else None

    if not secret:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="BACKEND_AUTH_SECRET is not configured",
        )

    if not x_hermes_ts or not x_hermes_signature:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing signed backend auth headers",
        )

    try:
        ts_int = int(x_hermes_ts)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid auth timestamp",
        ) from exc

    now = int(time.time())
    if abs(now - ts_int) > settings.hmac_max_skew_seconds:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Expired backend auth signature",
        )

    payload = (
        f"{x_hermes_user_id}:{team_id}:{x_hermes_ts}"
        if team_id
        else f"{x_hermes_user_id}:{x_hermes_ts}"
    )
    expected = hmac.new(
        secret.encode("utf-8"),
        payload.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()

    if not hmac.compare_digest(expected, x_hermes_signature):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid backend auth signature",
        )

    return AuthenticatedCaller(user_id=x_hermes_user_id, team_id=team_id)


def create_ws_token(caller: AuthenticatedCaller) -> tuple[str, int]:
    """Creates a short-lived HMAC-signed WebSocket ticket for browser clients."""
    settings = get_settings()
    exp = int(time.time()) + settings.ws_token_ttl_seconds
    body = json.dumps(
        {"uid": caller.user_id, "tid": caller.team_id, "exp": exp},
        separators=(",", ":"),
        sort_keys=True,
    ).encode("utf-8")
    b64_body = base64.urlsafe_b64encode(body).decode("ascii").rstrip("=")
    sig = hmac.new(
        settings.backend_auth_secret.encode("utf-8"),
        b64_body.encode("ascii"),
        hashlib.sha256,
    ).hexdigest()
    return f"{b64_body}.{sig}", exp


def verify_ws_token(token: str) -> AuthenticatedCaller:
    settings = get_settings()
    try:
        b64_body, sig = token.split(".", 1)
    except ValueError as exc:
        raise HTTPException(status_code=401, detail="Malformed WebSocket token") from exc

    expected_sig = hmac.new(
        settings.backend_auth_secret.encode("utf-8"),
        b64_body.encode("ascii"),
        hashlib.sha256,
    ).hexdigest()
    if not hmac.compare_digest(expected_sig, sig):
        raise HTTPException(status_code=401, detail="Invalid WebSocket token signature")

    padding = "=" * (-len(b64_body) % 4)
    try:
        data = json.loads(base64.urlsafe_b64decode(b64_body + padding))
    except Exception as exc:
        raise HTTPException(status_code=401, detail="Corrupt WebSocket token") from exc

    if int(data.get("exp", 0)) < int(time.time()):
        raise HTTPException(status_code=401, detail="Expired WebSocket token")

    uid = data.get("uid")
    if not uid:
        raise HTTPException(status_code=401, detail="WebSocket token missing user")
    return AuthenticatedCaller(user_id=str(uid), team_id=data.get("tid"))


CurrentCaller = AuthenticatedCaller
get_current_caller = verify_hmac_headers


def require_caller(
    caller: AuthenticatedCaller = Depends(verify_hmac_headers),
) -> AuthenticatedCaller:
    return caller
