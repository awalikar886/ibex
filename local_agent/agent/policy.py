from __future__ import annotations

from collections.abc import Callable
from dataclasses import asdict, dataclass
import hashlib
import hmac
import json
import os
from pathlib import Path
import secrets
import tempfile
import threading
import time
from typing import Any

CONFIRMATION_TTL_SECONDS = 600


def canonical_args_payload(args: dict[str, Any]) -> dict[str, Any]:
    """Returns canonical tool arguments excluding transient confirmation fields."""
    return {k: v for k, v in args.items() if k != "confirmation_nonce"}


def compute_call_hash(tool_name: str, args: dict[str, Any]) -> str:
    """Computes a deterministic SHA-256 digest binding tool_name and arguments."""
    canonical = json.dumps(
        {"tool": tool_name, "args": canonical_args_payload(args)},
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


@dataclass
class ParkedOperation:
    nonce: str
    call_hash: str
    tool_name: str
    args: dict[str, Any]
    reason: str
    created_at: float
    expires_at: float
    confirmed: bool = False
    used: bool = False
    revoked_reason: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> ParkedOperation:
        return cls(
            nonce=str(raw["nonce"]),
            call_hash=str(raw["call_hash"]),
            tool_name=str(raw["tool_name"]),
            args=dict(raw.get("args") or {}),
            reason=str(raw.get("reason") or ""),
            created_at=float(raw["created_at"]),
            expires_at=float(raw["expires_at"]),
            confirmed=bool(raw.get("confirmed", False)),
            used=bool(raw.get("used", False)),
            revoked_reason=raw.get("revoked_reason"),
        )


def _atomic_write_json(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".ibex_policy_", dir=str(path.parent))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            json.dump(data, handle, indent=2, sort_keys=True)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, path)
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise


class LocalPolicyGate:
    """Enforces local-agent policy with single-use, hash-bound, 10-minute confirmation nonces."""

    def __init__(
        self,
        *,
        store_path: Path | None = None,
        ttl_seconds: int = CONFIRMATION_TTL_SECONDS,
        time_fn: Callable[[], float] | None = None,
    ) -> None:
        self.store_path = store_path
        self.ttl_seconds = ttl_seconds
        self._now = time_fn or time.time
        self._lock = threading.Lock()
        self._entries: dict[str, ParkedOperation] = {}
        if self.store_path is not None and self.store_path.exists():
            self._load_locked()

    def _load_locked(self) -> None:
        if self.store_path is None or not self.store_path.exists():
            return
        try:
            raw = json.loads(self.store_path.read_text(encoding="utf-8"))
        except Exception:
            return
        if isinstance(raw, dict):
            loaded: dict[str, ParkedOperation] = {}
            for nonce, item in raw.items():
                if isinstance(item, dict) and "nonce" in item:
                    loaded[nonce] = ParkedOperation.from_dict(item)
            self._entries = loaded

    def _save_locked(self) -> None:
        if self.store_path is None:
            return
        payload = {nonce: op.to_dict() for nonce, op in self._entries.items()}
        _atomic_write_json(self.store_path, payload)

    def _prune_old_locked(self, now: float) -> None:
        # Keep recently expired/revoked/used records briefly so clear diagnostics can be raised,
        # while evicting very old entries (> 24h) to keep store bounded.
        cutoff = now - 86_400
        stale = [k for k, v in self._entries.items() if v.expires_at < cutoff]
        for k in stale:
            del self._entries[k]

    def park_call(
        self,
        tool_name: str,
        args: dict[str, Any],
        *,
        reason: str,
    ) -> ParkedOperation:
        with self._lock:
            self._load_locked()
            now = float(self._now())
            self._prune_old_locked(now)
            nonce = secrets.token_urlsafe(24)
            clean_args = canonical_args_payload(args)
            call_hash = compute_call_hash(tool_name, clean_args)
            op = ParkedOperation(
                nonce=nonce,
                call_hash=call_hash,
                tool_name=tool_name,
                args=clean_args,
                reason=reason,
                created_at=now,
                expires_at=now + self.ttl_seconds,
                confirmed=False,
                used=False,
                revoked_reason=None,
            )
            self._entries[nonce] = op
            self._save_locked()
            return op

    def list_pending(self, *, include_resolved: bool = False) -> list[ParkedOperation]:
        with self._lock:
            self._load_locked()
            now = float(self._now())
            out: list[ParkedOperation] = []
            for op in self._entries.values():
                if not include_resolved and (op.used or op.revoked_reason or now > op.expires_at):
                    continue
                out.append(op)
            return sorted(out, key=lambda o: o.created_at)

    def confirm_local(self, nonce: str) -> ParkedOperation:
        with self._lock:
            self._load_locked()
            now = float(self._now())
            op = self._entries.get(nonce)
            if op is None:
                raise PermissionError("Unknown or invalid confirmation nonce.")
            if op.revoked_reason:
                raise PermissionError(f"Confirmation nonce invalidated: {op.revoked_reason}")
            if op.used:
                raise PermissionError("Confirmation nonce has already been used.")
            if now > op.expires_at:
                raise PermissionError("Confirmation nonce expired (10-minute TTL).")
            op.confirmed = True
            self._save_locked()
            return op

    def deny_local(self, nonce: str, reason: str = "Denied by local user") -> ParkedOperation:
        with self._lock:
            self._load_locked()
            op = self._entries.get(nonce)
            if op is None:
                raise PermissionError("Unknown or invalid confirmation nonce.")
            op.revoked_reason = reason
            self._save_locked()
            return op

    def consume_confirmed(
        self,
        nonce: str,
        tool_name: str,
        args: dict[str, Any],
    ) -> ParkedOperation:
        with self._lock:
            self._load_locked()
            now = float(self._now())
            op = self._entries.get(nonce)
            if op is None:
                raise PermissionError("Unknown or invalid confirmation nonce.")
            if op.revoked_reason:
                raise PermissionError(f"Confirmation nonce invalidated: {op.revoked_reason}")
            if now > op.expires_at:
                raise PermissionError("Confirmation nonce expired (10-minute TTL).")
            if op.used:
                raise PermissionError("Confirmation nonce already used (replay blocked).")
            if not op.confirmed:
                raise PermissionError(
                    "Confirmation nonce has not been locally confirmed via local_agent CLI."
                )

            actual_hash = compute_call_hash(tool_name, args)
            if not hmac.compare_digest(op.call_hash, actual_hash):
                raise PermissionError(
                    "Confirmation hash mismatch: tool name or arguments were tampered with."
                )

            op.used = True
            self._save_locked()
            return op

    def revoke_on_disconnect(self, reason: str = "WebSocket disconnected") -> int:
        with self._lock:
            self._load_locked()
            count = 0
            for op in self._entries.values():
                if not op.used and not op.revoked_reason:
                    op.revoked_reason = reason
                    count += 1
            if count:
                self._save_locked()
            return count
