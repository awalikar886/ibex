"""Phase 15 Next-Generation Collaboration Engine: Voice Intent, Multimodal Image Analysis, and Visual Plan Recomputation."""

from __future__ import annotations

import base64
from dataclasses import dataclass, field
import re
from typing import Any

from hermes.brain.dag_scheduler import DAGNode, compute_critical_path, detect_dag_cycle
from hermes.security import inspect_untrusted_content

MAX_MULTIMODAL_BYTES = 4_000_000

_VOICE_INTENT_RULES: tuple[tuple[str, str, bool, re.Pattern[str]], ...] = (
    ("deploy_or_delete", "privileged_action", True, re.compile(r"\b(?:deploy|delete|drop|rm|push|commit|reset)\b", re.I)),
    ("explain_security", "security_view", False, re.compile(r"\b(?:security|vulnerability|findings|sast|sbom)\b", re.I)),
    ("show_architecture", "arch_view", False, re.compile(r"\b(?:architecture|diagram|dependencies)\b", re.I)),
    ("run_tests", "run_tests", False, re.compile(r"\b(?:run|execute)\s+(?:the\s+)?test", re.I)),
    ("fix_error", "hermes_fix", False, re.compile(r"\b(?:fix|debug)\s+(?:the\s+)?(?:current\s+)?(?:error|bug)\b", re.I)),
    ("create_component", "hermes_task", False, re.compile(r"\b(?:create|build|add)\s+(?:a\s+)?(?:new\s+)?(?:component|page|endpoint)\b", re.I)),
    ("review_changes", "diff_review", False, re.compile(r"\b(?:review|diff|latest changes)\b", re.I)),
    ("explain_function", "ide_explain", False, re.compile(r"\b(?:explain|describe|how does)\b", re.I)),
)


@dataclass
class VoiceCommandResolution:
    intent: str
    target_action: str
    requires_confirmation: bool
    blocked_by_security: bool
    sanitized_transcript: str
    spoken_feedback: str
    security_reason: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "intent": self.intent,
            "target_action": self.target_action,
            "requires_confirmation": self.requires_confirmation,
            "blocked_by_security": self.blocked_by_security,
            "sanitized_transcript": self.sanitized_transcript,
            "spoken_feedback": self.spoken_feedback,
            "security_reason": self.security_reason,
        }


def resolve_voice_command(transcript: str, *, active_file: str | None = None) -> VoiceCommandResolution:
    """Routes natural spoken transcripts through Phase 13 prompt defense and risky-action confirmation gates."""
    sec = inspect_untrusted_content(transcript, trust_level="authenticated_user")
    if sec.blocked:
        return VoiceCommandResolution(
            intent="blocked",
            target_action="none",
            requires_confirmation=False,
            blocked_by_security=True,
            sanitized_transcript=sec.sanitized_text,
            spoken_feedback="Command blocked by prompt security policy.",
            security_reason=sec.explanation,
        )

    matched_intent = "general_prompt"
    target_action = "hermes_task"
    requires_conf = False
    for intent, action, risky, pat in _VOICE_INTENT_RULES:
        if pat.search(sec.sanitized_text):
            matched_intent = intent
            target_action = action
            requires_conf = risky
            break

    file_note = f" on {active_file}" if active_file else ""
    if requires_conf:
        spoken = f"Privileged voice command detected ({matched_intent}){file_note}. Please confirm before execution."
    else:
        spoken = f"Executing {matched_intent.replace('_', ' ')}{file_note}."

    return VoiceCommandResolution(
        intent=matched_intent,
        target_action=target_action,
        requires_confirmation=requires_conf,
        blocked_by_security=False,
        sanitized_transcript=sec.sanitized_text,
        spoken_feedback=spoken,
        security_reason=sec.explanation if sec.detected_signals else "",
    )


