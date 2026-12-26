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

from app.config import ConfigurationSecurityError, get_settings


@dataclass(frozen=True)
class AuthenticatedCaller:
    user_id: str
    team_id: str | None = None
    organization_id: str | None = None


def _fernet() -> Fernet:
    settings = get_settings()
    raw_key = settings.provider_encryption_key.strip()
    if raw_key:
        try:
            return Fernet(raw_key.encode("utf-8"))
        except Exception as exc:
            raise ConfigurationSecurityError("Invalid PROVIDER_ENCRYPTION_KEY Fernet format") from exc
    if settings.is_production:
        raise ConfigurationSecurityError(
            "PROVIDER_ENCRYPTION_KEY is required in production; fallback derivation is disabled."
        )
    # Deterministic dev derivation only when PROVIDER_ENCRYPTION_KEY is omitted in non-production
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


def hash_password(password: str, salt: bytes | None = None) -> str:
    """PBKDF2-HMAC-SHA256 password hash for local/backend credential helpers."""
    if len(password) < 8:
        raise ValueError("Password must be at least 8 characters long")
    salt_bytes = salt or secrets.token_bytes(16)
    iterations = 310_000
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt_bytes, iterations)
    return f"pbkdf2_sha256${iterations}${base64.urlsafe_b64encode(salt_bytes).decode('ascii')}${base64.urlsafe_b64encode(dk).decode('ascii')}"


def verify_password(password: str, encoded_hash: str) -> bool:
    try:
        algo, iter_str, salt_b64, digest_b64 = encoded_hash.split("$", 3)
        if algo != "pbkdf2_sha256":
            return False
        iterations = int(iter_str)
        salt = base64.urlsafe_b64decode(salt_b64.encode("ascii"))
        expected = base64.urlsafe_b64decode(digest_b64.encode("ascii"))
        actual = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations)
        return hmac.compare_digest(actual, expected)
    except Exception:
        return False


def _b64url_encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _b64url_decode(encoded: str) -> bytes:
    padding = "=" * (-len(encoded) % 4)
    return base64.urlsafe_b64decode(encoded + padding)


def create_access_jwt(
    caller: AuthenticatedCaller,
    *,
    ttl_seconds: int | None = None,
) -> tuple[str, int]:
    """Issues an HS256 JWT with issuer, audience, jti, and strict expiration."""
    settings = get_settings()
    secret = settings.backend_auth_secret.strip()
    if not secret:
        raise ConfigurationSecurityError("BACKEND_AUTH_SECRET is required to sign JWTs")
    now = int(time.time())
    exp = now + (ttl_seconds or settings.jwt_ttl_seconds)
    header = _b64url_encode(json.dumps({"alg": "HS256", "typ": "JWT"}, separators=(",", ":")).encode("utf-8"))
    payload = _b64url_encode(
        json.dumps(
            {
                "sub": caller.user_id,
                "tid": caller.team_id,
                "oid": caller.organization_id,
                "iss": settings.jwt_issuer,
                "aud": settings.jwt_audience,
                "iat": now,
                "nbf": now,
                "exp": exp,
                "jti": secrets.token_hex(16),
            },
            separators=(",", ":"),
            sort_keys=True,
        ).encode("utf-8")
    )
    signing_input = f"{header}.{payload}".encode("ascii")
    sig = _b64url_encode(hmac.new(secret.encode("utf-8"), signing_input, hashlib.sha256).digest())
    return f"{header}.{payload}.{sig}", exp


def verify_access_jwt(token: str) -> AuthenticatedCaller:
    settings = get_settings()
    secret = settings.backend_auth_secret.strip()
    try:
        header_b64, payload_b64, sig_b64 = token.split(".", 2)
        header = json.loads(_b64url_decode(header_b64))
    except Exception as exc:
        raise HTTPException(status_code=401, detail="Malformed bearer token") from exc

    if header.get("alg") != "HS256" or header.get("typ") != "JWT":
        raise HTTPException(status_code=401, detail="Unsupported JWT algorithm")

    signing_input = f"{header_b64}.{payload_b64}".encode("ascii")
    expected_sig = _b64url_encode(hmac.new(secret.encode("utf-8"), signing_input, hashlib.sha256).digest())
    if not hmac.compare_digest(expected_sig, sig_b64):
        raise HTTPException(status_code=401, detail="Invalid bearer token signature")

    try:
        claims = json.loads(_b64url_decode(payload_b64))
    except Exception as exc:
        raise HTTPException(status_code=401, detail="Corrupt bearer token payload") from exc

    now = int(time.time())
    if claims.get("iss") != settings.jwt_issuer or claims.get("aud") != settings.jwt_audience:
        raise HTTPException(status_code=401, detail="Invalid JWT issuer or audience")
    if int(claims.get("exp", 0)) <= now:
        raise HTTPException(status_code=401, detail="Expired bearer token")
    if int(claims.get("nbf", 0)) > now + 30:
        raise HTTPException(status_code=401, detail="Bearer token not yet valid")
    sub = str(claims.get("sub") or "").strip()
    if not sub:
        raise HTTPException(status_code=401, detail="Bearer token missing subject")
    return AuthenticatedCaller(
        user_id=sub,
        team_id=claims.get("tid"),
        organization_id=claims.get("oid"),
    )


