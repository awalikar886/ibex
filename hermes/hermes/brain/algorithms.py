from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
import hashlib
import json
import re
from typing import Any, Literal

from hermes.intelligence.indexer import CodebaseIndex

# Legal state transitions for Part 15 Task State Machine
LEGAL_STATE_TRANSITIONS: dict[str, set[str]] = {
    "CREATED": {"ANALYSING", "PAUSED", "CANCELLED", "FAILED"},
    "ANALYSING": {"PLANNING", "PAUSED", "CANCELLED", "FAILED"},
    "PLANNING": {"READY", "WAITING_FOR_APPROVAL", "PAUSED", "CANCELLED", "FAILED"},
    "READY": {"RUNNING", "WAITING_FOR_APPROVAL", "PAUSED", "CANCELLED", "FAILED"},
    "RUNNING": {"VALIDATING", "WAITING_FOR_APPROVAL", "RETRYING", "PAUSED", "COMPLETED", "FAILED", "CANCELLED"},
    "WAITING_FOR_APPROVAL": {"RUNNING", "PLANNING", "PAUSED", "FAILED", "CANCELLED"},
    "RETRYING": {"RUNNING", "VALIDATING", "FAILED", "PAUSED", "CANCELLED"},
    "VALIDATING": {"COMPLETED", "RETRYING", "WAITING_FOR_APPROVAL", "FAILED", "PAUSED", "CANCELLED"},
    "PAUSED": {"ANALYSING", "PLANNING", "READY", "RUNNING", "VALIDATING", "CANCELLED", "FAILED"},
    "FAILED": {"PLANNING", "READY", "RUNNING", "RETRYING", "CANCELLED"},  # resume from checkpoint
    "COMPLETED": set(),
    "CANCELLED": set(),
}


def validate_state_transition(current: str, target: str) -> str:
    if current == target:
        return target
    allowed = LEGAL_STATE_TRANSITIONS.get(current, set())
    if target not in allowed:
        raise ValueError(f"Illegal state transition: {current} -> {target}")
    return target


@dataclass
class ChangeImpactReport:
    target_files: list[str]
    direct_dependents: list[str]
    transitive_dependents: list[str]
    affected_tests: list[str]
    risk_score: float

    def to_dict(self) -> dict[str, Any]:
        return {
            "target_files": list(self.target_files),
            "direct_dependents": list(self.direct_dependents),
            "transitive_dependents": list(self.transitive_dependents),
            "affected_tests": list(self.affected_tests),
            "risk_score": round(self.risk_score, 3),
        }


def analyze_change_impact(index: CodebaseIndex, target_files: list[str]) -> ChangeImpactReport:
    """Algorithm 7: BFS reverse-dependency blast-radius + impacted test discovery."""
    direct: set[str] = set()
    transitive: set[str] = set()
    visited = set(target_files)
    queue: deque[tuple[str, int]] = deque((f, 0) for f in target_files[:1000])
    max_bfs_visits = 10_000

    while queue and len(visited) < max_bfs_visits:
        cur, depth = queue.popleft()
        if depth >= 3:
            continue
        for rev_dep in index.reverse_edges.get(cur, ()):
            if rev_dep not in visited:
                visited.add(rev_dep)
                if depth == 0:
                    direct.add(rev_dep)
                else:
                    transitive.add(rev_dep)
                queue.append((rev_dep, depth + 1))

    tests = sorted(
        p
        for p in (set(target_files) | direct | transitive)
        if "test" in p.lower() or "spec." in p.lower()
    )
    blast = len(target_files) + len(direct) * 1.2 + len(transitive) * 0.5
    risk_score = min(1.0, blast / 12.0)
    return ChangeImpactReport(
        target_files=sorted(target_files),
        direct_dependents=sorted(direct),
        transitive_dependents=sorted(transitive),
        affected_tests=tests,
        risk_score=risk_score,
    )


@dataclass
class RiskAssessment:
    risk_level: Literal["low", "medium", "high"]
    requires_approval: bool
    reversibility: Literal["reversible", "partially_reversible", "irreversible"]
    reasons: list[str]
    blocked: bool = False
    block_reason: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "risk_level": self.risk_level,
            "requires_approval": self.requires_approval,
            "reversibility": self.reversibility,
            "reasons": list(self.reasons),
            "blocked": self.blocked,
            "block_reason": self.block_reason,
        }


