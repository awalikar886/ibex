from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
import hashlib
import json
from typing import Any, Literal
import uuid

MessageType = Literal[
    "task_assignment",
    "task_acceptance",
    "progress_report",
    "finding",
    "question",
    "dependency_notification",
    "task_completion",
    "failure_report",
    "review_feedback",
    "clarification_request",
    "approval_request",
    "verification_result",
    "replan_request",
    "context_update",
    "escalation",
    "cancellation",
    "conflict_alert",
    "conflict_resolution",
]
MessageStatus = Literal["sent", "acknowledged", "completed", "rejected", "failed"]

VALID_MESSAGE_TYPES: frozenset[str] = frozenset(
    {
        "task_assignment",
        "task_acceptance",
        "progress_report",
        "finding",
        "question",
        "dependency_notification",
        "task_completion",
        "failure_report",
        "review_feedback",
        "clarification_request",
        "approval_request",
        "verification_result",
        "replan_request",
        "context_update",
        "escalation",
        "cancellation",
        "conflict_alert",
        "conflict_resolution",
    }
)

_REQUIRED_PAYLOAD_KEYS: dict[str, tuple[str, ...]] = {
    "escalation": ("reason",),
    "conflict_resolution": ("conflict_id", "chosen_option"),
}


def validate_protocol_message(message_type: str, payload: dict[str, Any]) -> None:
    if message_type not in VALID_MESSAGE_TYPES:
        raise ValueError(f"Unsupported structured agent message type: {message_type}")
    if message_type == "task_assignment":
        if not isinstance(payload, dict) or not any(
            payload.get(k) not in (None, "") for k in ("step_id", "id", "step", "title", "step_count")
        ):
            raise ValueError("Message type 'task_assignment' requires a valid assignment/plan identifier field.")
    for key in _REQUIRED_PAYLOAD_KEYS.get(message_type, ()):
        if key not in payload or payload[key] in (None, ""):
            raise ValueError(f"Message type '{message_type}' requires non-empty payload field '{key}'.")


@dataclass
class TypedAgentMessage:
    task_id: str
    sender: str
    receiver: str
    message_type: MessageType
    payload: dict[str, Any]
    execution_context: dict[str, Any] = field(default_factory=dict)
    correlation_id: str | None = None
    status: MessageStatus = "sent"
    message_id: str = field(default_factory=lambda: str(uuid.uuid4()))
    timestamp: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())

    def to_dict(self) -> dict[str, Any]:
        return {
            "message_id": self.message_id,
            "task_id": self.task_id,
            "correlation_id": self.correlation_id,
            "sender": self.sender,
            "receiver": self.receiver,
            "message_type": self.message_type,
            "payload": self.payload,
            "execution_context": self.execution_context,
            "status": self.status,
            "timestamp": self.timestamp,
        }


class AgentMessageBus:
    """Typed inter-agent message bus preventing duplicate context retransmissions."""

    def __init__(self, *, task_id: str = "active") -> None:
        self.task_id = task_id
        self.messages: list[TypedAgentMessage] = []
        self._last_ctx_digest_by_pair: dict[tuple[str, str], str] = {}

    @staticmethod
    def _digest(obj: Any) -> str:
        raw = json.dumps(obj, sort_keys=True, default=str)
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]

    def send(
        self,
        *,
        sender: str,
        receiver: str,
        message_type: MessageType,
        payload: dict[str, Any],
        execution_context: dict[str, Any] | None = None,
        correlation_id: str | None = None,
        status: MessageStatus = "sent",
        task_id: str | None = None,
    ) -> TypedAgentMessage:
        validate_protocol_message(message_type, payload)
        # Deduplicate unchanged execution_context snapshots between identical (sender, receiver) pairs
        ctx_out: dict[str, Any] = {}
        if execution_context:
            pair = (sender, receiver)
            dig = self._digest(execution_context)
            if self._last_ctx_digest_by_pair.get(pair) == dig:
                ctx_out = {"context_ref": dig, "unchanged": True}
            else:
                self._last_ctx_digest_by_pair[pair] = dig
                ctx_out = dict(execution_context)

        msg = TypedAgentMessage(
            task_id=task_id or self.task_id,
            sender=sender,
            receiver=receiver,
            message_type=message_type,
            payload=payload,
            execution_context=ctx_out,
            correlation_id=correlation_id,
            status=status,
        )
        self.messages.append(msg)
        return msg

    def timeline(self, *, task_id: str | None = None) -> list[dict[str, Any]]:
        return [
            m.to_dict()
            for m in self.messages
            if task_id is None or m.task_id == task_id
        ]

    def acknowledge(self, message_id: str, new_status: MessageStatus = "acknowledged") -> bool:
        for msg in self.messages:
            if msg.message_id == message_id:
                msg.status = new_status
                return True
        return False

    def inbox(
        self,
        receiver: str,
        *,
        message_type: MessageType | None = None,
        only_open: bool = False,
    ) -> list[TypedAgentMessage]:
        out: list[TypedAgentMessage] = []
        for msg in self.messages:
            if msg.receiver != receiver:
                continue
            if message_type and msg.message_type != message_type:
                continue
            if only_open and msg.status not in ("sent", "acknowledged"):
                continue
            out.append(msg)
        return out

    def history(self) -> list[dict[str, Any]]:
        return [m.to_dict() for m in self.messages]
