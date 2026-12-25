from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
import re
from typing import Any

from hermes.intelligence.indexer import CodebaseIndex
from hermes.intelligence.knowledge_graph import CodeKnowledgeGraph


@dataclass
class ParsedErrorFrame:
    file_path: str
    line: int
    symbol: str = ""
    language: str = "unknown"

    def to_dict(self) -> dict[str, Any]:
        return {
            "file_path": self.file_path,
            "line": self.line,
            "symbol": self.symbol,
            "language": self.language,
        }


@dataclass
class RootCauseAnalysis:
    error_category: str
    summary: str
    frames: list[ParsedErrorFrame] = field(default_factory=list)
    probable_causes: list[dict[str, Any]] = field(default_factory=list)
    related_files: list[str] = field(default_factory=list)
    recommended_actions: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "error_category": self.error_category,
            "summary": self.summary,
            "frames": [f.to_dict() for f in self.frames],
            "probable_causes": list(self.probable_causes),
            "related_files": list(self.related_files),
            "recommended_actions": list(self.recommended_actions),
        }


@dataclass
class CandidateFix:
    strategy: str
    file_path: str
    line: int
    symbol: str
    estimated_patch_lines: int
    blast_radius_files: int
    rationale: str
    priority_score: float

    def to_dict(self) -> dict[str, Any]:
        return {
            "strategy": self.strategy,
            "file_path": self.file_path,
            "line": self.line,
            "symbol": self.symbol,
            "estimated_patch_lines": self.estimated_patch_lines,
            "blast_radius_files": self.blast_radius_files,
            "rationale": self.rationale,
            "priority_score": round(self.priority_score, 3),
        }


@dataclass
class RepairAttemptRecord:
    attempt: int
    error_signature: str
    error_category: str
    target_file: str
    patch_hash: str
    passed: bool
    note: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "attempt": self.attempt,
            "error_signature": self.error_signature,
            "error_category": self.error_category,
            "target_file": self.target_file,
            "patch_hash": self.patch_hash,
            "passed": self.passed,
            "note": self.note,
        }


class BoundedRepairTracker:
    """Enforces bounded autonomous repair loops, detects duplicate failures, and escalates cleanly."""

    def __init__(self, *, max_attempts: int = 3) -> None:
        self.max_attempts = max(1, max_attempts)
        self.history: list[RepairAttemptRecord] = []

    @staticmethod
    def signature_for(error_output: str) -> str:
        lines = [ln.strip() for ln in error_output.strip().splitlines() if ln.strip()]
        tail = "\n".join(lines[-4:])
        normalized = re.sub(r":\d+\b", ":N", tail)
        return hashlib.sha256(normalized.encode("utf-8")).hexdigest()[:16]

    def can_attempt(self, error_output: str) -> tuple[bool, str | None]:
        if len(self.history) >= self.max_attempts:
            return False, f"Reached repair limit ({self.max_attempts} attempts); escalate to human review."
        sig = self.signature_for(error_output)
        same_count = sum(1 for h in self.history if h.error_signature == sig)
        if same_count >= 2:
            return False, f"Repeated identical error signature ({sig}); aborting to avoid repair loop."
        return True, None

    def record(
        self,
        *,
        error_output: str,
        error_category: str,
        target_file: str,
        patch_text: str,
        passed: bool,
        note: str = "",
    ) -> RepairAttemptRecord:
        rec = RepairAttemptRecord(
            attempt=len(self.history) + 1,
            error_signature=self.signature_for(error_output),
            error_category=error_category,
            target_file=target_file,
            patch_hash=hashlib.sha256(patch_text.encode("utf-8")).hexdigest()[:12],
            passed=passed,
            note=note,
        )
        self.history.append(rec)
        return rec

    def to_dict(self) -> dict[str, Any]:
        return {
            "max_attempts": self.max_attempts,
            "attempts_used": len(self.history),
            "history": [h.to_dict() for h in self.history],
        }


