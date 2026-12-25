from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
import hashlib
import math
import re
from typing import Any, Literal

from hermes.intelligence.indexer import CodebaseIndex, cosine_similarity, semantic_vector

MemoryTier = Literal["short_term", "project", "long_term"]
MemoryCategory = Literal[
    "architecture",
    "decision",
    "convention",
    "error_resolution",
    "task_outcome",
    "preference",
]

_SECRET_PATTERNS = (
    (re.compile(r"\b(sk-[A-Za-z0-9_\-]{16,}|nvapi-[A-Za-z0-9_\-]{16,}|gsk_[A-Za-z0-9_\-]{16,}|AIza[0-9A-Za-z_\-]{20,})\b"), "[REDACTED_API_KEY]"),
    (re.compile(r"(Bearer\s+)[A-Za-z0-9._\-]{16,}", re.I), r"\1[REDACTED_TOKEN]"),
    (re.compile(r"((?:API_KEY|SECRET|PASSWORD|TOKEN|PRIVATE_KEY)\s*[=:]\s*)[\"']?[^\s\"']{6,}[\"']?", re.I), r"\1[REDACTED]"),
)


def redact_secrets(text: str) -> str:
    cleaned = text
    for pat, repl in _SECRET_PATTERNS:
        cleaned = pat.sub(repl, cleaned)
    return cleaned


def content_digest(title: str, content: str) -> str:
    norm = re.sub(r"\s+", " ", f"{title.strip().lower()}::{content.strip().lower()}")
    return hashlib.sha256(norm.encode("utf-8")).hexdigest()


@dataclass
class MemoryRecord:
    id: str
    tier: MemoryTier
    category: MemoryCategory
    title: str
    content: str
    workspace_id: str | None = None
    run_id: str | None = None
    source_files: list[str] = field(default_factory=list)
    source_hashes: dict[str, str] = field(default_factory=dict)
    content_hash: str = ""
    relevance_weight: float = 1.0
    stale: bool = False
    created_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "tier": self.tier,
            "category": self.category,
            "title": self.title,
            "content": self.content,
            "workspace_id": self.workspace_id,
            "run_id": self.run_id,
            "source_files": list(self.source_files),
            "stale": self.stale,
            "relevance_weight": self.relevance_weight,
            "created_at": self.created_at.isoformat(),
        }


class ProjectMemoryManager:
    """Part 14 & 17: 3-tier secret-safe memory manager with deduplication, staleness check, and ranked retrieval."""

    def __init__(self) -> None:
        self._records: list[MemoryRecord] = []

    def load_records(self, records: list[MemoryRecord]) -> None:
        self._records = list(records)

    def add_memory(
        self,
        *,
        record_id: str,
        tier: MemoryTier,
        category: MemoryCategory,
        title: str,
        content: str,
        workspace_id: str | None = None,
        run_id: str | None = None,
        source_files: list[str] | None = None,
        index: CodebaseIndex | None = None,
        relevance_weight: float = 1.0,
    ) -> MemoryRecord | None:
        safe_title = redact_secrets(title)[:200]
        safe_content = redact_secrets(content)[:4000]
        digest = content_digest(safe_title, safe_content)

        # Deduplicate identical memory facts
        for existing in self._records:
            if existing.content_hash == digest and existing.workspace_id == workspace_id:
                existing.relevance_weight = max(existing.relevance_weight, relevance_weight)
                existing.stale = False
                return existing

        files = list(source_files or [])
        hashes: dict[str, str] = {}
        if index:
            for fp in files:
                if fp in index.file_hashes:
                    hashes[fp] = index.file_hashes[fp]

        rec = MemoryRecord(
            id=record_id,
            tier=tier,
            category=category,
            title=safe_title,
            content=safe_content,
            workspace_id=workspace_id,
            run_id=run_id,
            source_files=files,
            source_hashes=hashes,
            content_hash=digest,
            relevance_weight=relevance_weight,
        )
        self._records.append(rec)
        return rec

    def refresh_staleness(self, index: CodebaseIndex | None) -> int:
        if not index:
            return 0
        stale_count = 0
        for rec in self._records:
            if not rec.source_hashes:
                continue
            changed = any(
                index.file_hashes.get(fp) != old_h
                for fp, old_h in rec.source_hashes.items()
            )
            rec.stale = changed
            if changed:
                stale_count += 1
        return stale_count

    def retrieve(
        self,
        query: str,
        *,
        workspace_id: str | None = None,
        top_k: int = 8,
        include_stale: bool = False,
        index: CodebaseIndex | None = None,
    ) -> list[dict[str, Any]]:
        """Algorithm 11: Rank memory by semantic similarity, recency decay, weight, and staleness penalty."""
        self.refresh_staleness(index)
        q_vec = semantic_vector(query)
        now = datetime.now(timezone.utc)
        scored: list[tuple[float, MemoryRecord]] = []

        for rec in self._records:
            if workspace_id and rec.workspace_id and rec.workspace_id != workspace_id:
                continue
            if rec.stale and not include_stale:
                continue
            sim = cosine_similarity(q_vec, semantic_vector(f"{rec.title}\n{rec.content}"))
            age_hours = max(0.0, (now - rec.created_at).total_seconds() / 3600.0)
            recency = math.exp(-age_hours / 168.0)  # 7-day half-scale
            tier_bonus = 0.15 if rec.tier == "project" else (0.10 if rec.tier == "short_term" else 0.05)
            stale_penalty = 0.4 if rec.stale else 1.0
            score = (sim * 0.65 + recency * 0.25 + tier_bonus) * rec.relevance_weight * stale_penalty
            scored.append((score, rec))

        scored.sort(key=lambda x: x[0], reverse=True)
        out: list[dict[str, Any]] = []
        for s, r in scored[:top_k]:
            item = r.to_dict()
            item["retrieval_score"] = round(s, 4)
            out.append(item)
        return out
