from __future__ import annotations

from dataclasses import dataclass, field
import re
from typing import Any

from hermes.intelligence.indexer import CodebaseIndex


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


def _classify_error_text(lower: str) -> str:
    if "syntaxerror" in lower or "unexpected token" in lower or "parsing error" in lower:
        return "syntax"
    if "modulenotfounderror" in lower or "importerror" in lower or "cannot find module" in lower:
        return "import_error"
    if "typeerror" in lower or "ts2" in lower or "is not assignable to" in lower:
        return "type_error"
    if "assertionerror" in lower or "expected" in lower and "tobe" in lower or "failed " in lower:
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

    # Rank probable cause files by presence in stack trace + recent edits + reverse dependency centrality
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