def _classify_error_text(lower: str) -> str:
    if "syntaxerror" in lower or "unexpected token" in lower or "parsing error" in lower:
        return "syntax"
    if "modulenotfounderror" in lower or "importerror" in lower or "cannot find module" in lower:
        return "import_error"
    if "typeerror" in lower or "ts2" in lower or "is not assignable to" in lower:
        return "type_error"
    if "assertionerror" in lower or ("expected" in lower and "tobe" in lower) or "failed " in lower:
        return "assertion_failure"
    if "econnrefused" in lower or "sqlite" in lower or "psycopg" in lower or "sqlalchemy" in lower:
        return "database"
    if "http 4" in lower or "http 5" in lower or "timeout" in lower or "fetch failed" in lower:
        return "network_api"
    return "runtime_exception"


def parse_stack_trace(
    error_output: str,
    *,
    index: CodebaseIndex | None = None,
    recent_changed_files: list[str] | None = None,
) -> RootCauseAnalysis:
    """Algorithm 5: Parses Python/JS/TS stack traces, links codebase dependencies, and ranks probable causes."""
    frames: list[ParsedErrorFrame] = []
    known = set(index.file_hashes.keys()) if index else set()
    recent = set(recent_changed_files or [])

    # Python tracebacks: File "path", line N, in symbol
    for m in re.finditer(r'File\s+"([^"]+)",\s+line\s+(\d+)(?:,\s+in\s+([^\r\n]+))?', error_output):
        raw_fp = m.group(1).replace("\\", "/")
        matched_fp = next((k for k in known if raw_fp.endswith(k)), raw_fp)
        frames.append(
            ParsedErrorFrame(
                file_path=matched_fp,
                line=int(m.group(2)),
                symbol=(m.group(3) or "").strip(),
                language="python",
            )
        )

    # JS / TS / Vitest tracebacks & tsc errors
    for m in re.finditer(r"(?:at\s+(?:([A-Za-z0-9_$.<>]+)\s+)?\()?([A-Za-z0-9_./\\-]+\.(?:tsx?|jsx?|mjs)):(\d+):\d+", error_output):
        raw_fp = m.group(2).replace("\\", "/")
        matched_fp = next((k for k in known if raw_fp.endswith(k)), raw_fp)
        frames.append(
            ParsedErrorFrame(
                file_path=matched_fp,
                line=int(m.group(3)),
                symbol=(m.group(1) or "").strip(),
                language="typescript",
            )
        )

    # Pytest FAILED line
    for m in re.finditer(r"FAILED\s+([^\s:]+)::([^\s]+)", error_output):
        raw_fp = m.group(1).replace("\\", "/")
        matched_fp = next((k for k in known if raw_fp.endswith(k)), raw_fp)
        frames.append(ParsedErrorFrame(file_path=matched_fp, line=1, symbol=m.group(2), language="python"))

    category = _classify_error_text(error_output.lower())
    lines = [ln.strip() for ln in error_output.strip().splitlines() if ln.strip()]
    summary = lines[-1][:300] if lines else "Unknown error output"

    file_scores: dict[str, float] = {}
    for idx_pos, frame in enumerate(frames):
        fp = frame.file_path
        weight = 0.4 + (0.4 if fp in known else 0.0) + (0.35 if fp in recent else 0.0) + (idx_pos * 0.05)
        file_scores[fp] = max(file_scores.get(fp, 0.0), weight)

    related: set[str] = set(file_scores.keys())
    if index:
        for fp in list(file_scores.keys()):
            related.update(index.edges.get(fp, ()))
            related.update(index.reverse_edges.get(fp, ()))

    probable_causes = [
        {
            "file_path": fp,
            "confidence": round(min(0.99, sc / 1.25), 2),
            "recently_modified": fp in recent,
            "reason": (
                "Appears in stack trace AND was recently modified"
                if fp in recent
                else "Direct stack trace location"
            ),
        }
        for fp, sc in sorted(file_scores.items(), key=lambda x: x[1], reverse=True)[:5]
    ]

    actions = [
        f"Inspect primary error ({category}): {summary}",
    ]
    if probable_causes:
        actions.append(f"Read and patch `{probable_causes[0]['file_path']}` with targeted fix.")
    actions.append("Re-run affected tests to verify root cause is resolved without regressions.")

    return RootCauseAnalysis(
        error_category=category,
        summary=summary,
        frames=frames[:15],
        probable_causes=probable_causes,
        related_files=sorted(related)[:15],
        recommended_actions=actions,
    )