_DESTRUCTIVE_CMD_PATTERNS = (
    r"\brm\s+-rf\b",
    r"\bdel\s+/[fsq]\b",
    r"\brmdir\s+/s\b",
    r"\bformat\b",
    r"\bdrop\s+database\b",
    r"\bdrop\s+table\b",
    r"\bgit\s+reset\s+--hard\b",
    r"\bgit\s+clean\s+-fd\b",
    r"\bgit\s+push\s+--force\b",
    r"\bshutdown\b",
    r"\breg\s+delete\b",
)

_CATASTROPHIC_PATTERNS = (
    r":\(\)\s*\{\s*:\|\:&\s*\}",
    r"\brm\s+-rf\s+[/\\~](?:\s|$)",
    r"\bmkfs\b",
    r"\bformat\s+[a-z]:",
)

_SENSITIVE_PATH_MARKERS = (
    ".env",
    "package.json",
    "pyproject.toml",
    "prisma/schema.prisma",
    "requirements.txt",
    ".github/",
    "id_rsa",
    "secrets",
)


def assess_operation_risk(
    tool_name: str,
    arguments: dict[str, Any],
    impact_score: float = 0.0,
) -> RiskAssessment:
    """Algorithm 10: Risk-based execution evaluation across destructiveness, reversibility, and scope."""
    reasons: list[str] = []

    if tool_name in ("list_files", "read_file", "search_code", "git_status", "git_diff"):
        return RiskAssessment("low", False, "reversible", ["Read-only inspection operation"])

    if tool_name == "git_commit":
        return RiskAssessment("high", True, "partially_reversible", ["Creates permanent commit history entry"])

    if tool_name == "run_command":
        cmd = str(arguments.get("command") or "").strip()
        lower = cmd.lower()
        for pat in _CATASTROPHIC_PATTERNS:
            if re.search(pat, lower):
                return RiskAssessment(
                    "high",
                    True,
                    "irreversible",
                    ["Blocked catastrophic OS-level destructive command"],
                    blocked=True,
                    block_reason=f"Catastrophic command blocked by security policy: {cmd[:80]}",
                )
        for pat in _DESTRUCTIVE_CMD_PATTERNS:
            if re.search(pat, lower):
                reasons.append(f"Matches destructive command pattern ({pat})")
                return RiskAssessment("high", True, "irreversible", reasons)

        is_chained = any(
            op in lower
            for op in ("&&", "||", ";", "|", ">", "<", "`", "$(", "\n", "\r", "&", "--exec", "--upload-pack")
        )
        safe_prefixes = (
            "git status",
            "git diff",
            "git log",
            "pytest",
            "python -m pytest",
            "pnpm test",
            "pnpm lint",
            "pnpm typecheck",
            "npm test",
        )
        if not is_chained and any(re.match(rf"^{re.escape(p)}(?:\s|$)", lower) for p in safe_prefixes):
            return RiskAssessment("low", False, "reversible", ["Read-only diagnostic or test runner"])
        return RiskAssessment("high", True, "partially_reversible", ["Arbitrary shell execution requires approval"])

    if tool_name in ("write_file", "apply_patch", "delete_file"):
        path = str(arguments.get("path") or "").lower()
        if any(marker in path for marker in _SENSITIVE_PATH_MARKERS):
            reasons.append(f"Sensitive config or secret-adjacent file: {path}")
            return RiskAssessment("high", True, "partially_reversible", reasons)
        if tool_name == "delete_file":
            return RiskAssessment("high", True, "partially_reversible", [f"File deletion: {path}"])
        if impact_score >= 0.7:
            return RiskAssessment(
                "medium",
                False,
                "reversible",
                [f"High dependency blast radius (score={impact_score:.2f})"],
            )
        return RiskAssessment("medium", False, "reversible", [f"Workspace modification to {path}"])

    return RiskAssessment("medium", False, "reversible", [f"Tool execution: {tool_name}"])


@dataclass
class LoopDetectionResult:
    loop_detected: bool
    reason: str | None = None
    signature: str | None = None