def verify_hmac_headers(
    authorization: str | None = Header(default=None),
    x_hermes_user_id: str | None = Header(default=None),
    x_hermes_team_id: str | None = Header(default=None),
    x_hermes_org_id: str | None = Header(default=None),
    x_hermes_ts: str | None = Header(default=None),
    x_hermes_signature: str | None = Header(default=None),
) -> AuthenticatedCaller:
    """Validates either a signed HS256 JWT Bearer token or signed BFF HMAC headers."""
    settings = get_settings()
    secret = settings.backend_auth_secret.strip()
    if not secret:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="BACKEND_AUTH_SECRET is not configured",
        )

    if authorization and authorization.lower().startswith("bearer "):
        return verify_access_jwt(authorization[7:].strip())

    if not x_hermes_user_id or not x_hermes_user_id.strip():
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing caller user identity",
        )

    user_id = x_hermes_user_id.strip()
    team_id = x_hermes_team_id.strip() if x_hermes_team_id else None
    organization_id = x_hermes_org_id.strip() if x_hermes_org_id and x_hermes_org_id.strip() else None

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

    payload = f"{user_id}:{team_id}:{x_hermes_ts}" if team_id else f"{user_id}:{x_hermes_ts}"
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

    return AuthenticatedCaller(user_id=user_id, team_id=team_id, organization_id=organization_id)


def create_ws_token(caller: AuthenticatedCaller) -> tuple[str, int]:
    """Creates a short-lived HMAC-signed WebSocket ticket for browser clients."""
    settings = get_settings()
    exp = int(time.time()) + settings.ws_token_ttl_seconds
    body = json.dumps(
        {"uid": caller.user_id, "tid": caller.team_id, "exp": exp, "nonce": secrets.token_hex(8)},
        separators=(",", ":"),
        sort_keys=True,
    ).encode("utf-8")
    b64_body = _b64url_encode(body)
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

    try:
        data = json.loads(_b64url_decode(b64_body))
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


def generate_totp_secret() -> str:
    """Generates a 160-bit Base32 RFC 6238 TOTP secret for MFA enrollment."""
    return base64.b32encode(secrets.token_bytes(20)).decode("ascii").rstrip("=")


def generate_totp_uri(user_id: str, secret_b32: str, issuer: str = "Ibex-IDE") -> str:
    return f"otpauth://totp/{issuer}:{user_id}?secret={secret_b32}&issuer={issuer}&digits=6&period=30"


def _compute_totp_for_counter(secret_b32: str, counter: int) -> str:
    padded = secret_b32.strip().upper() + "=" * (-len(secret_b32.strip()) % 8)
    key = base64.b32decode(padded.encode("ascii"))
    msg = counter.to_bytes(8, "big")
    digest = hmac.new(key, msg, hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    code_int = ((digest[offset] & 0x7F) << 24) | (digest[offset + 1] << 16) | (digest[offset + 2] << 8) | digest[offset + 3]
    return str(code_int % 1_000_000).zfill(6)


def verify_totp_code(secret_b32: str, code: str, *, window: int = 1, now_ts: int | None = None) -> bool:
    """Verifies a 6-digit RFC 6238 TOTP code with +-window time-step drift allowance."""
    normalized = (code or "").strip().replace(" ", "")
    if not normalized.isdigit() or len(normalized) != 6:
        return False
    ts = int(now_ts if now_ts is not None else time.time())
    step = ts // 30
    try:
        for delta in range(-window, window + 1):
            if hmac.compare_digest(_compute_totp_for_counter(secret_b32, step + delta), normalized):
                return True
    except Exception:
        return False
    return False