def _code_snippet_around(index: CodebaseIndex | None, file_path: str, line: int, radius: int = 4) -> str:
    if not index:
        return ""
    text = index.file_texts.get(file_path, "")
    if not text:
        return ""
    lines = text.splitlines()
    start = max(0, line - 1 - radius)
    end = min(len(lines), line + radius)
    return "\n".join(f"{i + 1}: {lines[i]}" for i in range(start, end))


def diagnose_with_graph(
    error_output: str,
    *,
    index: CodebaseIndex | None = None,
    graph: CodeKnowledgeGraph | None = None,
    recent_changed_files: list[str] | None = None,
) -> dict[str, Any]:
    """Phase 4 dependency-aware debugging diagnosis ranking minimal candidate fixes with GraphRAG blast radius."""
    base = parse_stack_trace(error_output, index=index, recent_changed_files=recent_changed_files)
    frame_contexts: list[dict[str, Any]] = []
    candidates: list[CandidateFix] = []
    graph_impacted: set[str] = set(base.related_files)

    for fr in base.frames[:6]:
        snippet = _code_snippet_around(index, fr.file_path, fr.line)
        blast = len(index.reverse_edges.get(fr.file_path, ())) if index else 0
        if graph and fr.file_path:
            kg_impact = graph.impact_analysis([fr.file_path], max_hops=2)
            deps = list(kg_impact.get("direct_dependents", ())) + list(kg_impact.get("inferred_dependents", ()))
            for fp_hit in deps:
                graph_impacted.add(fp_hit)
            blast = max(blast, len(deps))

        frame_contexts.append(
            {
                **fr.to_dict(),
                "blast_radius_files": blast,
                "snippet": snippet,
            }
        )

        # Synthesize minimal-patch candidate fix strategy per frame
        is_test_file = "/tests/" in fr.file_path or fr.file_path.startswith("tests/") or "test_" in fr.file_path
        is_recent = fr.file_path in (recent_changed_files or [])
        est_lines = 4 if base.error_category in ("import_error", "type_error", "syntax") else 8
        strategy = (
            "Revert or constrain invalid recent edit"
            if is_recent and not is_test_file
            else ("Update assertion or fixture in test after verifying contract" if is_test_file else "Add defensive guard / fix exception origin")
        )
        # Prefer non-test production source edits with small blast radius and recent touch
        score = (0.45 if not is_test_file else 0.15) + (0.30 if is_recent else 0.0) + (1.0 / (1.0 + blast * 0.25 + est_lines * 0.05))
        candidates.append(
            CandidateFix(
                strategy=strategy,
                file_path=fr.file_path,
                line=fr.line,
                symbol=fr.symbol,
                estimated_patch_lines=est_lines,
                blast_radius_files=blast,
                rationale=f"{base.error_category} in `{fr.file_path}:{fr.line}` ({'recently edited' if is_recent else 'in traceback'})",
                priority_score=score,
            )
        )

    candidates.sort(key=lambda c: c.priority_score, reverse=True)
    return {
        **base.to_dict(),
        "frame_contexts": frame_contexts,
        "graph_impacted_files": sorted(graph_impacted)[:25],
        "candidate_fixes": [c.to_dict() for c in candidates[:5]],
    }