class LoopDetector:
    """Algorithm 12: Detects repeated identical tool calls, patch cycles, and unchanged error states."""

    def __init__(self, window_size: int = 12) -> None:
        self._tool_history: deque[str] = deque(maxlen=window_size)
        self._error_history: deque[str] = deque(maxlen=6)
        self._patch_failures: dict[str, int] = {}

    @staticmethod
    def _hash_obj(obj: Any) -> str:
        raw = json.dumps(obj, sort_keys=True, default=str)
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]

    def record_tool_call(
        self,
        tool_name: str,
        arguments: dict[str, Any],
        result: dict[str, Any],
    ) -> LoopDetectionResult:
        sig = f"{tool_name}:{self._hash_obj(arguments)}:{self._hash_obj(result)}"
        self._tool_history.append(sig)
        repeats = sum(1 for item in self._tool_history if item == sig)
        if repeats >= 3:
            return LoopDetectionResult(
                loop_detected=True,
                reason=f"Tool '{tool_name}' called {repeats} times with identical arguments and result.",
                signature=sig,
            )

        if tool_name in ("apply_patch", "write_file") and "error" in result:
            path = str(arguments.get("path") or "unknown")
            self._patch_failures[path] = self._patch_failures.get(path, 0) + 1
            if self._patch_failures[path] >= 3:
                return LoopDetectionResult(
                    loop_detected=True,
                    reason=f"Repeated failed patch cycle ({self._patch_failures[path]}x) on '{path}'.",
                    signature=f"patch_fail:{path}",
                )
        return LoopDetectionResult(loop_detected=False)

    def record_error_signature(self, error_text: str) -> LoopDetectionResult:
        norm = re.sub(r"\d+", "#", error_text.strip())[:400]
        h = hashlib.sha256(norm.encode("utf-8")).hexdigest()[:16]
        self._error_history.append(h)
        if len(self._error_history) >= 3 and len(set(list(self._error_history)[-3:])) == 1:
            return LoopDetectionResult(
                loop_detected=True,
                reason="Unchanged error signature persisted across 3 consecutive verification cycles.",
                signature=h,
            )
        return LoopDetectionResult(loop_detected=False)


@dataclass
class CompletionEvaluation:
    satisfied: bool
    score: float
    checks: list[dict[str, Any]] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "satisfied": self.satisfied,
            "score": round(self.score, 3),
            "checks": self.checks,
            "missing": self.missing,
        }


def evaluate_completion(
    acceptance_criteria: list[str],
    evidence: dict[str, Any],
) -> CompletionEvaluation:
    """Algorithm 9: Verifies completion from tool/test/review evidence instead of trusting LLM text."""
    checks: list[dict[str, Any]] = []
    missing: list[str] = []

    subtasks_done = int(evidence.get("subtasks_done", 0))
    subtasks_total = int(evidence.get("subtasks_total", 0))
    if subtasks_total > 0:
        ok = subtasks_done == subtasks_total
        checks.append({"check": "subtasks_completed", "passed": ok, "detail": f"{subtasks_done}/{subtasks_total}"})
        if not ok:
            missing.append(f"Only {subtasks_done}/{subtasks_total} planned subtasks succeeded.")

    tests_ran = evidence.get("tests_ran", False)
    tests_passed = evidence.get("tests_passed")
    requires_tests = any("test" in c.lower() for c in acceptance_criteria) or bool(evidence.get("changed_files"))
    if requires_tests:
        ok = bool(tests_ran and tests_passed is True)
        checks.append({"check": "tests_verified", "passed": ok, "detail": f"ran={tests_ran}, passed={tests_passed}"})
        if not ok:
            missing.append("Automated tests did not run or failed.")

    if evidence.get("security_findings"):
        high_sec = [f for f in evidence["security_findings"] if f.get("severity") == "high"]
        ok = len(high_sec) == 0
        checks.append({"check": "security_gate", "passed": ok, "detail": f"{len(high_sec)} high severity findings"})
        if not ok:
            missing.append(f"{len(high_sec)} high-severity security issues unresolved.")

    if evidence.get("browser_requested"):
        b_ok = bool(evidence.get("browser_passed"))
        checks.append({"check": "browser_verification", "passed": b_ok})
        if not b_ok:
            missing.append("Browser workflow verification failed or was not executed.")

    if not checks:
        checks.append({"check": "execution_completed", "passed": True})

    passed_count = sum(1 for c in checks if c["passed"])
    score = passed_count / len(checks)
    return CompletionEvaluation(
        satisfied=len(missing) == 0,
        score=score,
        checks=checks,
        missing=missing,
    )