def analyze_multimodal_payload(
    *,
    filename: str,
    mime_type: str,
    image_base64: str | None = None,
    notes: str = "",
) -> dict[str, Any]:
    """Validates screenshot/architecture diagram inputs and extracts deterministic UI/layout & fallback analysis."""
    allowed_mimes = {"image/png", "image/jpeg", "image/webp", "image/gif", "image/svg+xml"}
    norm_mime = (mime_type or "image/png").lower().strip()
    if norm_mime not in allowed_mimes:
        raise ValueError(f"Unsupported multimodal MIME type '{mime_type}'")

    decoded_bytes = b""
    is_valid_header = False
    width_hint = None
    height_hint = None
    if image_base64:
        b64_clean = image_base64.split(",", 1)[-1].strip()
        decoded_bytes = base64.b64decode(b64_clean, validate=True)
        if len(decoded_bytes) > MAX_MULTIMODAL_BYTES:
            raise ValueError(f"Image exceeds {MAX_MULTIMODAL_BYTES} byte limit")
        if norm_mime == "image/png" and decoded_bytes.startswith(b"\x89PNG\r\n\x1a\n") and len(decoded_bytes) >= 24:
            is_valid_header = True
            width_hint = int.from_bytes(decoded_bytes[16:20], "big")
            height_hint = int.from_bytes(decoded_bytes[20:24], "big")
        elif norm_mime == "image/jpeg" and decoded_bytes.startswith(b"\xff\xd8"):
            is_valid_header = True
        elif norm_mime in ("image/webp", "image/gif", "image/svg+xml") and len(decoded_bytes) > 0:
            is_valid_header = True

    sec_notes = inspect_untrusted_content(notes or "", trust_level="authenticated_user", block_on_critical_user_input=False)
    low_name = (filename or "").lower()
    inferred_type = (
        "architecture_diagram"
        if any(k in (low_name + " " + sec_notes.sanitized_text.lower()) for k in ("arch", "diagram", "flow", "erd"))
        else ("error_screenshot" if any(k in (low_name + " " + sec_notes.sanitized_text.lower()) for k in ("error", "bug", "traceback", "500")) else "ui_reference")
    )

    components_detected = ["Header / Navigation", "Primary Action Controls"]
    if inferred_type == "error_screenshot":
        components_detected = ["Error Stack / Alert Banner", "Failed Component Boundary"]
    elif inferred_type == "architecture_diagram":
        components_detected = ["Service Nodes", "Directed Data Flow Edges"]

    return {
        "filename": filename,
        "mime_type": norm_mime,
        "byte_size": len(decoded_bytes),
        "verified_image_header": is_valid_header,
        "dimensions": {"width": width_hint, "height": height_hint} if width_hint and height_hint else None,
        "classification": inferred_type,
        "detected_elements": components_detected,
        "sanitized_context": sec_notes.sanitized_text,
        "suggested_steps": [
            f"Map `{inferred_type}` visual elements to existing workspace React components",
            "Verify responsive layout tokens and contrast before staging patches",
        ],
        "graceful_fallback_used": True,
    }


def recompute_visual_plan_impact(
    steps: list[dict[str, Any]],
    *,
    modified_step_id: str,
) -> dict[str, Any]:
    """Recomputes critical path and transitive downstream impacted tasks when a user edits a visual plan node."""
    nodes: list[DAGNode] = []
    children_by_id: dict[str, list[str]] = {}
    for idx, s in enumerate(steps, start=1):
        sid = str(s.get("id") or f"step-{idx}")
        deps = [str(d) for d in (s.get("depends_on") or [])]
        for d in deps:
            children_by_id.setdefault(d, []).append(sid)
        nodes.append(
            DAGNode(
                id=sid,
                title=str(s.get("title") or sid),
                description=str(s.get("description") or s.get("title") or sid),
                agent_role=str(s.get("agent_role") or "coder"),  # type: ignore[arg-type]
                depends_on=deps,
                priority=int(s.get("priority") or (120 - idx * 5)),
            )
        )

    has_cycle = detect_dag_cycle(nodes)
    critical_path = [] if has_cycle else compute_critical_path(nodes)

    downstream: list[str] = []
    queue = list(children_by_id.get(modified_step_id, []))
    visited = set()
    while queue:
        cur = queue.pop(0)
        if cur in visited:
            continue
        visited.add(cur)
        downstream.append(cur)
        queue.extend(children_by_id.get(cur, []))

    return {
        "has_cycle": has_cycle,
        "critical_path": critical_path,
        "modified_step_id": modified_step_id,
        "affected_downstream_steps": downstream,
        "steps": [n.to_dict() for n in nodes],
    }
